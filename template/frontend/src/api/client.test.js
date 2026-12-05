// Tests isolés du client API et de la fin de session : `npm test` (node --test, sans dépendance supplémentaire).
// Un adaptateur axios simule l'API Django ; tous les tokens sont fictifs.
import { test, beforeEach } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import axios, { AxiosError } from 'axios'

// ── Environnement navigateur minimal ─────────────────────────────────────────

const store = new Map()
globalThis.localStorage = {
  getItem: (key) => (store.has(key) ? store.get(key) : null),
  setItem: (key, value) => store.set(key, String(value)),
  removeItem: (key) => store.delete(key),
}
globalThis.window = { location: { href: '/dashboard' } }

// ── Faux serveur ──────────────────────────────────────────────────────────────

const server = {
  validAccess: new Set(),
  validRefresh: new Set(),
  revoked: new Set(),
  calls: [],
  meAlways401: false,
  meStatus: null,
  refreshFails: false,
  logoutMode: 'normal',
  tokenCounter: 0,
  accountOf: new Map(), // jeton -> compte (« x », « y ») ; les jetons sans compte appartiennent à « fictif »
  writes: [], // enregistrements PATCH /auth/me/ réellement exécutés : { account, body }
  meDelay: 5,
  observe: null, // appelé à l'arrivée de chaque requête (état du stockage vu par le serveur)
}

function issue(prefix) {
  server.tokenCounter += 1
  return `fake-${prefix}-${server.tokenCounter}`
}

function callsTo(path) {
  return server.calls.filter((call) => call.path === path)
}

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

function respond(config, status, data) {
  const response = { data, status, statusText: String(status), headers: {}, config, request: {} }
  if (status >= 200 && status < 300) return response
  throw new AxiosError(`Request failed with status code ${status}`, AxiosError.ERR_BAD_REQUEST, config, {}, response)
}

async function fakeAdapter(config) {
  const path = config.url.startsWith('/api/') ? config.url : `${config.baseURL ?? ''}${config.url}`
  const body = typeof config.data === 'string' ? JSON.parse(config.data) : (config.data ?? {})
  const authorization = config.headers?.Authorization ?? config.headers?.get?.('Authorization') ?? null
  const access = authorization?.replace('Bearer ', '') ?? null
  server.calls.push({ path, body, access })
  server.observe?.(path)

  // Les réponses arrivent après un délai : les requêtes concurrentes se chevauchent.
  await delay(path.endsWith('/token/refresh/') ? 20 : path === '/api/v1/auth/me/' ? server.meDelay : 5)

  switch (path) {
    case '/api/v1/auth/login/':
      return respond(config, 401, { detail: 'No active account found with the given credentials' })
    case '/api/v1/auth/token/refresh/': {
      if (server.refreshFails || !server.validRefresh.has(body.refresh)) {
        return respond(config, 401, { detail: 'Token is invalid', code: 'token_not_valid' })
      }
      server.validRefresh.delete(body.refresh)
      server.revoked.add(body.refresh)
      const newAccess = issue('access')
      const newRefresh = issue('refresh')
      server.validAccess.add(newAccess)
      server.validRefresh.add(newRefresh)
      if (server.accountOf.has(body.refresh)) {
        server.accountOf.set(newAccess, server.accountOf.get(body.refresh))
        server.accountOf.set(newRefresh, server.accountOf.get(body.refresh))
      }
      return respond(config, 200, { access: newAccess, refresh: newRefresh })
    }
    case '/api/v1/auth/me/':
      if (server.meStatus) return respond(config, server.meStatus, { detail: 'erreur serveur simulée' })
      if (server.meAlways401 || !server.validAccess.has(access)) return respond(config, 401, { detail: 'expired' })
      if (config.method === 'patch') {
        server.writes.push({ account: server.accountOf.get(access) ?? 'fictif', body })
        return respond(config, 200, body)
      }
      return respond(config, 200, { email: `${server.accountOf.get(access) ?? 'fictif'}@example.com` })
    case '/api/v1/auth/logout/':
      if (server.logoutMode === 'network') {
        throw new AxiosError('Network Error', AxiosError.ERR_NETWORK, config, {})
      }
      if (server.logoutMode === 'error500') return respond(config, 500, { detail: 'erreur serveur simulée' })
      if (!server.validAccess.has(access)) return respond(config, 401, { detail: 'expired' })
      if (!server.validRefresh.has(body.refresh)) return respond(config, 400, { detail: 'Token invalide.' })
      server.validRefresh.delete(body.refresh)
      server.revoked.add(body.refresh)
      return respond(config, 200, { detail: 'Déconnexion réussie.' })
    default:
      return respond(config, 404, {})
  }
}

