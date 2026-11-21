# Générateur de projets React + Django

Générateur [Copier](https://copier.readthedocs.io/) qui crée un projet Django + React indépendant :
React 19 · Vite 8 · Tailwind CSS 4 · Django 5.2 · DRF · Simple JWT.

> **État : lot C.** Noms, package Django et ports personnalisables. Base de données : SQLite
> (PostgreSQL au lot D).

## Paramètres

| Paramètre | Défaut | Règles |
|---|---|---|
| `project_name` | `mon-projet` | Minuscules, chiffres, tirets simples ; 2 à 50 caractères ; ni nom réservé npm/Windows |
| `app_display_name` | dérivé (`Mon Projet`) | 1 à 60 caractères, sans espace en bordure ni caractère de contrôle ; échappé en HTML/JS/Markdown |
| `package_name` | dérivé (`mon_projet`) | Identifiant Python en minuscules ; ni mot-clé, ni nom d'app/dépendance du projet, ni module standard courant |
| `django_port` | `8000` | 1024 à 65535 |
| `react_port` | `5173` | 1024 à 65535, différent de `django_port` |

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
(JSX, Python, JSON…) sont copiés à l'identique.

---

## Prérequis

- Python 3.11+
- Git (Copier lit le modèle via Git : les fichiers ignorés, comme `.env` ou `db.sqlite3`, ne sont jamais copiés)
- Node.js et npm pour le projet généré

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
copier --version    # copier 9.19.1
```

---

## Générer un projet

```powershell
# Interactif : Copier pose les questions
copier copy . ..\gestion-stock

# Non interactif
copier copy --defaults -d project_name=gestion-stock -d "app_display_name=Gestion de stock" `
  -d package_name=gestion_stock -d django_port=8100 -d react_port=5180 . ..\gestion-stock
```

Aucune option `--trust` n'est nécessaire : le modèle n'exécute aucune commande.

Puis suivre `..\gestion-stock\README.md` (environnement virtuel, `.env`, migrations, `npm ci`,
puis `python scripts/dev.py`).

---

## Tester le générateur

Les tests génèrent un projet dans un dossier temporaire indépendant, hors du dépôt.

```powershell
# Tests rapides (~1 min 30) : 4 projets (défaut, A, B, caractères spéciaux), validateurs,
# indépendance des projets, imports Django, ports, rendu Jinja, absence de secrets et de chemins locaux
python -m unittest discover -s tests -v

# Tests complets (~8 min de plus) : npm ci, migrations, tests Django/React, lint, build (défaut, A, B)
$env:GENERATOR_FULL = "1"; python -m unittest discover -s tests -v; Remove-Item Env:GENERATOR_FULL
```
