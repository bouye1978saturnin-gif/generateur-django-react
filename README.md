# Générateur de projets React + Django

Générateur [Copier](https://copier.readthedocs.io/) qui crée un projet Django + React indépendant :
React 19 · Vite 8 · Tailwind CSS 4 · Django 5.2 · DRF · Simple JWT.

> **État : lot B.** Le modèle ne pose encore aucune question : le projet généré reproduit le
> boilerplate d'origine (package Django `config`, ports 8000/5173, SQLite).
> La personnalisation (noms, ports, PostgreSQL) arrive dans les lots suivants.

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
copier copy . ..\mon-projet
```

Aucune option `--trust` n'est nécessaire : le modèle n'exécute aucune commande.

Puis suivre `..\mon-projet\README.md` (environnement virtuel, `.env`, migrations, `npm install`).

---

## Tester le générateur

Les tests génèrent un projet dans un dossier temporaire indépendant, hors du dépôt.

```powershell
# Tests rapides : structure, exclusions, fichiers copiés à l'identique, Python/JSON valides
python -m unittest discover -s tests -v

# Tests complets : en plus, check/migrations/tests Django et npm ci/test/lint/build du projet généré
$env:GENERATOR_FULL = "1"; python -m unittest discover -s tests -v; Remove-Item Env:GENERATOR_FULL
```