// L'adaptateur doit être en place avant la création de l'instance axios du client.
axios.defaults.adapter = fakeAdapter
const { default: client } = await import('./client.js')
const { authApi } = await import('./auth.js')
const { endSession, beginSession, discardLegacySession, settleSessionChange } = await import('../features/auth/session.js')
const identity = await import('./sessionIdentity.js')

// Jetons de la session stockée (enregistrement unique, voir sessionIdentity.js) ; null sans session.
const storedAccess = () => identity.readSession()?.access ?? null
const storedRefresh = () => identity.readSession()?.refresh ?? null

// Session de cet onglet dont l'access token a expiré mais dont le refresh token est valide.
function startSessionWithExpiredAccess() {
  const refresh = issue('refresh')
  server.validRefresh.add(refresh)
  identity.openSession('fake-access-expired', refresh)
  return refresh
}

// Session de cet onglet dont l'access token et le refresh token sont valides.
function startValidSession() {
  const access = issue('access')
  const refresh = issue('refresh')
  server.validAccess.add(access)
  server.validRefresh.add(refresh)
  identity.openSession(access, refresh)
  return { access, refresh }
}

beforeEach(() => {
  store.clear()
  server.validAccess.clear()
  server.validRefresh.clear()
  server.revoked.clear()
  server.calls = []
  server.meAlways401 = false
  server.meStatus = null
  server.refreshFails = false
  server.logoutMode = 'normal'
  server.accountOf.clear()
  server.writes = []
  server.meDelay = 5
  server.observe = null
  window.location.href = '/dashboard'
  identity.bindTabToStoredSession() // nouvel « onglet » chargé sans session
})

// ── Renouvellement ────────────────────────────────────────────────────────────

test('401 sur une requête protégée : renouvellement réussi puis nouvelle tentative', async () => {
  const oldRefresh = startSessionWithExpiredAccess()

  const response = await client.get('/auth/me/')

  assert.equal(response.status, 200)
  assert.equal(callsTo('/api/v1/auth/token/refresh/').length, 1)
  assert.notEqual(storedAccess(), 'fake-access-expired')
  assert.notEqual(storedRefresh(), oldRefresh, 'le refresh token issu de la rotation est stocké')
  assert.ok(server.revoked.has(oldRefresh))
})

test('requêtes concurrentes en 401 : un seul renouvellement, toutes rejouées avec le nouveau token', async () => {
  startSessionWithExpiredAccess()

  const responses = await Promise.all([client.get('/auth/me/'), client.get('/auth/me/'), client.get('/auth/me/')])

  assert.deepEqual(responses.map((r) => r.status), [200, 200, 200])
  assert.equal(callsTo('/api/v1/auth/token/refresh/').length, 1)
  const newAccess = storedAccess()
  const retried = callsTo('/api/v1/auth/me/').filter((call) => call.access === newAccess)
  assert.equal(retried.length, 3)
})

test('échec du renouvellement : file rejetée, tokens effacés, redirection, aucune boucle', async () => {
  startSessionWithExpiredAccess()
  server.refreshFails = true

  const results = await Promise.allSettled([client.get('/auth/me/'), client.get('/auth/me/'), client.get('/auth/me/')])

  assert.deepEqual(results.map((r) => r.status), ['rejected', 'rejected', 'rejected'])
  assert.equal(callsTo('/api/v1/auth/token/refresh/').length, 1, 'le refresh en 401 ne relance pas de refresh')
  assert.equal(callsTo('/api/v1/auth/me/').length, 3, 'aucune requête rejouée')
  assert.equal(storedAccess(), null)
  assert.equal(storedRefresh(), null)
  assert.equal(window.location.href, '/login')
})

