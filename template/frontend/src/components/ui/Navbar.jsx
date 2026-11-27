import { useEffect, useReducer, useRef } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { LogOut, LayoutDashboard, Menu, X } from 'lucide-react'
import { useAuth } from '../../features/auth/AuthContext'
import { APP_NAME } from '../../config/app'
import { MENU_ID, menuButtonProps, menuReducer, navigationLinks } from './navigation'

const LINK = 'text-sm text-gray-600 hover:text-gray-900'
const PRIMARY = 'rounded-md bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-700'
const MOBILE_LINK = 'block rounded-md px-3 py-2 text-sm text-gray-700 hover:bg-gray-100 hover:text-gray-900'
const MOBILE_PRIMARY = 'block rounded-md bg-indigo-600 px-3 py-2 text-sm font-medium text-white hover:bg-indigo-700'

export default function Navbar() {
  const { isAuthenticated, logout } = useAuth()
  const [open, dispatch] = useReducer(menuReducer, false)
  const { pathname } = useLocation()
  const toggleRef = useRef(null)
  const links = navigationLinks(isAuthenticated)

  // Menu mobile fermé après chaque navigation (lien, retour arrière, redirection après déconnexion)
  useEffect(() => {
    dispatch('navigate')
  }, [pathname])

  // Touche Échap : ferme le menu et rend le focus au bouton
  useEffect(() => {
    if (!open) return undefined
    const onKeyDown = (event) => {
      if (event.key === 'Escape') {
        dispatch('escape')
        toggleRef.current?.focus()
      }
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [open])

  const handleLogout = () => {
    dispatch('logout')
    logout()
  }

  return (
    <header className="border-b border-gray-200 bg-white">
      <div className="mx-auto flex max-w-7xl items-center justify-between gap-4 px-4 py-3 sm:px-6 lg:px-8">
        <Link to="/" className="flex min-w-0 items-center gap-2 font-semibold text-gray-900">
          <LayoutDashboard size={20} className="shrink-0" aria-hidden="true" />
          <span className="truncate">{APP_NAME}</span>
        </Link>

        {/* Écrans moyens et larges (640 px et plus) : navigation horizontale */}
        <nav aria-label="Navigation principale" className="hidden items-center gap-4 sm:flex">
          {links.map((link) => (
            <Link key={link.to} to={link.to} className={link.primary ? PRIMARY : LINK}>
              {link.label}
            </Link>
          ))}
          {isAuthenticated && (
            <button
              type="button"
              onClick={handleLogout}
              className="flex items-center gap-1.5 text-sm text-gray-600 hover:text-gray-900"
            >
              <LogOut size={16} aria-hidden="true" />
              Déconnexion
            </button>
          )}
        </nav>

        {/* Petits écrans : bouton du menu repliable */}
        <button
          ref={toggleRef}
          type="button"
          onClick={() => dispatch('toggle')}
          className="shrink-0 rounded-md p-2 text-gray-600 hover:bg-gray-100 hover:text-gray-900 focus-visible:outline-2 focus-visible:outline-indigo-600 sm:hidden"
          {...menuButtonProps(open)}
        >
          {open ? <X size={20} aria-hidden="true" /> : <Menu size={20} aria-hidden="true" />}
        </button>
      </div>

      {open && (
        <nav id={MENU_ID} aria-label="Navigation principale" className="border-t border-gray-200 px-4 py-3 sm:hidden">
          <ul className="flex flex-col gap-1">
            {links.map((link) => (
              <li key={link.to}>
                <Link to={link.to} className={link.primary ? MOBILE_PRIMARY : MOBILE_LINK}>
                  {link.label}
                </Link>
              </li>
            ))}
            {isAuthenticated && (
              <li>
                <button
                  type="button"
                  onClick={handleLogout}
                  className="flex w-full items-center gap-1.5 rounded-md px-3 py-2 text-left text-sm text-gray-700 hover:bg-gray-100 hover:text-gray-900"
                >
                  <LogOut size={16} aria-hidden="true" />
                  Déconnexion
                </button>
              </li>
            )}
          </ul>
        </nav>
      )}
    </header>
  )
}
