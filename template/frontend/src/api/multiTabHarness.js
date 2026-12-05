// Banc d'essai de plusieurs onglets pour les tests du client API (`npm test`, node --test, sans dépendance).
// Fichier de test uniquement : il n'est importé par aucun module de l'application.
//
// Modèle du stockage des navigateurs. Chaque onglet lit et écrit localStorage dans SA copie locale :
//   - une écriture modifie aussitôt la copie de l'onglet, puis atteint le stockage commun ; les autres onglets ne la
//     reçoivent que lorsque le test la leur transmet (`deliver`) : leur copie peut donc rester en retard aussi longtemps
//     que le test le décide, sans aucune hypothèse de durée ;
//   - `holdWrites` retient en plus les écritures d'un onglet avant le stockage commun (envoi en retard) ;
//   - le stockage commun applique les écritures dans leur ordre d'arrivée (la dernière l'emporte) ; une copie
//     n'accepte jamais une valeur plus ancienne que sa propre dernière écriture sur la même clé ;
//   - un événement `storage` est émis dans un onglet quand il reçoit l'écriture d'un autre onglet.
// Web Locks (`navigator.locks`) est simulé par un verrou exclusif commun, servi dans l'ordre des demandes ; il peut
// être retiré (`locks: false`) pour reproduire un navigateur ou un contexte non sécurisé qui ne le fournit pas.
//
// Chaque onglet charge sa propre instance des modules de l'application (état de module distinct) ; leurs
// références à localStorage, window et navigator désignent celles de l'onglet.
import * as nodeModule from 'node:module'
import axios, { AxiosError } from 'axios'

// Crochets de chargement : synchrones avec registerHooks (Node.js 22.15+), asynchrones avec register (Node.js 20.19+).
function resolveHook(specifier, context, next) {
  const marker = '?onglet='
  const parent = context.parentURL ?? ''
  const finish = (result) => {
    if (parent.includes(marker) && specifier.startsWith('.') && result.url.startsWith('file:') && !result.url.includes('?')) {
      return { ...result, url: result.url + parent.slice(parent.indexOf(marker)) }
    }
    return result
  }
  const result = next(specifier, context)
  return typeof result?.then === 'function' ? result.then(finish) : finish(result)
}

function loadHook(url, context, next) {
  const marker = '?onglet='
  const finish = (result) => {
    if (!url.includes(marker) || result.format !== 'module') return result
    const name = decodeURIComponent(url.slice(url.indexOf(marker) + marker.length))
    const prelude = `const { localStorage, window, navigator } = globalThis.__onglets[${JSON.stringify(name)}];`
    return { ...result, source: prelude + String(result.source) }
  }
  const result = next(url, context)
  return typeof result?.then === 'function' ? result.then(finish) : finish(result)
}

if (nodeModule.registerHooks) {
  nodeModule.registerHooks({ resolve: resolveHook, load: loadHook })
} else {
  const hooks = `export const resolve = ${resolveHook}\nexport const load = ${loadHook}\n`
  nodeModule.register(`data:text/javascript,${encodeURIComponent(hooks)}`)
}

const tick = () => new Promise((resolve) => setTimeout(resolve, 1))

// Laisse s'exécuter toutes les tâches en attente (réponses du faux serveur, promesses, verrous).
export async function settle(rounds = 15) {
  for (let i = 0; i < rounds; i += 1) await tick()
}

// ── Faux serveur Django (Simple JWT : rotation et liste noire des refresh tokens) ──────────────────────────────

