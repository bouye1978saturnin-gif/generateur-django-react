import axios from 'axios'
import client from './client.js'

// Délai maximal de chaque appel de révocation : la déconnexion révoque sous le verrou commun aux onglets
// (voir session.js), qu'elle ne doit pas bloquer indéfiniment.
const REVOKE_TIMEOUT_MS = 30000

// Révocation d'une session déjà effacée du stockage local (voir endSession) : jetons passés explicitement,
// requêtes directes (sans l'intercepteur, qui lirait le stockage vide). Si l'access token a expiré, le refresh
// capturé est renouvelé, puis le refresh issu de la rotation est révoqué : aucun ne reste valide.
async function revokeSession(access, refresh) {
  const logout = (accessToken, refreshToken) => axios.post('/api/v1/auth/logout/', { refresh: refreshToken },
    { headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : {}, timeout: REVOKE_TIMEOUT_MS })
  try {
    await logout(access, refresh)
  } catch (error) {
    if (error.response?.status !== 401) throw error
    const { data } = await axios.post('/api/v1/auth/token/refresh/', { refresh }, { timeout: REVOKE_TIMEOUT_MS })
    await logout(data.access, data.refresh ?? refresh)
  }
}

export const authApi = {
  register: (data) => client.post('/auth/register/', data),
  login: (data) => client.post('/auth/login/', data),
  // Le refresh token est inséré par l'intercepteur au moment de l'envoi (voir client.js)
  logout: () => client.post('/auth/logout/', null, { sendRefreshToken: true }),
  revokeSession,
  me: () => client.get('/auth/me/'),
  refreshToken: (refresh) => client.post('/auth/token/refresh/', { refresh }),
}