test('401 persistant après renouvellement : chaque requête n\'est rejouée qu\'une fois, un seul refresh', async () => {
  startSessionWithExpiredAccess()
  server.meAlways401 = true

  const results = await Promise.allSettled([client.get('/auth/me/'), client.get('/auth/me/'), client.get('/auth/me/')])

  assert.deepEqual(results.map((r) => r.status), ['rejected', 'rejected', 'rejected'])
  assert.equal(callsTo('/api/v1/auth/token/refresh/').length, 1)
  assert.equal(callsTo('/api/v1/auth/me/').length, 6, '3 requêtes initiales + 3 nouvelles tentatives')
})

test('401 sans session stockée : pas d\'appel au refresh, redirection', async () => {
  await assert.rejects(client.get('/auth/me/'))

  assert.equal(callsTo('/api/v1/auth/token/refresh/').length, 0)
  assert.equal(storedAccess(), null)
  assert.equal(window.location.href, '/login')
})

test('erreur serveur 500 : transmise telle quelle, sans renouvellement ni effacement de la session', async () => {
  const { access, refresh } = startValidSession()
  server.meStatus = 500

  await assert.rejects(client.get('/auth/me/'), (error) => {
    assert.equal(error.response.status, 500)
    return true
  })
  assert.equal(callsTo('/api/v1/auth/token/refresh/').length, 0)
  assert.equal(storedAccess(), access)
  assert.equal(storedRefresh(), refresh)
  assert.equal(window.location.href, '/dashboard')
})

// ── Endpoints d'authentification ──────────────────────────────────────────────

test('identifiants invalides : 401 transmis à la page, sans refresh ni rechargement', async () => {
  await assert.rejects(authApi.login({ email: 'fictif@example.com', password: 'faux' }), (error) => {
    assert.equal(error.response.status, 401)
    return true
  })
  assert.equal(callsTo('/api/v1/auth/token/refresh/').length, 0)
  assert.equal(window.location.href, '/dashboard')
})

test('identifiants invalides avec un ancien refresh token stocké : la connexion n\'est pas rejouée', async () => {
  const staleRefresh = startSessionWithExpiredAccess()

  await assert.rejects(authApi.login({ email: 'fictif@example.com', password: 'faux' }))

  assert.equal(callsTo('/api/v1/auth/login/').length, 1)
  assert.equal(callsTo('/api/v1/auth/token/refresh/').length, 0)
  assert.equal(storedRefresh(), staleRefresh)
  assert.equal(window.location.href, '/dashboard')
})

test('refresh appelé via le client et refusé : pas de boucle de renouvellement', async () => {
  await assert.rejects(authApi.refreshToken('fake-refresh-inconnu'))

  assert.equal(callsTo('/api/v1/auth/token/refresh/').length, 1)
})

// ── Déconnexion ───────────────────────────────────────────────────────────────

test('déconnexion avec access expiré : le refresh token issu de la rotation est révoqué', async () => {
  const initialRefresh = startSessionWithExpiredAccess()

  const response = await authApi.logout()

  assert.equal(response.status, 200)
  const logoutCalls = callsTo('/api/v1/auth/logout/')
  assert.equal(logoutCalls.length, 2, 'tentative en 401, puis nouvelle tentative après rotation')
  assert.equal(logoutCalls[0].body.refresh, initialRefresh)
  const rotatedRefresh = logoutCalls[1].body.refresh
  assert.notEqual(rotatedRefresh, initialRefresh, 'la nouvelle tentative envoie le token courant')
  assert.ok(server.revoked.has(initialRefresh), 'ancien token révoqué par la rotation')
  assert.ok(server.revoked.has(rotatedRefresh), 'nouveau token révoqué par la déconnexion')
  assert.equal(server.validRefresh.size, 0, 'aucun refresh token ne reste valide côté serveur')
})

test('déconnexion avec access valide : un seul appel, token courant révoqué', async () => {
  const { refresh } = startValidSession()

  await authApi.logout()

  assert.equal(callsTo('/api/v1/auth/logout/').length, 1)
  assert.equal(callsTo('/api/v1/auth/token/refresh/').length, 0)
  assert.ok(server.revoked.has(refresh))
})

// ── Fin de session côté client (endSession, utilisée par AuthContext) ─────────

