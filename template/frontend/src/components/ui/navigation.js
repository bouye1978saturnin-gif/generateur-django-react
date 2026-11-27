// Logique de la barre de navigation (sans JSX : testée par node:test, voir navigation.test.js)

export const MENU_ID = 'menu-mobile'

// Liens selon l'état de connexion : une seule liste pour l'affichage ordinateur et le menu mobile.
// Pour ajouter une page, ajouter un lien ici (et sa route dans src/routes/AppRouter.jsx).
export function navigationLinks(isAuthenticated) {
  if (isAuthenticated) {
    return [{ to: '/dashboard', label: 'Tableau de bord' }]
  }
  return [
    { to: '/login', label: 'Connexion' },
    { to: '/register', label: "S'inscrire", primary: true },
  ]
}

// État du menu mobile (ouvert : true). Toute action autre que « toggle » le ferme.
export function menuReducer(open, action) {
  switch (action) {
    case 'toggle':
      return !open
    case 'navigate': // lien suivi, retour arrière ou redirection
    case 'logout':
    case 'escape':
    case 'close':
      return false
    default:
      return open
  }
}

// Attributs d'accessibilité du bouton qui ouvre et ferme le menu
export function menuButtonProps(open) {
  return {
    'aria-expanded': open,
    'aria-controls': MENU_ID,
    'aria-label': open ? 'Fermer le menu' : 'Ouvrir le menu',
  }
}