export function createServer() {
  const server = {
    accountOf: new Map(), // jeton -> compte
    validAccess: new Set(),
    validRefresh: new Set(),
    revoked: new Set(),
    calls: [], // { path, method, account, tab, shown, refresh } ; shown = compte affiché par l'onglet à l'envoi
    writes: [], // PATCH /auth/me/ exécutés : { account, tab, shown, body }
    gates: new Map(), // chemin -> file de réponses retenues par le test
    counter: 0,
  }

  server.issue = (account, { expired = false } = {}) => {
    server.counter += 1
    const access = `fake-access-${account}-${server.counter}${expired ? '-expired' : ''}`
    const refresh = `fake-refresh-${account}-${server.counter}`
    server.accountOf.set(access, account)
    server.accountOf.set(refresh, account)
    if (!expired) server.validAccess.add(access)
    server.validRefresh.add(refresh)
    return { access, refresh }
  }

  // Retient la prochaine réponse à `path` ; renvoie la fonction qui la libère.
  server.hold = (path) => {
    let release
    const gate = new Promise((resolve) => { release = resolve })
    if (!server.gates.has(path)) server.gates.set(path, [])
    server.gates.get(path).push(gate)
    return () => release()
  }

  server.callsTo = (path) => server.calls.filter((call) => call.path === path)

  const respond = (config, status, data) => {
    const response = { data, status, statusText: String(status), headers: {}, config, request: {} }
    if (status >= 200 && status < 300) return response
    throw new AxiosError(`Request failed with status code ${status}`, AxiosError.ERR_BAD_REQUEST, config, {}, response)
  }

  server.adapter = async (config) => {
    const path = config.url.startsWith('/api/') ? config.url : `${config.baseURL ?? ''}${config.url}`
    const body = typeof config.data === 'string' ? JSON.parse(config.data) : (config.data ?? {})
    const header = (name) => config.headers?.[name] ?? config.headers?.get?.(name) ?? null
    const access = header('Authorization')?.replace('Bearer ', '') ?? null
    const tab = header('X-Onglet')
    const shown = header('X-Compte-Affiche') || null
    const call = { path, method: config.method, account: server.accountOf.get(access) ?? null, tab, shown, refresh: body.refresh }
    server.calls.push(call)
    // La requête est traitée par le serveur dès son arrivée ; seule la RÉPONSE peut être retenue par le test.
    const gate = server.gates.get(path)?.shift()
    let outcome
    try {
      outcome = { response: handle(config, path, body, access, call) }
    } catch (error) {
      outcome = { error }
    }
    await (gate ?? tick())
    if (outcome.error) throw outcome.error
    return outcome.response
  }

  function handle(config, path, body, access, { tab, shown }) {
    switch (path) {
      case '/api/v1/auth/login/':
        return respond(config, 401, { detail: 'No active account found with the given credentials' })
      case '/api/v1/auth/token/refresh/': {
        if (!server.validRefresh.has(body.refresh)) return respond(config, 401, { code: 'token_not_valid' })
        server.validRefresh.delete(body.refresh)
        server.revoked.add(body.refresh)
        const renewed = server.issue(server.accountOf.get(body.refresh))
        return respond(config, 200, renewed)
      }
      case '/api/v1/auth/me/': {
        if (!server.validAccess.has(access)) return respond(config, 401, { detail: 'expired' })
        const account = server.accountOf.get(access)
        if (config.method === 'patch') {
          server.writes.push({ account, tab, shown, body })
          return respond(config, 200, body)
        }
        return respond(config, 200, { email: `${account}@example.com` })
      }
      case '/api/v1/auth/logout/':
        if (!server.validAccess.has(access)) return respond(config, 401, { detail: 'expired' })
        if (!server.validRefresh.has(body.refresh)) return respond(config, 400, { detail: 'Token invalide.' })
        server.validRefresh.delete(body.refresh)
        server.revoked.add(body.refresh)
        return respond(config, 200, { detail: 'Déconnexion réussie.' })
      default:
        return respond(config, 404, {})
    }
  }

  axios.defaults.adapter = server.adapter
  return server
}

// ── Navigateur : stockage commun, copies par onglet, verrou commun ────────────────────────────────────────────

class SharedLocks {
  constructor() {
    this.queues = new Map()
    this.handoff = null // appelé avant chaque attribution du verrou (ex. : propagation des écritures)
  }

  request(name, ...args) {
    const callback = args[args.length - 1]
    if (!this.queues.has(name)) this.queues.set(name, Promise.resolve())
    const run = this.queues.get(name).then(() => this.handoff?.()).then(() => callback({ name, mode: 'exclusive' }))
    this.queues.set(name, run.then(() => {}, () => {}))
    return run
  }
}

