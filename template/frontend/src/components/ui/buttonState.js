// Logique d'état du bouton (sans JSX : testée par node:test, voir buttonState.test.js)

// Attributs appliqués APRÈS les propriétés transmises au <button> : un `disabled={false}` explicite ne peut
// plus réactiver un bouton en cours de chargement (double soumission d'un formulaire).
export function buttonStateProps({ loading = false, disabled = false } = {}) {
  const busy = Boolean(loading)
  return {
    disabled: busy || Boolean(disabled),
    'aria-busy': busy || undefined,
  }
}