test('fin de session réussie : token révoqué côté serveur et état local nettoyé', async () => {
  const { refresh } = startValidSession()

  await endSession()

  assert.ok(server.revoked.has(refresh))
  assert.equal(storedAccess(), null)
  assert.equal(storedRefresh(), null)
})

test('fin de session : état local nettoyé même si le serveur refuse le token (400)', async () => {
  startValidSession()
  server.validRefresh.clear()

  await endSession()

  assert.equal(callsTo('/api/v1/auth/logout/').length, 1)
  assert.equal(storedAccess(), null)
  assert.equal(storedRefresh(), null)
})

test('fin de session : état local nettoyé même en cas d\'erreur serveur (500)', async () => {
  startValidSession()
  server.logoutMode = 'error500'

  await endSession()

  assert.equal(callsTo('/api/v1/auth/token/refresh/').length, 0, 'une 500 ne déclenche pas de renouvellement')
  assert.equal(storedAccess(), null)
  assert.equal(storedRefresh(), null)
})

test('fin de session : état local nettoyé même si le serveur est injoignable', async () => {
  startValidSession()
  server.logoutMode = 'network'

  await endSession()

  assert.equal(storedAccess(), null)
  assert.equal(storedRefresh(), null)
})

test('fin de session sans session stockée : aucun appel au serveur', async () => {
  await endSession()

  assert.equal(callsTo('/api/v1/auth/logout/').length, 0)
  assert.equal(identity.readSession(), null)
})

// ── Session modifiée pendant un renouvellement ou une déconnexion (v0.6.2) ────
// Un seul « onglet » est simulé ici : le module chargé. Les autres onglets sont représentés par leurs écritures
// dans le stockage. Copies locales en retard et verrou entre onglets : voir multiTab.test.js.

// Jetons fictifs attribués à un compte (« x », « y ») par le faux serveur.
function issueFor(account, { expired = false } = {}) {
  const access = expired ? `fake-access-expired-${account}-${issue('n')}` : issue('access')
  const refresh = issue('refresh')
  if (!expired) server.validAccess.add(access)
  server.validRefresh.add(refresh)
  server.accountOf.set(access, account)
  server.accountOf.set(refresh, account)
  return { access, refresh }
}

// Connexion dans CET onglet (AuthContext.login -> beginSession) : nouvel enregistrement, nouvel identifiant.
function loginHere(account, options) {
  const tokens = issueFor(account, options)
  identity.openSession(tokens.access, tokens.refresh)
  return tokens
}

// Connexion dans un AUTRE onglet : un enregistrement d'une autre session remplace celui de cet onglet.
function loginElsewhere(account) {
  const tokens = issueFor(account)
  localStorage.setItem(identity.SESSION_KEY, JSON.stringify({ id: `autre-onglet-${account}-${issue('id')}`, ...tokens }))
  return tokens
}

// Déconnexion dans un AUTRE onglet (endSession) : enregistrement effacé.
function logoutElsewhere() {
  localStorage.removeItem(identity.SESSION_KEY)
}

test('renouvellement : réponse arrivée après une déconnexion faite ailleurs ignorée, session non ressuscitée', async () => {
  const oldRefresh = startSessionWithExpiredAccess()

  const pending = client.get('/auth/me/')
  await delay(10) // renouvellement en cours (réponse à 20 ms)
  logoutElsewhere()

  await assert.rejects(pending, (error) => axios.isCancel(error))
  assert.equal(identity.readSession(), null, 'aucun jeton réécrit')
  assert.ok(server.revoked.has(oldRefresh))
  assert.equal(server.validRefresh.size, 0, 'le refresh token issu de la rotation est révoqué')
  assert.equal(window.location.href, '/dashboard', 'aucune redirection')
})

test('renouvellement : réponse arrivée après une connexion à un autre compte ignorée, nouvelle session intacte', async () => {
  startSessionWithExpiredAccess()

  const pending = client.get('/auth/me/')
  await delay(10)
  const other = loginElsewhere('y')

  await assert.rejects(pending, (error) => axios.isCancel(error))
  assert.equal(storedAccess(), other.access)
  assert.equal(storedRefresh(), other.refresh)
  assert.ok(server.validRefresh.has(other.refresh), 'la nouvelle session reste valide')
  assert.equal(window.location.href, '/dashboard')
})

