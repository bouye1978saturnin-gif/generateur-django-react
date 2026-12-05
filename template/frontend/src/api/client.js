import axios, { CanceledError } from 'axios'
import {
  isSessionEnded, readSession, removeSessionIf, replaceTokens, reportSessionMismatch, sessionMatches, tabSession,
  withSessionLock,
} from './sessionIdentity.js'

const client = axios.create({
  baseURL: '/api/v1',
  headers: { 'Content-Type': 'application/json' },
})

// Requêtes qui ouvrent une session : liées à aucune identité de l'onglet.
const SESSION_OPENING = ['/auth/login/', '/auth/register/']

// Délai maximal d'un renouvellement : il est fait sous le verrou commun aux onglets, qu'il ne doit pas bloquer
// indéfiniment (sécurité de fonctionnement, non de session).
const REFRESH_TIMEOUT_MS = 30000

// Identité de session (voir sessionIdentity.js) : une requête n'est envoyée, rejouée ou acceptée que si
// l'enregistrement stocké, lu UNE fois, est celui de la session de l'onglet ET de celle sous laquelle elle a été lancée.
function sessionError(config, record) {
  if (SESSION_OPENING.includes(config?.url)) return null
  if ((record?.id ?? null) !== tabSession() || isSessionEnded(record?.id)) {
    // connexion ou déconnexion dans un autre onglet, ou session terminée rétablie par une écriture en retard :
    // l'interface est reconstruite
    reportSessionMismatch()
    return new CanceledError('Session modifiée dans un autre onglet : requête annulée')
  }
  if (config?._session !== undefined && config._session !== tabSession()) {
    return new CanceledError('Requête lancée sous une session terminée : annulée')
  }
  return null
}

client.interceptors.request.use((config) => {
  // Jetons et identifiant pris dans le même enregistrement : les jetons envoyés sont ceux de la session de l'onglet
  const record = readSession()
  const changed = sessionError(config, record)
  if (changed) throw changed
  if (!SESSION_OPENING.includes(config.url)) config._session ??= tabSession()
  if (record) config.headers.Authorization = `Bearer ${record.access}`
  if (config.sendRefreshToken) config.data = { refresh: record?.refresh ?? null }
  return config
})

// Un 401 sur ces endpoints signifie « identifiants ou token refusés », pas « access expiré »
const AUTH_ENDPOINTS = ['/auth/login/', '/auth/register/', '/auth/token/refresh/']

// File d'attente des requêtes pendant le refresh
let isRefreshing = false
let queue = []

function processQueue(error, token = null) {
  queue.forEach((p) => (error ? p.reject(error) : p.resolve(token)))
  queue = []
}

const staleSession = () => new CanceledError('Session modifiée pendant le renouvellement du token')

// Renouvellement, sous le verrou commun aux onglets : `started` est l'enregistrement dont l'access a été refusé.
async function renew(started) {
  const current = readSession()
  if (current?.id !== started.id) {
    if (!sessionMatches(current)) reportSessionMismatch()
    throw staleSession()
  }
  // Même session déjà renouvelée par un autre onglet pendant l'attente du verrou : ses jetons sont repris
  if (current.refresh !== started.refresh) return current.access
  let data
  try {
    ({ data } = await axios.post('/api/v1/auth/token/refresh/', { refresh: current.refresh },
      { timeout: REFRESH_TIMEOUT_MS }))
  } catch (error) {
    // Refus ou serveur injoignable : la session n'est effacée que si elle est toujours celle-ci, inchangée
    if (removeSessionIf(current)) window.location.href = '/login'
    throw error
  }
  if (!replaceTokens(current, data.access, data.refresh ?? current.refresh)) {
    // Session changée pendant le renouvellement : rien n'est écrit ; le refresh issu de la rotation, stocké nulle
    // part, est révoqué (au mieux).
    if (data.refresh) {
      await axios.post('/api/v1/auth/logout/', { refresh: data.refresh },
        { headers: { Authorization: `Bearer ${data.access}` } }).catch(() => {})
    }
    throw staleSession()
  }
  return data.access
}

client.interceptors.response.use(
  // Réponse arrivée après un changement de session : jamais transmise à l'interface
  (response) => {
    const changed = sessionError(response.config, readSession())
    return changed ? Promise.reject(changed) : response
  },
  async (error) => {
    if (axios.isCancel(error)) return Promise.reject(error)
    const original = error.config
    const record = readSession()
    // Erreur (401 compris) d'une requête lancée sous une autre session : ni renouvellement ni nouvelle tentative
    const changed = sessionError(original, record)
    if (changed) return Promise.reject(changed)

    if (error.response?.status !== 401 || original._retry || AUTH_ENDPOINTS.includes(original.url)) {
      return Promise.reject(error)
    }

    if (isRefreshing) {
      return new Promise((resolve, reject) => {
        queue.push({ resolve, reject })
      }).then((token) => {
        original._retry = true
        original.headers.Authorization = `Bearer ${token}`
        return client(original) // l'intercepteur de requête revérifie l'identité et relit l'enregistrement
      })
    }

    original._retry = true

    if (!record) {
      window.location.href = '/login'
      return Promise.reject(error)
    }

    isRefreshing = true
    try {
      const access = await withSessionLock(() => renew(record))
      processQueue(null, access)
      original.headers.Authorization = `Bearer ${access}`
      return client(original)
    } catch (err) {
      processQueue(err, null)
      return Promise.reject(err)
    } finally {
      isRefreshing = false
    }
  }
)

export default client
