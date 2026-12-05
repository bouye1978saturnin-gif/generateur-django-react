import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { buttonStateProps } from './buttonState.js'

const button = readFileSync(new URL('./Button.jsx', import.meta.url), 'utf8')

test('bouton : désactivé et occupé pendant le chargement, même avec disabled={false}', () => {
  assert.deepEqual(buttonStateProps({ loading: true, disabled: false }), { disabled: true, 'aria-busy': true })
  assert.deepEqual(buttonStateProps({ loading: true }), { disabled: true, 'aria-busy': true })
})

test('bouton : actif hors chargement, sans aria-busy', () => {
  assert.deepEqual(buttonStateProps({ loading: false, disabled: false }), { disabled: false, 'aria-busy': undefined })
  assert.deepEqual(buttonStateProps(), { disabled: false, 'aria-busy': undefined })
})

test('bouton : disabled explicite respecté hors chargement', () => {
  assert.deepEqual(buttonStateProps({ loading: false, disabled: true }), { disabled: true, 'aria-busy': undefined })
})

test("bouton : l'état calculé est appliqué après les propriétés transmises (aucun écrasement)", () => {
  const spread = button.indexOf('{...props}')
  const state = button.indexOf('{...buttonStateProps({ loading, disabled })}')
  assert.ok(spread !== -1 && state !== -1, 'les deux décompositions sont présentes')
  assert.ok(spread < state, '{...props} doit précéder {...buttonStateProps(...)}')
  assert.match(button, /^\s*disabled = false,$/m, 'disabled est extrait des propriétés transmises')
  assert.doesNotMatch(button, /\bdisabled=\{/, 'aucun attribut disabled écrit avant ou après la décomposition')
})

test("bouton : l'icône de chargement est ignorée par les lecteurs d'écran", () => {
  assert.match(button, /<Loader2 [^>]*aria-hidden="true"/)
})

for (const page of ['LoginPage', 'RegisterPage']) {
  test(`${page} : bouton rétabli après succès ou erreur (setLoading(false) dans finally)`, () => {
    const source = readFileSync(new URL(`../../pages/${page}.jsx`, import.meta.url), 'utf8')
    assert.match(source, /setLoading\(true\)[\s\S]*\} finally \{\s*setLoading\(false\)/)
    assert.match(source, /<Button type="submit" loading=\{loading\}/)
  })
}
