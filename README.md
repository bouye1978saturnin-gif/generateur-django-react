# Générateur de projets React + Django

Générateur [Copier](https://copier.readthedocs.io/) qui crée un projet Django + React indépendant :
React 19 · Vite 8 · Tailwind CSS 4 · Django 5.2 · DRF · Simple JWT · SQLite ou PostgreSQL.

> **État : lot D.** Noms, package Django, ports et base de données (SQLite par défaut, ou PostgreSQL
> avec Docker Compose pour le développement) personnalisables.

## Paramètres

| Paramètre | Défaut | Règles |
|---|---|---|
| `project_name` | `mon-projet` | Minuscules, chiffres, tirets simples ; 2 à 50 caractères ; ni nom réservé npm/Windows |
| `app_display_name` | dérivé (`Mon Projet`) | 1 à 60 caractères, sans espace en bordure ni caractère de contrôle ; échappé en HTML/JS/Markdown |
| `package_name` | dérivé (`mon_projet`) | Identifiant Python en minuscules ; ni mot-clé, ni nom d'app/dépendance du projet, ni module standard courant |
| `django_port` | `8000` | 1024 à 65535 |
| `react_port` | `5173` | 1024 à 65535, différent de `django_port` |
| `database` | `sqlite` | `sqlite` ou `postgresql` uniquement |

## Choisir la base de données

| | `sqlite` (défaut) | `postgresql` |
|---|---|---|
| Serveur | Aucun : fichier `backend/db.sqlite3` | PostgreSQL 14+ ; PostgreSQL 17 fourni par `compose.yaml` (Docker) |
| Pilote Python | Aucun (ligne `psycopg[binary]` commentée pour un passage ultérieur) | `psycopg[binary]==3.3.9` (binaires inclus, rien à compiler) |
| `DATABASE_URL` | Facultative (production) | **Obligatoire** ; erreur explicite si absente, invalide ou non PostgreSQL, sans afficher l'URL |
| Fichiers en plus | — | `compose.yaml`, `backend/core/tests_postgresql.py` |
| Docker | Non requis | Recommandé en développement (ou serveur PostgreSQL existant) |

Les identifiants de la base Docker sont définis une seule fois dans `backend/.env` (`POSTGRES_*`) et
repris par `DATABASE_URL` (interpolation `${...}`), ce qui évite toute incohérence entre Docker et Django.

---

## Organisation du dépôt

```
.
├── copier.yml              Configuration du générateur (questions, exclusions)
├── requirements-dev.txt    Outillage du générateur (copier)
├── tests/                  Tests du générateur (génération dans un dossier temporaire)
└── template/               Code du projet généré (voir template/README.md)
```

Seuls les fichiers suffixés `.jinja` dans `template/` sont rendus par Jinja ; tous les autres
(JSX, Python, JSON…) sont copiés à l'identique. Un nom de fichier vide après rendu
(`{% if database == 'postgresql' %}compose.yaml{% endif %}`) n'est pas généré.

---

## Prérequis

- Python 3.11+
- Git (Copier lit le modèle via Git : les fichiers ignorés, comme `.env` ou `db.sqlite3`, ne sont jamais copiés)
- Node.js et npm pour le projet généré
- Docker avec Compose v2 pour la base PostgreSQL locale des projets `postgresql` (facultatif)

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
copier --version    # copier 9.19.1
```

---

## Générer un projet

```powershell
# Interactif : Copier pose les questions (dont la base de données)
copier copy . ..\gestion-stock

# Non interactif, SQLite
copier copy --defaults -d project_name=gestion-stock -d "app_display_name=Gestion de stock" `
  -d package_name=gestion_stock -d django_port=8100 -d react_port=5180 -d database=sqlite . ..\gestion-stock

# Non interactif, PostgreSQL
copier copy --defaults -d project_name=facturation-ia -d "app_display_name=Facturation IA" `
  -d package_name=facturation_ia -d django_port=8200 -d react_port=5190 -d database=postgresql . ..\facturation-ia
```

Aucune option `--trust` n'est nécessaire : le modèle n'exécute aucune commande.

Puis suivre le `README.md` du projet généré. En résumé, pour un projet PostgreSQL :

```powershell
cd ..\facturation-ia
python -m venv .venv
.venv\Scripts\activate
pip install -r backend/requirements.txt
copy backend\.env.example backend\.env        # puis renseigner SECRET_KEY
docker compose --env-file backend/.env up -d --wait
cd backend
python manage.py migrate
cd ..\frontend
npm ci
cd ..
python scripts/dev.py                          # Django + Vite ; Ctrl+C pour arrêter
docker compose --env-file backend/.env stop    # arrêter PostgreSQL (données conservées)
```

---

## Tester le générateur

Les tests génèrent les projets dans des dossiers temporaires indépendants, hors du dépôt.

```powershell
# Tests rapides (~2 min) : projets C (défaut, SQLite), A (SQLite), B (PostgreSQL), caractères spéciaux ;
# validateurs, choix de base, compose.yaml, .env.example, imports Django, ports, rendu Jinja,
# absence de secrets et de chemins locaux
python -m unittest discover -s tests -v

# Tests complets (~8 min de plus) : npm ci, migrations, tests Django/React, lint, build
$env:GENERATOR_FULL = "1"; python -m unittest discover -s tests -v; Remove-Item Env:GENERATOR_FULL
```

Projets PostgreSQL :

- Les commandes Django utilisent `GENERATOR_BACKEND_PYTHON` (défaut : l'interpréteur des tests). Il doit
  contenir psycopg ; sinon les vérifications concernées sont **ignorées avec un message explicite**.
  Exemple avec un environnement dédié :

  ```powershell
  python -m venv ..\venv-backend-pg
  ..\venv-backend-pg\Scripts\python.exe -m pip install -r <projet-postgresql-généré>\backend\requirements.txt
  $env:GENERATOR_BACKEND_PYTHON = (Resolve-Path ..\venv-backend-pg\Scripts\python.exe).Path
  ```

- Sans Docker, les tests de réglages (sans base) s'exécutent ; la connexion réelle, les migrations et la
  suite Django sur PostgreSQL sont **ignorés** (« Docker indisponible »). Avec Docker, ils s'exécutent dans
  un projet Compose temporaire (identifiants aléatoires, port libre) supprimé à la fin, volume compris.
