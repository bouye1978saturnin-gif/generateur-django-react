import { createContext, useCallback, useContext, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { authApi } from '../../api/auth'
import { tabSession, watchSessionChanges } from '../../api/sessionIdentity'
import { beginSession, discardLegacySession, endSession, settleSessionChange } from './session'

const AuthContext = createContext(null)

export function AuthProvider({ children }) {
  const navigate = useNavigate()
  const [user, setUser] = useState(null)
  // Session de l'onglet (voir sessionIdentity.js) : celle sous laquelle cette interface est construite
  const [isAuthenticated, setAuthenticated] = useState(() => tabSession() !== null)

  // Connexion ou déconnexion dans un autre onglet : la page est rechargée pour reconstruire l'interface sous la
  // session réellement stockée (après retrait d'une session périmée rétablie par erreur, voir session.js).
  // client.js annule déjà toute requête de l'ancienne session (envoi, nouvelle tentative ou réponse tardive) ;
  // un renouvellement ordinaire des jetons ne déclenche aucun rechargement.
  useEffect(() => {
    discardLegacySession()
    settleSessionChange() // session terminée rétablie par erreur avant ce chargement : retirée et révoquée
    return watchSessionChanges(window, () => settleSessionChange().finally(() => window.location.reload()))
  }, [])

  const login = useCallback(async (credentials) => {
    const { data } = await authApi.login(credentials)
    await beginSession(data) // un seul enregistrement : nouvel identifiant et jetons (voir sessionIdentity.js)
    setAuthenticated(true)
    const { data: profile } = await authApi.me()
    setUser(profile)
    return profile
  }, [])

  const register = useCallback(async (credentials) => {
    const { data } = await authApi.register(credentials)
    await beginSession(data)
    setAuthenticated(true)
    setUser(data.user)
    return data.user
  }, [])

  const logout = useCallback(async () => {
    await endSession()
    setAuthenticated(false)
    setUser(null)
    navigate('/login')
  }, [navigate])

  return (
    <AuthContext.Provider value={{ user, setUser, isAuthenticated, login, register, logout }}>
      {children}
    </AuthContext.Provider>
  )
}

// eslint-disable-next-line react-refresh/only-export-components
export function useAuth() {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth doit être utilisé dans AuthProvider')
  return ctx
}