export function createBrowser({ locks = true } = {}) {
  const shared = new Map() // clé -> { value, seq }
  const history = [] // écritures appliquées au stockage commun, dans l'ordre : { key, value, tab }
  const tabs = []
  let seq = 0
  const sharedLocks = locks ? new SharedLocks() : undefined

  function commit(origin, key, value) {
    seq += 1
    const old = shared.get(key)?.value ?? null
    if (value === null) shared.delete(key)
    else shared.set(key, { value, seq })
    history.push({ key, value, tab: origin.name })
    origin.ownSeq.set(key, seq)
    origin.pendingKeys.delete(key)
    for (const tab of tabs) if (tab !== origin) tab.inbox.push({ key, value, old, seq })
  }

  async function openTab(name, modules) {
    const cache = new Map()
    for (const [key, entry] of shared) cache.set(key, entry.value)
    const target = new EventTarget()
    const tab = {
      name,
      inbox: [],
      outbox: [],
      ownSeq: new Map(),
      pendingKeys: new Set(),
      holdWrites: false,
      reloads: 0,
      displayed: null,
      window: Object.assign(target, {
        location: {
          href: '/dashboard',
          reload: () => { tab.reloads += 1 },
        },
      }),
    }
    const write = (key, value) => {
      if (value === null) cache.delete(key)
      else cache.set(key, String(value))
      tab.pendingKeys.add(key)
      if (tab.holdWrites) tab.outbox.push([key, value === null ? null : String(value)])
      else commit(tab, key, value === null ? null : String(value))
    }
    tab.localStorage = {
      getItem: (key) => (cache.has(key) ? cache.get(key) : null),
      setItem: (key, value) => write(key, value),
      removeItem: (key) => write(key, null),
    }
    tab.navigator = sharedLocks ? { locks: sharedLocks } : {}
    // Transmet à cet onglet les écritures des autres onglets déjà parvenues au stockage commun.
    tab.deliver = () => {
      for (const { key, value, old, seq: at } of tab.inbox.splice(0)) {
        if (tab.pendingKeys.has(key) || (tab.ownSeq.get(key) ?? 0) > at) continue
        if (value === null) cache.delete(key)
        else cache.set(key, value)
        tab.window.dispatchEvent(Object.assign(new Event('storage'), { key, oldValue: old, newValue: value }))
      }
    }
    // Fermeture de l'onglet : il ne reçoit plus rien et son état disparaît avec lui.
    tab.close = () => {
      tabs.splice(tabs.indexOf(tab), 1)
      tab.inbox.length = 0
    }
    // Envoie au stockage commun les écritures retenues de cet onglet.
    tab.releaseWrites = () => {
      tab.holdWrites = false
      for (const [key, value] of tab.outbox.splice(0)) commit(tab, key, value)
    }
    tab.cache = cache
    globalThis.__onglets ??= {}
    globalThis.__onglets[name] = tab
    tabs.push(tab)
    tab.modules = {}
    for (const [alias, path] of Object.entries(modules)) {
      tab.modules[alias] = await import(`${path}?onglet=${encodeURIComponent(name)}`)
    }
    return tab
  }

  return {
    shared,
    history,
    tabs,
    openTab,
    locks: sharedLocks,
    deliverAll: () => tabs.forEach((tab) => tab.deliver()),
    read: (key) => shared.get(key)?.value ?? null,
  }
}

// Marque les requêtes envoyées par le client d'un onglet, avec le compte que l'onglet affiche à cet instant
// (en-têtes lus par le faux serveur uniquement).
export function tagRequests(client, tab) {
  client.interceptors.request.use((config) => {
    config.headers['X-Onglet'] = tab.name
    config.headers['X-Compte-Affiche'] = tab.displayed ?? ''
    return config
  })
}

// Garantie d'identité : toute requête d'un onglet portant un jeton est exécutée sous le compte qu'il affiche.
export function identityViolations(server) {
  return server.calls.filter((call) => call.tab && call.account !== null && call.account !== call.shown)
}
