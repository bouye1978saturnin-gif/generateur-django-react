// Session d'authentification du navigateur et identité de session de l'onglet (v0.6.2).
//
// Stockage : UN SEUL enregistrement localStorage, `auth_session` = { id, access, refresh }, toujours lu et écrit
// d'un bloc. `id` est un identifiant aléatoire créé à chaque connexion ; un renouvellement des jetons le conserve.
// Un enregistrement porte donc toujours des jetons du compte qui a ouvert sa session.
//
// Chaque onglet retient l'identifiant sous lequel son interface a été construite. client.js n'envoie, ne rejoue et
// n'accepte une requête qu'avec les jetons d'un enregistrement portant CET identifiant : une requête n'utilise donc
// jamais les jetons d'un autre compte que celui affiché, quel que soit le retard de la copie locale du stockage
// de l'onglet (les navigateurs ne propagent les écritures des autres onglets qu'avec un délai non garanti).
//
// Les écritures (connexion, renouvellement, déconnexion) se font sous un verrou Web Locks commun aux onglets
// quand le navigateur le fournit, et ne remplacent l'enregistrement que s'il est encore celui attendu. Le verrou ne
// garantit pas que la copie locale soit à jour : une ancienne session peut encore, rarement, en écraser une plus
// récente. Elle n'est alors jamais adoptée sous une autre identité : chaque onglet concerné se reconstruit, et une
// session terminée (remplacée par une connexion ou fermée) qui réapparaît est retirée et révoquée par l'onglet qui
// la voit (voir takeZombieSession). Les sessions terminées sont notées dans cet onglet et dans le stockage
// (`auth_ended_sessions`, 50 dernières, au mieux : deux onglets qui en ajoutent en même temps peuvent en perdre une).
export const SESSION_KEY = 'auth_session'
export const ENDED_KEY = 'auth_ended_sessions'
const ENDED_LIMIT = 50
export const LOCK_NAME = 'auth_session'
// Stockage antérieur (jetons dans deux clés séparées) : jamais repris, rien ne garantit qu'ils soient du même compte
const LEGACY_KEYS = ['access_token', 'refresh_token', 'session_id']

let boundSession = null
let mismatchHandler = null
let legacyTokens = null
// Sessions remplacées ou fermées par cet onglet : une réapparition ne peut venir que d'une écriture en retard
const endedSessions = new Set()

function storedEndedSessions() {
  try {
    const list = JSON.parse(localStorage.getItem(ENDED_KEY))
    return Array.isArray(list) ? list.filter((id) => typeof id === 'string') : []
  } catch {
    return []
  }
}

function markEnded(id) {
  endedSessions.add(id)
  const list = storedEndedSessions()
  if (!list.includes(id)) localStorage.setItem(ENDED_KEY, JSON.stringify([...list, id].slice(-ENDED_LIMIT)))
}

// Vrai pour une session terminée (remplacée par une connexion ou fermée) dans ce navigateur : jamais réadoptée.
export function isSessionEnded(id) {
  return id !== undefined && id !== null && (endedSessions.has(id) || storedEndedSessions().includes(id))
}

function newSessionId() {
  // getRandomValues reste disponible hors contexte sécurisé (http://192.168.x.x), contrairement à randomUUID
  const bytes = new Uint8Array(16)
  crypto.getRandomValues(bytes)
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')
}

function parse(raw) {
  if (raw === null) return null
  try {
    const { id, access, refresh } = JSON.parse(raw)
    if ([id, access, refresh].every((value) => typeof value === 'string' && value !== '')) return { id, access, refresh }
  } catch {
    // enregistrement illisible : aucune session
  }
  return null
}

function write(record) {
  localStorage.setItem(SESSION_KEY, JSON.stringify(record))
}

function remove(id) {
  markEnded(id)
  localStorage.removeItem(SESSION_KEY)
}

// Une seule lecture : identifiant et jetons proviennent toujours du même enregistrement.
export function readSession() {
  return parse(localStorage.getItem(SESSION_KEY))
}

export function tabSession() {
  return boundSession
}

