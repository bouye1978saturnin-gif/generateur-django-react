// Plusieurs onglets, copies locales du stockage en retard (v0.6.2, S4) : `npm test` (node --test, sans dépendance).
// Modèle de navigateur et faux serveur : multiTabHarness.js. Les retards de propagation sont décidés par chaque test
// (aucune durée supposée) ; chaque scénario est joué avec Web Locks et sans Web Locks (comportement de repli).
// Tous les jetons et comptes (« x », « y », « z ») sont fictifs.
import { test, beforeEach, afterEach } from 'node:test'
import assert from 'node:assert/strict'
import axios from 'axios'
import { createBrowser, createServer, identityViolations, settle, tagRequests } from './multiTabHarness.js'

const MODULES = { client: './client.js', identity: './sessionIdentity.js', session: '../features/auth/session.js' }
const REFRESH = '/api/v1/auth/token/refresh/'
const ME = '/api/v1/auth/me/'
const isCanceled = (error) => axios.isCancel(error)

let server
let browser
let counter = 0

beforeEach(() => {
  server = createServer()
})

// Garantie vérifiée après CHAQUE scénario : aucune requête d'un onglet n'a été exécutée sous un autre compte que
// celui qu'il affichait, et aucune écriture non plus.
afterEach(() => {
  assert.deepEqual(identityViolations(server), [], 'requête exécutée sous un autre compte que celui affiché')
  assert.deepEqual(server.writes.filter((w) => w.account !== w.shown), [], 'écriture sous un autre compte')
})

// Onglet chargé : il adopte la session stockée (vue par SA copie) et surveille les changements comme AuthContext.
async function open(prefix) {
  counter += 1
  const tab = await browser.openTab(`${prefix}-${counter}`, MODULES)
  const { client, identity, session } = tab.modules
  tagRequests(client.default, tab)
  const record = identity.readSession()
  tab.displayed = record ? server.accountOf.get(record.access) : null
  tab.rebuilds = 0
  tab.settled = session.settleSessionChange() // montage d'AuthContext
  identity.watchSessionChanges(tab.window, () => {
    tab.rebuilds += 1
    tab.settled = session.settleSessionChange().finally(() => tab.window.location.reload())
  })
  return tab
}

async function login(tab, account, options) {
  const tokens = server.issue(account, options)
  await tab.modules.session.beginSession(tokens)
  tab.displayed = account
  return tokens
}

const client = (tab) => tab.modules.client.default
const stored = () => {
  const raw = browser.read('auth_session')
  return raw === null ? null : JSON.parse(raw)
}
const accountStored = () => (stored() ? server.accountOf.get(stored().access) : null)

async function quiesce(...tabs) {
  await settle()
  browser.deliverAll()
  await settle()
  await Promise.all(tabs.map((tab) => tab.settled))
  browser.deliverAll()
  await settle()
}