test('renouvellement refusé après une connexion faite ailleurs : la nouvelle session n\'est pas effacée', async () => {
  const stale = startSessionWithExpiredAccess()
  server.validRefresh.delete(stale) // refresh refusé par le serveur

  const pending = client.get('/auth/me/')
  await delay(10)
  const other = loginElsewhere('y')

  await assert.rejects(pending)
  assert.equal(storedAccess(), other.access)
  assert.equal(storedRefresh(), other.refresh)
  assert.equal(window.location.href, '/dashboard', 'aucune redirection')
})

test('fin de session : session effacée avant l\'appel réseau (rechargement pendant la déconnexion)', async () => {
  const { refresh } = startValidSession()
  const seenByServer = []
  server.observe = (path) => {
    if (path === '/api/v1/auth/logout/') seenByServer.push([identity.readSession(), identity.tabSession()])
  }

  await endSession()

  assert.deepEqual(seenByServer, [[null, null]], 'effacée, et l\'onglet sans session, avant tout appel réseau')
  assert.ok(server.revoked.has(refresh), 'le refresh token effacé est révoqué')
})

test('fin de session avec access expiré : refresh capturé renouvelé puis révoqué, sans redirection', async () => {
  const initialRefresh = startSessionWithExpiredAccess()

  await endSession()

  assert.ok(server.revoked.has(initialRefresh), 'ancien token révoqué par la rotation')
  assert.equal(server.validRefresh.size, 0, 'aucun refresh token ne reste valide côté serveur')
  assert.equal(identity.readSession(), null)
  assert.equal(window.location.href, '/dashboard', 'aucune redirection par l\'intercepteur')
})

test('fin de session dans un onglet en retard : la session d\'un autre compte n\'est ni effacée ni révoquée', async () => {
  loginHere('x')
  const y = loginElsewhere('y')

  await endSession()

  assert.equal(storedRefresh(), y.refresh, 'session de y intacte')
  assert.ok(server.validRefresh.has(y.refresh), 'session de y non révoquée')
  assert.equal(callsTo('/api/v1/auth/logout/').length, 0)
  assert.equal(identity.tabSession(), null)
})

// ── Identité de session : plusieurs onglets, plusieurs comptes (v0.6.2) ──────

const storageEvent = (key) => Object.assign(new Event('storage'), { key })
const isCanceled = (error) => axios.isCancel(error)

function watch() {
  const target = new EventTarget()
  const watcher = { target, rebuilds: 0 }
  watcher.stop = identity.watchSessionChanges(target, () => { watcher.rebuilds += 1 })
  return watcher
}

test('identité : après une connexion à un autre compte ailleurs, une lecture de cet onglet n\'obtient pas ses données', async () => {
  loginHere('x')
  const watcher = watch()
  loginElsewhere('y')

  await assert.rejects(client.get('/auth/me/'), isCanceled)

  assert.equal(callsTo('/api/v1/auth/me/').length, 0, 'aucune requête envoyée avec les jetons de y')
  assert.equal(watcher.rebuilds, 1, 'interface reconstruite')
  watcher.stop()
})

test('identité : un enregistrement lancé dans cet onglet après une connexion ailleurs n\'est pas exécuté sous l\'autre compte', async () => {
  loginHere('x')
  loginElsewhere('y')

  await assert.rejects(client.patch('/auth/me/', { first_name: 'Xavier' }), isCanceled)

  assert.deepEqual(server.writes, [], 'aucune écriture sur le compte y')
})

test('identité : requête lancée sous x, 401 reçu après une connexion à y ailleurs : ni renouvellement ni rejeu sous y', async () => {
  loginHere('x', { expired: true })
  server.meDelay = 30
  const pending = client.patch('/auth/me/', { first_name: 'Xavier' })
  await delay(10) // requête en vol avec l'access expiré de x
  const y = loginElsewhere('y')

  await assert.rejects(pending, isCanceled)

  assert.deepEqual(server.writes, [], 'aucune écriture, sous aucun compte')
  assert.equal(callsTo('/api/v1/auth/token/refresh/').length, 0, 'le refresh token de y n\'est pas utilisé')
  assert.equal(storedAccess(), y.access)
  assert.equal(storedRefresh(), y.refresh)
  assert.ok(server.validRefresh.has(y.refresh), 'la session de y reste valide')
})

