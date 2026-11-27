// Garde-fou statique (sans moteur de rendu) : la carte « Mon profil » doit contenir une adresse e-mail
// longue sans déborder sur petit écran. Le comportement réel est vérifié dans un navigateur (320 à 1366 px).
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const source = readFileSync(new URL('./DashboardPage.jsx', import.meta.url), 'utf8')

test("le bloc nom/e-mail peut rétrécir et couper une adresse longue", () => {
  assert.match(
    source,
    /<div className="[^"]*\bmin-w-0\b[^"]*\bwrap-anywhere\b[^"]*">\s*<p[^>]*>\{profile\.username\}<\/p>\s*<p[^>]*>\{profile\.email\}<\/p>/,
  )
})

test("l'avatar garde sa taille à côté d'un texte long", () => {
  assert.match(source, /<div className="[^"]*\bh-12 w-12 shrink-0\b[^"]*">\s*<User /)
})

test('les champs du profil coupent les mots trop longs', () => {
  assert.match(source, /<dl className="[^"]*\bwrap-anywhere\b[^"]*">/)
})