// Chargement de la page : l'ancien stockage est retiré, puis l'onglet adopte la session présente, sauf si elle est
// terminée (rétablie par une écriture en retard) : AuthContext la retire alors (settleSessionChange).
export function bindTabToStoredSession() {
  const access = localStorage.getItem('access_token')
  const refresh = localStorage.getItem('refresh_token')
  if (LEGACY_KEYS.some((key) => localStorage.getItem(key) !== null)) {
    LEGACY_KEYS.forEach((key) => localStorage.removeItem(key))
    if (refresh) legacyTokens = { access, refresh }
  }
  const id = readSession()?.id ?? null
  boundSession = isSessionEnded(id) ? null : id
}

// Jetons de l'ancien stockage retirés au chargement, rendus une seule fois pour être révoqués (session.js).
export function takeLegacyTokens() {
  const tokens = legacyTokens
  legacyTokens = null
  return tokens
}

// Faux si l'enregistrement (lu une seule fois par l'appelant) n'appartient pas à la session de l'onglet.
export function sessionMatches(record = readSession()) {
  return (record?.id ?? null) === boundSession
}

// Les fonctions suivantes écrivent : session.js et client.js les appellent sous withSessionLock.

// Connexion ou inscription dans cet onglet : nouvel enregistrement, nouvel identifiant.
export function openSession(access, refresh) {
  const previous = readSession()
  if (previous) markEnded(previous.id)
  if (boundSession) markEnded(boundSession)
  boundSession = newSessionId()
  write({ id: boundSession, access, refresh })
  return boundSession
}

// Renouvellement : n'écrit que si l'enregistrement est toujours celui renouvelé (même identifiant, même refresh).
export function replaceTokens(expected, access, refresh) {
  const current = readSession()
  if (current?.id !== expected.id || current.refresh !== expected.refresh) return false
  write({ id: expected.id, access, refresh })
  return true
}

// Renouvellement refusé : la session n'est effacée que si elle est toujours celle renouvelée.
export function removeSessionIf(expected) {
  const current = readSession()
  if (current?.id !== expected.id || current.refresh !== expected.refresh) return false
  remove(current.id)
  return true
}

// Déconnexion dans cet onglet : efface la session de l'onglet (jamais celle d'un autre compte) et la rend pour
// être révoquée ; null si le stockage contient déjà une autre session.
export function closeSession() {
  const current = readSession()
  const own = current !== null && current.id === boundSession
  if (boundSession) markEnded(boundSession)
  if (own) remove(current.id)
  boundSession = null
  return own ? current : null
}

// Session terminée qui réapparaît dans le stockage (écriture en retard d'un autre onglet) : retirée et rendue pour
// être révoquée. null sinon.
export function takeZombieSession() {
  const current = readSession()
  if (!current || !isSessionEnded(current.id)) return null
  remove(current.id)
  return current
}

// Exécute `task` sous le verrou commun aux onglets (Web Locks). Sans Web Locks (navigateur ancien, page servie en
// http:// hors localhost), `task` s'exécute sans coordination : les contrôles d'identité restent entiers, seule la
// protection contre l'écrasement d'une session par une autre est réduite.
export function withSessionLock(task) {
  const locks = typeof navigator === 'undefined' ? undefined : navigator.locks
  if (typeof locks?.request === 'function') return locks.request(LOCK_NAME, () => task())
  return Promise.resolve().then(task)
}

export function reportSessionMismatch() {
  mismatchHandler?.()
}

// Surveille les changements de session faits ailleurs : événement `storage` (autre onglet) ou requête refusée par
// client.js. `rebuild` n'est appelé qu'une fois ; un renouvellement des jetons (même identifiant) ne le déclenche pas.
// Renvoie la fonction d'arrêt (nettoyage de useEffect).
export function watchSessionChanges(target, rebuild) {
  let rebuilding = false
  const onChange = () => {
    if (rebuilding) return
    rebuilding = true
    rebuild()
  }
  const onStorage = (event) => {
    if (![SESSION_KEY, ENDED_KEY, null].includes(event.key)) return
    const record = readSession()
    if (!sessionMatches(record) || isSessionEnded(record?.id)) onChange()
  }
  mismatchHandler = onChange
  target.addEventListener('storage', onStorage)
  return () => {
    if (mismatchHandler === onChange) mismatchHandler = null
    target.removeEventListener('storage', onStorage)
  }
}

bindTabToStoredSession()