test('identité : requête lancée sous x, reconnexion à y dans cet onglet, 401 tardif : pas de rejeu sous y', async () => {
  loginHere('x', { expired: true })
  server.meDelay = 30
  const pending = client.patch('/auth/me/', { first_name: 'Xavier' })
  await delay(10)
  const y = loginHere('y')

  await assert.rejects(pending, isCanceled)

  assert.deepEqual(server.writes, [])
  assert.equal(callsTo('/api/v1/auth/token/refresh/').length, 0)
  assert.equal(storedRefresh(), y.refresh)
})

test('identité : réponse de x arrivée après la connexion à y : non transmise à la page, session de y intacte', async () => {
  loginHere('x')
  server.meDelay = 30
  const pending = client.get('/auth/me/')
  await delay(10)
  const y = loginElsewhere('y')

  await assert.rejects(pending, isCanceled)

  assert.equal(storedAccess(), y.access)
  assert.equal(storedRefresh(), y.refresh)
  assert.equal(window.location.href, '/dashboard', 'aucune redirection')
})

test('identité : déconnexion dans un autre onglet : requête suivante annulée sans être envoyée, interface reconstruite', async () => {
  loginHere('x')
  const watcher = watch()
  logoutElsewhere()

  await assert.rejects(client.get('/auth/me/'), isCanceled)

  assert.equal(callsTo('/api/v1/auth/me/').length, 0)
  assert.equal(watcher.rebuilds, 1)
  watcher.stop()
})

test('identité : renouvellement ordinaire (même session, autre onglet ou cet onglet) : ni annulation ni reconstruction', async () => {
  loginHere('x', { expired: true })
  const watcher = watch()

  const renewed = await client.get('/auth/me/') // renouvellement dans cet onglet
  // rotation faite par un autre onglet de la même session : même identifiant, nouveaux jetons
  localStorage.setItem(identity.SESSION_KEY, JSON.stringify({ id: identity.tabSession(), ...issueFor('x') }))
  watcher.target.dispatchEvent(storageEvent(identity.SESSION_KEY))
  const next = await client.get('/auth/me/')

  assert.equal(renewed.data.email, 'x@example.com')
  assert.equal(next.data.email, 'x@example.com')
  assert.equal(watcher.rebuilds, 0, 'aucun rechargement intempestif')
  watcher.stop()
})

test('identité : surveillance de la session : seule une autre session (ou un effacement) reconstruit, une seule fois', () => {
  loginHere('x')
  const watcher = watch()

  watcher.target.dispatchEvent(storageEvent(null)) // effacement sans changement de session : rien
  watcher.target.dispatchEvent(storageEvent(identity.SESSION_KEY))
  assert.equal(watcher.rebuilds, 0, 'session inchangée')

  loginElsewhere('y')
  watcher.target.dispatchEvent(storageEvent(identity.SESSION_KEY))
  watcher.target.dispatchEvent(storageEvent(null))
  assert.equal(watcher.rebuilds, 1, 'reconstruction demandée une seule fois')

  watcher.stop()
  watcher.target.dispatchEvent(storageEvent(identity.SESSION_KEY))
  assert.equal(watcher.rebuilds, 1, 'plus aucune surveillance après l\'arrêt')
})

test('identité : connexion dans cet onglet après une déconnexion ailleurs : la requête de connexion est envoyée', async () => {
  loginHere('x')
  logoutElsewhere()

  await assert.rejects(authApi.login({ email: 'fictif@example.com', password: 'faux' }), (error) => {
    assert.equal(error.response.status, 401, 'réponse du serveur, pas une annulation')
    return true
  })
  assert.equal(callsTo('/api/v1/auth/login/').length, 1)
})

// ── Enregistrement unique de session (v0.6.2, S4) ─────────────────────────────

