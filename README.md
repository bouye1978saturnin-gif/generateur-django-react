# Boilerplate React + Django

Base de départ pour applications SaaS et projets métier.

**Stack :** React 19 · Vite 8 · Tailwind CSS 4 · Django 5.2 · DRF · Simple JWT

---

## Prérequis

- Python 3.11+
- Node.js 20+
- npm 10+

---

## Installation (développement)

### 1. Cloner le projet

```bash
git clone <url-du-repo>
cd boilerplate-react-django
```

### 2. Backend Django

```powershell
# Créer et activer l'environnement virtuel
python -m venv .venv
.venv\Scripts\activate

# Installer les dépendances
pip install -r backend/requirements.txt

# Configurer les variables d'environnement
copy backend\.env.example backend\.env
# Éditer backend\.env et remplacer SECRET_KEY

# Appliquer les migrations
cd backend
python manage.py migrate

# (Optionnel) Créer un superutilisateur admin
python manage.py createsuperuser
```

### 3. Frontend React

```powershell
cd frontend
npm install
```

---

## Lancement en développement

```powershell
# Terminal 1 — Backend (port 8000)
.venv\Scripts\activate
cd backend
python manage.py runserver

# Terminal 2 — Frontend (port 5173)
cd frontend
npm run dev
```

---

## Tests

```powershell
# Backend — 23 tests
.venv\Scripts\activate
cd backend
python manage.py test

# Frontend — linter
cd frontend
npm run lint

# Frontend — build de production
cd frontend
npm run build
```

---

## Endpoints API

| Méthode | URL | Accès | Description |
|---------|-----|-------|-------------|
| GET | `/api/v1/health/` | Public | Santé de l'API |
| POST | `/api/v1/auth/register/` | Public | Inscription |
| POST | `/api/v1/auth/login/` | Public | Connexion (retourne JWT) |
| POST | `/api/v1/auth/token/refresh/` | Public | Rafraîchir le token |
| POST | `/api/v1/auth/logout/` | Authentifié | Déconnexion + blacklist |
| GET/PATCH | `/api/v1/auth/me/` | Authentifié | Profil utilisateur |

---

## Déploiement en production

### Variables d'environnement (backend/.env)

```env
SECRET_KEY=<générer avec la commande ci-dessous>
DEBUG=False
ALLOWED_HOSTS=mondomaine.com,www.mondomaine.com
CORS_ALLOWED_ORIGINS=https://mondomaine.com
DATABASE_URL=postgresql://user:password@host:5432/dbname
```

Générer une SECRET_KEY :
```bash
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

### Préparer le backend

```bash
pip install -r backend/requirements.txt
# Décommenter psycopg2 dans requirements.txt si PostgreSQL
pip install psycopg2==2.9.10

cd backend
python manage.py migrate
python manage.py collectstatic --noinput
```

### Lancer avec Gunicorn

```bash
cd backend
gunicorn config.wsgi --workers 2 --bind 0.0.0.0:8000
```

### Builder le frontend

```bash
cd frontend
npm install
npm run build
# Les fichiers sont dans frontend/dist/
```

### Architecture recommandée

```
Internet → Nginx
              ├── / → frontend/dist/ (fichiers statiques React)
              └── /api/ → Gunicorn:8000 (Django)
```

**Exemple de configuration Nginx minimale :**

```nginx
server {
    listen 80;
    server_name mondomaine.com;

    # Frontend React
    location / {
        root /chemin/vers/frontend/dist;
        try_files $uri $uri/ /index.html;
    }

    # Backend Django
    location /api/ {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
```

### Plateformes cloud (Railway, Render, Heroku)

Le fichier `backend/Procfile` est préconfiguré :
```
web: gunicorn config.wsgi --workers 2 --bind 0.0.0.0:$PORT
```

---

## Design system — composants disponibles

```jsx
import Button from './components/ui/Button'
import Input from './components/ui/Input'
import Alert from './components/ui/Alert'
import Badge from './components/ui/Badge'
import { Card, CardHeader, CardBody, CardFooter } from './components/ui/Card'
import Spinner from './components/ui/Spinner'

// Exemples
<Button variant="primary" loading={true}>Envoyer</Button>
<Button variant="secondary">Annuler</Button>
<Button variant="destructive">Supprimer</Button>

<Input label="Email" error="Email invalide" />

<Alert variant="success" dismissible>Opération réussie.</Alert>
<Alert variant="error">Une erreur est survenue.</Alert>

<Badge variant="success">Actif</Badge>
<Badge variant="warning">En attente</Badge>
```

---

## Structure du projet

```
boilerplate-react-django/
├── .venv/                  Environnement virtuel Python
├── backend/
│   ├── accounts/           Auth : User, serializers, vues, tests
│   ├── core/               Health check, utilitaires
│   ├── config/             Settings, URLs, WSGI
│   ├── .env                Variables d'environnement (non versionné)
│   ├── .env.example        Template
│   ├── Procfile            Déploiement Gunicorn
│   └── requirements.txt
└── frontend/
    ├── src/
    │   ├── api/            Client Axios + fonctions auth
    │   ├── components/ui/  Design system (Button, Input, Alert…)
    │   ├── features/auth/  AuthContext
    │   ├── hooks/          useAuth
    │   ├── layouts/        MainLayout
    │   ├── pages/          Home, Login, Register, Dashboard, 404
    │   └── routes/         AppRouter, ProtectedRoute
    ├── .env.example
    └── package.json
```
