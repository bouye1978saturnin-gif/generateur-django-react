import { authApi } from '../../api/auth.js'
import {
  closeSession, openSession, takeLegacyTokens, takeZombieSession, withSessionLock,
} from '../../api/sessionIdentity.js'

// Ouverture et fin de session côté client, isolées d'AuthContext pour être testables sans DOM.
// Toutes les écritures de la session se font sous le verrou commun aux onglets (voir sessionIdentity.js).

async function revoke(record) {
  if (!record?.refresh) return
  try {
    await authApi.revokeSession(record.access, record.refresh)
  } catch {
    // Session déjà effacée localement : token refusé, erreur serveur ou serveur injoignable
  }
}

// Connexion ou inscription réussie dans cet onglet : nouvelle session (nouvel identifiant) avec ses jetons.
export function beginSession({ access, refresh }) {
  return withSessionLock(() => openSession(access, refresh))
}

// Déconnexion dans cet onglet. La session est effacée AVANT l'appel réseau : un rechargement ou une fermeture de
// l'onglet pendant la révocation ne laisse aucun jeton dans le navigateur. La révocation porte sur les jetons
// effacés et se fait sous le verrou : un renouvellement attendu dans un autre onglet ne peut plus les utiliser.
// Si le stockage contient déjà la session d'un autre compte (connexion ailleurs), elle n'est ni effacée ni révoquée.
export function endSession() {
  return withSessionLock(async () => {
    await revoke(closeSession())
  })
}

// Changement de session détecté (autre onglet) : avant la reconstruction de l'interface, une session que cet
// onglet avait remplacée ou fermée et qu'une écriture en retard a rétablie est retirée, puis révoquée.
export async function settleSessionChange() {
  await revoke(await withSessionLock(() => takeZombieSession()))
}

// Ancien stockage (deux clés séparées, versions antérieures) retiré au chargement : ses jetons sont révoqués.
// L'utilisateur se reconnecte une fois ; aucun jeton n'est repris dans le nouvel enregistrement.
export async function discardLegacySession() {
  await revoke(takeLegacyTokens())
}