test('session : identifiant et jetons dans un seul enregistrement, nouvel identifiant à chaque connexion', async () => {
  const x = issueFor('x')
  const first = await beginSession(x)
  assert.deepEqual(JSON.parse(localStorage.getItem(identity.SESSION_KEY)), { id: first, ...x })
  assert.equal(identity.tabSession(), first)

  const second = await beginSession(issueFor('x'))
  assert.notEqual(second, first, 'une reconnexion au même compte est une nouvelle session')
  for (const key of ['access_token', 'refresh_token', 'session_id']) assert.equal(localStorage.getItem(key), null)
})

test('session : enregistrement illisible ou incomplet traité comme une absence de session', async () => {
  for (const raw of ['{', '"texte"', JSON.stringify({ id: 'a', access: 'b' }), JSON.stringify({ id: '', access: 'b', refresh: 'c' })]) {
    localStorage.setItem(identity.SESSION_KEY, raw)
    identity.bindTabToStoredSession()
    assert.equal(identity.readSession(), null, raw)
    assert.equal(identity.tabSession(), null, raw)
  }
  await assert.rejects(client.get('/auth/me/'))
  assert.equal(callsTo('/api/v1/auth/me/')[0].access, null, 'aucun jeton envoyé')
})

test('session : ancien stockage (jetons séparés) retiré au chargement, jamais repris, puis révoqué', async () => {
  const legacy = issueFor('x')
  localStorage.setItem('access_token', legacy.access)
  localStorage.setItem('refresh_token', legacy.refresh)
  localStorage.setItem('session_id', 'ancien')

  identity.bindTabToStoredSession() // chargement de la page
  for (const key of ['access_token', 'refresh_token', 'session_id']) assert.equal(localStorage.getItem(key), null)
  assert.equal(identity.readSession(), null, 'aucune session reprise')
  assert.equal(identity.tabSession(), null)

  await discardLegacySession()
  assert.ok(server.revoked.has(legacy.refresh), 'ancien refresh token révoqué')
  await discardLegacySession()
  assert.equal(callsTo('/api/v1/auth/logout/').length, 1, 'une seule révocation')
})

test('session : ancien stockage sans refresh token : retiré sans appel au serveur', async () => {
  localStorage.setItem('access_token', 'fake-access-orphelin')
  identity.bindTabToStoredSession()
  await discardLegacySession()

  assert.equal(localStorage.getItem('access_token'), null)
  assert.equal(callsTo('/api/v1/auth/logout/').length, 0)
})

test('session : session remplacée par cet onglet puis rétablie par une écriture en retard : retirée et révoquée', async () => {
  loginHere('x')
  const oldId = identity.tabSession()
  const y = issueFor('y')
  await beginSession(y) // reconnexion à y dans cet onglet : la session de x est remplacée
  // Écriture en retard d'un autre onglet : la session de x, renouvelée, remplace celle de y
  const zombie = issueFor('x')
  localStorage.setItem(identity.SESSION_KEY, JSON.stringify({ id: oldId, ...zombie }))

  await settleSessionChange()

  assert.equal(identity.readSession(), null, 'la session de x n\'est jamais réadoptée')
  assert.ok(server.revoked.has(zombie.refresh), 'jetons rétablis révoqués')
  assert.ok(!server.revoked.has(y.refresh), 'la session de y n\'est pas révoquée par cet onglet')
})

test('session : changement de session ordinaire (autre compte connecté ailleurs) : rien n\'est retiré', async () => {
  loginHere('x')
  const y = loginElsewhere('y')

  await settleSessionChange()

  assert.equal(storedRefresh(), y.refresh)
  assert.equal(callsTo('/api/v1/auth/logout/').length, 0)
})

test('identité : AuthContext ouvre la session par beginSession et surveille les autres onglets', () => {
  const source = readFileSync(new URL('../features/auth/AuthContext.jsx', import.meta.url), 'utf8')
  for (const action of ['authApi.login(credentials)', 'authApi.register(credentials)']) {
    const block = source.slice(source.indexOf(action))
    assert.ok(block.indexOf('await beginSession(data)') !== -1, `${action} : beginSession présent`)
  }
  assert.doesNotMatch(source, /localStorage/, 'aucun accès direct au stockage dans AuthContext')
  assert.match(source, /watchSessionChanges\(window, \(\) => settleSessionChange\(\)\.finally\(\(\) => window\.location\.reload\(\)\)\)/)
  assert.match(source, /discardLegacySession\(\)/)
})
