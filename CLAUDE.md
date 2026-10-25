# CLAUDE.md — Règles du projet boilerplate-react-django

## Stack technique

- **Backend** : Python 3.11, Django 5.2, DRF, Simple JWT, django-cors-headers
- **Frontend** : React 19, Vite 8, Tailwind CSS 4, React Router, Axios, Lucide React
- **Base de données** : SQLite (dev), PostgreSQL (prod)
- **Linter frontend** : oxlint

## Structure du projet

```
boilerplate-react-django/
├── .venv/              Environnement virtuel Python (ne pas versionner)
├── backend/            Application Django
│   ├── accounts/       Authentification et modèle User personnalisé
│   ├── core/           Endpoint de santé et utilitaires communs
│   ├── config/         Settings, URLs, WSGI/ASGI
│   ├── .env            Variables d'environnement (ne pas versionner)
│   ├── .env.example    Template des variables d'environnement
│   └── requirements.txt
└── frontend/           Application React + Vite
    ├── src/
    │   ├── api/        Clients Axios et appels API
    │   ├── components/ Composants réutilisables
    │   ├── features/   Fonctionnalités métier (auth, etc.)
    │   ├── hooks/      Hooks React personnalisés
    │   ├── layouts/    Layouts de page
    │   ├── pages/      Pages de l'application
    │   └── routes/     Configuration React Router
    └── .env.example

## Règles de développement

### Sécurité
- Ne jamais mettre de secrets dans le code source
- Ne jamais versionner .env, .venv/, node_modules/, db.sqlite3
- DEBUG=True uniquement en développement
- CORS_ALLOWED_ORIGINS doit être restrictif en production
- Valider toutes les entrées côté serveur

### Backend Django
- AUTH_USER_MODEL = "accounts.User" — ne jamais modifier après la première migration
- Toutes les nouvelles routes API sous /api/v1/
- /api/health/ conservé pour la compatibilité
- Permissions DRF explicites sur chaque vue
- Ne jamais retourner d'informations sensibles dans les erreurs

### Frontend React
- Tailwind CSS 4 uniquement — ne pas utiliser tailwind.config.js (CSS3)
- @import "tailwindcss" dans index.css suffit
- Axios configuré dans src/api/
- Routes protégées via React Router

### Base de données
- Ne jamais supprimer les migrations
- Ne jamais modifier AUTH_USER_MODEL après la première migration
- Ne jamais lancer de reset de migrations sans accord explicite

## Commandes de développement

### Backend
```bash
# Depuis la racine du projet
.venv\Scripts\activate
cd backend
python manage.py runserver        # Lancer le serveur (port 8000)
python manage.py migrate          # Appliquer les migrations
python manage.py makemigrations   # Créer de nouvelles migrations
python manage.py createsuperuser  # Créer un administrateur
python manage.py test             # Lancer les tests
python manage.py check            # Vérifier la configuration
```

### Frontend
```bash
# Depuis le dossier frontend/
npm run dev      # Serveur de développement (port 5173)
npm run build    # Build de production
npm run lint     # Vérification du code
npm run preview  # Prévisualiser le build
```

## Endpoints API

| Méthode | URL | Accès | Description |
|---------|-----|-------|-------------|
| GET | /api/health/ | Public | Santé de l'API (compatibilité) |
| GET | /api/v1/health/ | Public | Santé de l'API |
| POST | /api/v1/auth/register/ | Public | Inscription |
| POST | /api/v1/auth/login/ | Public | Connexion (retourne JWT) |
| POST | /api/v1/auth/token/refresh/ | Public | Rafraîchir le token |
| POST | /api/v1/auth/logout/ | Authentifié | Déconnexion |
| GET | /api/v1/auth/me/ | Authentifié | Profil utilisateur |