for (const locks of [true, false]) {
  const mode = locks ? 'avec Web Locks' : 'sans Web Locks'
  const scenario = (title, body) => test(`${mode} : ${title}`, async () => {
    browser = createBrowser({ locks })
    await body()
  })

  scenario('R6 : renouvellement tardif de x pendant la connexion de y dans un autre onglet : y n\'agit jamais sous x', async () => {
    const a = await open('A')
    await login(a, 'x', { expired: true })
    const b = await open('B') // chargé avec la session de x
    browser.deliverAll()

    const release = server.hold(REFRESH)
    const pendingA = client(a).get('/auth/me/').catch((error) => error)
    await settle() // A : 401, renouvellement en vol
    const loggingIn = login(b, 'y') // la copie de A ne reçoit rien
    await settle()
    release()
    await pendingA
    await loggingIn
    await quiesce(a, b)

    const writeB = await client(b).patch('/auth/me/', { first_name: 'Yvonne' }).catch((error) => error)
    if (locks) {
      // La connexion attend le verrou : elle s'écrit APRÈS le renouvellement de x et l'emporte
      assert.equal(accountStored(), 'y')
      assert.equal(writeB.status, 200)
      assert.deepEqual(server.writes.map((w) => [w.tab, w.account]), [[b.name, 'y']])
      assert.equal(a.rebuilds, 1, 'A, qui affichait x, est reconstruit')
    } else {
      // Sans verrou, le renouvellement de x (copie de A en retard) écrase la session de y : B ne l'adopte pas,
      // retire la session de x qu'il avait remplacée et la révoque ; tous les onglets se reconstruisent.
      assert.ok(isCanceled(writeB), 'écriture de B annulée, jamais exécutée sous x')
      assert.deepEqual(server.writes, [])
      assert.equal(stored(), null)
      assert.equal(server.validRefresh.size, 1, 'seul le refresh de y, perdu par le navigateur, reste valide')
      assert.ok(b.rebuilds >= 1 && a.rebuilds >= 1)
    }
  })

  scenario('R6 bis : un onglet rechargé après le conflit affiche le compte dont il utilise les jetons', async () => {
    const a = await open('A')
    await login(a, 'x', { expired: true })
    const b = await open('B')
    const release = server.hold(REFRESH)
    const pendingA = client(a).get('/auth/me/').catch((error) => error)
    await settle()
    const loggingIn = login(b, 'y')
    await settle()
    release()
    await pendingA
    await loggingIn
    await quiesce(a, b)

    const a2 = await open('A-recharge')
    const result = await client(a2).get('/auth/me/').catch((error) => error)
    if (a2.displayed === null) assert.equal(result.response.status, 401, 'aucune session : aucun jeton envoyé')
    else assert.equal(result.data.email, `${a2.displayed}@example.com`)
  })

  scenario('R8 : déconnexion dans B pendant le renouvellement de A : la session de x n\'est pas ressuscitée', async () => {
    const a = await open('A')
    await login(a, 'x', { expired: true })
    const b = await open('B')
    const release = server.hold(REFRESH)
    const pendingA = client(a).get('/auth/me/').catch((error) => error)
    await settle()
    const ending = b.modules.session.endSession()
    await settle()
    release()
    await pendingA
    await ending
    await quiesce(a, b)

    assert.equal(stored(), null, 'aucune session dans le navigateur après la déconnexion')
    const c = await open('C')
    assert.equal(c.displayed, null)
    const result = await client(c).get('/auth/me/').catch((error) => error)
    assert.equal(result.response.status, 401, 'un nouvel onglet n\'agit sous aucun compte')
    if (!locks) assert.equal(server.validRefresh.size, 0, 'jetons rétablis par erreur retirés puis révoqués')
  })

  scenario('R8 ter : session rétablie après une déconnexion dans un onglet aussitôt fermé : retirée par les autres', async () => {
    const a = await open('A')
    await login(a, 'x', { expired: true })
    const b = await open('B')
    if (locks) a.holdWrites = true // avec verrou : seule une écriture arrivée en retard peut rétablir la session
    const release = server.hold(REFRESH)
    const pendingA = client(a).get('/auth/me/').catch((error) => error)
    await settle()
    if (!locks) await b.modules.session.endSession()
    release()
    await pendingA
    if (locks) await b.modules.session.endSession()
    b.close() // l'onglet de la déconnexion est fermé : il ne verra pas la session rétablie
    if (locks) a.releaseWrites()
    await settle()
    const late = await open('D') // onglet ouvert pendant que la session de x est rétablie dans le stockage
    await quiesce(a, late)

    assert.equal(late.modules.identity.tabSession(), null, 'session terminée jamais adoptée au chargement')
    assert.equal(stored(), null, 'session de x retirée')
    assert.ok(![...server.validRefresh].some((token) => server.accountOf.get(token) === 'x'), 'jetons de x révoqués')
    const result = await client(late).get('/auth/me/').catch((error) => error)
    assert.equal(result.response?.status, 401, 'aucun compte utilisé par un onglet déconnecté')
  })

  scenario('déconnexion lente dans B (révocation en cours), renouvellement de A en attente : session jamais rétablie', async () => {
    const a = await open('A')
    await login(a, 'x', { expired: true })
    const b = await open('B')
    const release = server.hold('/api/v1/auth/logout/') // 1re étape de la révocation retenue
    const ending = b.modules.session.endSession()
    await settle()
    const pendingA = client(a).get('/auth/me/').catch((error) => error) // copie de A en retard
    await settle()
    release()
    await ending
    await pendingA
    await quiesce(a, b)

    const removal = browser.history.findIndex((w) => w.key === 'auth_session' && w.value === null)
    const rewritten = browser.history.slice(removal + 1).filter((w) => w.key === 'auth_session' && w.value !== null)
    if (locks) assert.deepEqual(rewritten, [], 'avec le verrou : A renouvelle après la révocation, refusé')
    assert.equal(stored(), null)
    assert.equal(server.validRefresh.size, 0, 'aucun refresh token de x ne reste valide')
  })

  scenario('déconnexion dans B, puis renouvellement de A dont la copie est en retard : refusé, aucune session', async () => {
    const a = await open('A')
    await login(a, 'x', { expired: true })
    const b = await open('B')
    await b.modules.session.endSession() // révoque le refresh de x
    const result = await client(a).get('/auth/me/').catch((error) => error) // A n'a rien reçu
    await quiesce(a, b)

    assert.equal(result.response?.status, 401)
    assert.equal(stored(), null)
    assert.equal(server.validRefresh.size, 0)
    assert.equal(a.window.location.href, '/login')
  })

  scenario('connexions simultanées à y et z dans deux onglets : une seule session, chaque onglet affiche la sienne', async () => {
    const a = await open('A')
    await login(a, 'x')
    const b = await open('B')
    const c = await open('C')
    await Promise.all([login(b, 'y'), login(c, 'z')]) // aucune copie à jour
    await quiesce(a, b, c)

    assert.ok(['y', 'z'].includes(accountStored()), 'la dernière connexion l\'emporte')
    const loser = accountStored() === 'y' ? c : b
    assert.equal(loser.rebuilds, 1, 'l\'onglet dont la connexion a été remplacée se reconstruit')
    const write = await client(loser).patch('/auth/me/', { first_name: 'Perdant' }).catch((error) => error)
    assert.ok(isCanceled(write), 'jamais exécutée sous l\'autre compte')
  })

  scenario('renouvellements concurrents de la même session (copie à jour à la prise du verrou) : un seul refresh', async () => {
    const a = await open('A')
    await login(a, 'x', { expired: true })
    const c = await open('C')
    if (browser.locks) browser.locks.handoff = () => browser.deliverAll()
    const release = server.hold(REFRESH)
    const pendingA = client(a).get('/auth/me/')
    const pendingC = client(c).get('/auth/me/').catch((error) => error)
    await settle()
    release()
    const [resultA, resultC] = [await pendingA, await pendingC]
    await quiesce(a, c)

    assert.equal(resultA.data.email, 'x@example.com')
    if (locks) {
      assert.equal(resultC.data.email, 'x@example.com', 'C reprend les jetons renouvelés par A')
      assert.equal(server.callsTo(REFRESH).length, 1)
      assert.equal(accountStored(), 'x')
    } else {
      // Sans verrou : les deux onglets présentent le même refresh ; le second est refusé (rotation), sans effacer
      // la session renouvelée si sa copie l'a reçue. Aucune exécution sous un autre compte dans tous les cas.
      assert.equal(server.callsTo(REFRESH).length, 2)
    }
  })

  scenario('renouvellements concurrents, copie de C en retard : échec sûr (session retirée), jamais un autre compte', async () => {
    const a = await open('A')
    await login(a, 'x', { expired: true })
    const c = await open('C')
    const release = server.hold(REFRESH)
    const pendingA = client(a).get('/auth/me/').catch((error) => error)
    const pendingC = client(c).get('/auth/me/').catch((error) => error)
    await settle()
    release()
    await Promise.all([pendingA, pendingC])
    await quiesce(a, c)

    // Limite documentée : disponibilité (déconnexion), pas d'identité
    assert.ok(stored() === null || accountStored() === 'x')
  })

  scenario('écriture d\'un renouvellement retenue avant le stockage commun : le verrou ne suffit pas, la session est retirée', async () => {
    const a = await open('A')
    await login(a, 'x', { expired: true })
    const b = await open('B')
    a.holdWrites = true // les écritures de A atteindront le stockage commun en retard
    const result = await client(a).get('/auth/me/') // renouvellement terminé dans A (copie locale)
    await login(b, 'y') // verrou libre : la session de y est écrite
    a.releaseWrites() // l'écriture de x arrive APRÈS celle de y
    await quiesce(a, b)

    assert.equal(result.data.email, 'x@example.com', 'A agit sous x, qu\'il affiche')
    assert.equal(stored(), null, 'la session de x rétablie par erreur est retirée par B')
    assert.ok(![...server.validRefresh].some((token) => server.accountOf.get(token) === 'x'), 'jetons de x révoqués')
    const write = await client(b).patch('/auth/me/', { first_name: 'Yvonne' }).catch((error) => error)
    assert.ok(isCanceled(write))
  })

  scenario('onglet en retard : agit encore sous le compte qu\'il affiche, puis s\'arrête dès qu\'il reçoit le changement', async () => {
    const a = await open('A')
    await login(a, 'x')
    const b = await open('B')
    await login(b, 'y')

    const before = await client(a).patch('/auth/me/', { first_name: 'Xavier' }) // A n'a rien reçu
    browser.deliverAll()
    const after = await client(a).patch('/auth/me/', { first_name: 'Xavier 2' }).catch((error) => error)
    await quiesce(a, b)

    assert.equal(before.status, 200)
    assert.deepEqual(server.writes.map((w) => [w.tab, w.account]), [[a.name, 'x']], 'sous x, que A affiche')
    assert.ok(isCanceled(after), 'annulée dès la réception de la connexion de y')
    assert.equal(a.rebuilds, 1)
  })

  scenario('requête de x en vol, réponse reçue après la connexion de y : non transmise, ni renouvellement ni rejeu', async () => {
    const a = await open('A')
    await login(a, 'x', { expired: true })
    const b = await open('B')
    const release = server.hold(ME)
    const pending = client(a).patch('/auth/me/', { first_name: 'Xavier' }).catch((error) => error)
    await settle()
    await login(b, 'y')
    browser.deliverAll()
    release()
    const result = await pending
    await quiesce(a, b)

    assert.ok(isCanceled(result))
    assert.equal(server.callsTo(REFRESH).length, 0, 'le refresh de y n\'est jamais utilisé par A')
    assert.equal(accountStored(), 'y')
  })
}
