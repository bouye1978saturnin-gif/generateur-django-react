import { test } from 'node:test'
import assert from 'node:assert/strict'
import { MENU_ID, menuButtonProps, menuReducer, navigationLinks } from './navigation.js'

test('navigation : liens d\'un visiteur non connecté', () => {
  const links = navigationLinks(false)
  assert.deepEqual(links.map((l) => l.to), ['/login', '/register'])
  assert.equal(links.find((l) => l.to === '/register').primary, true, 'inscription mise en avant')
})

test('navigation : liens d\'un utilisateur connecté (jamais connexion ni inscription)', () => {
  const links = navigationLinks(true)
  assert.deepEqual(links.map((l) => l.to), ['/dashboard'])
})

test('menu mobile : fermé au départ, le bouton l\'ouvre puis le ferme', () => {
  let open = false
  open = menuReducer(open, 'toggle')
  assert.equal(open, true)
  open = menuReducer(open, 'toggle')
  assert.equal(open, false)
})

test('menu mobile : fermé après navigation, déconnexion ou touche Échap', () => {
  for (const action of ['navigate', 'logout', 'escape', 'close']) {
    assert.equal(menuReducer(true, action), false, action)
    assert.equal(menuReducer(false, action), false, `${action} sur un menu déjà fermé`)
  }
})

test('menu mobile : une action inconnue ne change rien', () => {
  assert.equal(menuReducer(true, 'inconnue'), true)
  assert.equal(menuReducer(false, 'inconnue'), false)
})

test('menu mobile : attributs d\'accessibilité du bouton', () => {
  assert.deepEqual(menuButtonProps(false), {
    'aria-expanded': false, 'aria-controls': MENU_ID, 'aria-label': 'Ouvrir le menu',
  })
  assert.equal(menuButtonProps(true)['aria-expanded'], true)
  assert.equal(menuButtonProps(true)['aria-label'], 'Fermer le menu')
})
