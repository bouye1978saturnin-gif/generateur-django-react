# Générateur de projets React + Django

Générateur [Copier](https://copier.readthedocs.io/) qui crée un projet Django + React indépendant :
React 19 · Vite 8 · Tailwind CSS 4 · Django 5.2 · DRF · Simple JWT · SQLite ou PostgreSQL.

> **Versions.** Dernière version publiée (tag Git) : **`v0.6.0`** (mises à jour Copier sécurisées :
> diagnostic `scripts/check_update.py`, paramètres structurants protégés, `init_env.py --add-missing`,
> fins de ligne LF). Les commits ajoutés ensuite sur la branche principale sont des
> changements **non publiés** : ils ne sont disponibles pour les projets qu'à partir de la version taguée
> suivante.
> Voir [CHANGELOG.md](CHANGELOG.md).

## Paramètres

| Paramètre | Défaut | Règles |
|---|---|---|
| `project_name` | `mon-projet` | Minuscules, chiffres, tirets simples ; 2 à 50 caractères ; ni nom réservé npm/Windows |
| `app_display_name` | dérivé (`Mon Projet`) | 1 à 60 caractères, sans espace en bordure ni caractère de contrôle ; échappé en HTML/JS/Markdown |
| `package_name` | dérivé (`mon_projet`) | Identifiant Python en minuscules ; ni mot-clé, ni nom d'app/dépendance du projet, ni module standard courant |
| `django_port` | `8000` | 1024 à 65535 |
| `react_port` | `5173` | 1024 à 65535, différent de `django_port` |
| `database` | `sqlite` | `sqlite` ou `postgresql` uniquement |

`project_name`, `package_name` et `database` sont **structurants** : ils sont figés après la génération
(voir « Mettre à jour un projet généré »). Un changement de base ou de package ne passe jamais par une
mise à jour Copier.

## Choisir la base de données

| | `sqlite` (défaut) | `postgresql` |
|---|---|---|
| Serveur | Aucun : fichier `backend/db.sqlite3` | PostgreSQL 14+ ; PostgreSQL 17 fourni par `compose.yaml` (Docker) |
| Pilote Python | Aucun (ligne `psycopg[binary]` commentée pour un passage ultérieur) | `psycopg[binary]==3.3.9` (binaires inclus, rien à compiler) |
| `DATABASE_URL` | Facultative (production) | **Obligatoire** ; erreur explicite si absente, invalide ou non PostgreSQL, sans afficher l'URL |
| Fichiers en plus | — | `compose.yaml` (service `db`), `backend/core/tests_postgresql.py` |
| Docker | Non requis | Recommandé en développement (ou serveur PostgreSQL existant) |

Les identifiants de la base Docker sont définis une seule fois dans `backend/.env` (`POSTGRES_*`) et
repris par `DATABASE_URL` (interpolation `${...}`), ce qui évite toute incohérence entre Docker et Django.

---

## Organisation du dépôt

```
.
├── copier.yml              Configuration du générateur (questions, validateurs, exclusions)
├── requirements-dev.txt    Outillage du générateur (copier 9.19.1)
├── CHANGELOG.md            Historique des versions et changements non publiés
├── tests/                  Tests du générateur (génération dans des dossiers temporaires)
└── template/               Code du projet généré (voir template/README.md.jinja)
```

Seuls les fichiers suffixés `.jinja` dans `template/` sont rendus par Jinja ; tous les autres
(JSX, Python, JSON…) sont copiés à l'identique. Un nom de fichier vide après rendu
(`{% if database == 'postgresql' %}compose.yaml{% endif %}`) n'est pas généré.

---

## Prérequis

- Python 3.11+
- Git (obligatoire : Copier lit le modèle via Git, et `copier update` exige que le projet soit un dépôt Git)
- Copier **9.19.1** ou plus récent (version minimale imposée par `copier.yml`)
- Node.js et npm pour le projet généré
- Docker avec Compose v2 pour la base PostgreSQL locale des projets `postgresql` (facultatif)

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
copier --version
```

---

## Générer un projet

### Version taguée ou commit non tagué

Sans option `--vcs-ref`, Copier génère depuis la **dernière version taguée** du générateur (aujourd'hui
`v0.6.0`), et non depuis l'état courant du dépôt. C'est le comportement attendu pour un projet réel :

- un projet généré depuis un **tag** pourra être mis à jour vers une version plus récente ;
- un projet généré depuis un **commit non tagué** (`--vcs-ref HEAD`) ne peut pas être mis à jour vers
  le dernier tag : Copier refuse avec « You are downgrading… ». Réservé aux essais du mainteneur.

Les commandes se lancent **depuis le dossier du générateur**. Toujours désigner le générateur par un
**chemin absolu** (`"$PWD"` sous PowerShell) ou par une **URL Git**, jamais par `.` :

```powershell
# Interactif : Copier pose les questions (dont la base de données) ; dernière version taguée
copier copy "$PWD" ..\gestion-stock

# Version précise
copier copy --vcs-ref v0.6.0 "$PWD" ..\gestion-stock

# Non interactif, SQLite
copier copy --defaults -d project_name=gestion-stock -d "app_display_name=Gestion de stock" `
  -d package_name=gestion_stock -d django_port=8100 -d react_port=5180 -d database=sqlite "$PWD" ..\gestion-stock

# Non interactif, PostgreSQL
copier copy --defaults -d project_name=facturation-ia -d "app_display_name=Facturation IA" `
  -d package_name=facturation_ia -d django_port=8200 -d react_port=5190 -d database=postgresql "$PWD" ..\facturation-ia
```

Aucune option `--trust` n'est nécessaire : le modèle n'exécute aucune commande. Le chemin (ou l'URL Git)
du générateur est enregistré **tel quel** dans `.copier-answers.yml` du projet (`_src_path`) : il doit
rester accessible pour les mises à jour.

> **Projets générés avec `copier copy . …`** (méthode documentée jusqu'à `v0.5.0`) : `_src_path` vaut `.`.
> Copier interprète ce chemin depuis le dossier où `copier update` est lancé : depuis le projet, il échoue
> sans rien modifier (« Unknown revision » quand `_src_path` vaut `.`, ou « Local template must be a
> directory » pour un autre chemin relatif). **Contournement** (vérifié, sans modifier
> `.copier-answers.yml`) : lancer la mise à jour depuis le dossier du générateur, en donnant le chemin
> **absolu** du projet. Plus généralement, pour un `_src_path` relatif, la lancer depuis le dossier où
> `copier copy` avait été exécuté. Ce contournement est à répéter à chaque mise à jour : il ne corrige pas
> le comportement de Copier, il l'évite.

```powershell
# Depuis le dossier du générateur (projet ..\gestion-stock dont _src_path vaut « . »)
copier update --skip-answered --defaults (Resolve-Path ..\gestion-stock).Path
```

### Premières étapes dans le projet généré

Versionner le projet **immédiatement** (une mise à jour Copier exige un dépôt Git propre), puis créer
`backend/.env` avec `init_env.py` (secrets générés, jamais affichés) :

```powershell
cd ..\gestion-stock
git init
git add -A
git commit -m "chore: génération initiale"
python scripts/init_env.py
```

`backend/.env` est ignoré par Git : ne jamais le versionner ni le partager. La suite (environnement
virtuel, dépendances, base, frontend) est décrite dans le `README.md` du projet généré.

---

## Mettre à jour un projet généré

Résumé ; la procédure complète, les contrôles et la récupération sont dans le `README.md` du projet
généré (section « Mettre à jour un projet généré »). Les outils `scripts/check_update.py` et
`init_env.py --add-missing` sont présents dans les projets à partir de `v0.6.0` ; un projet `v0.4.0` ou
`v0.5.0` les reçoit lors de sa première mise à jour vers `v0.6.0`.

```powershell
git status
git switch -c mise-a-jour-modele
copier update --skip-answered --defaults
python scripts/check_update.py
python scripts/init_env.py --add-missing
```

- **`copier update` ne garantit pas une fusion sans conflit**, et son code de sortie 0 ne le prouve pas :
  examiner `git status` et `git diff`, puis le diagnostic `check_update.py`.
- Ne jamais utiliser `--conflict rej` (risque sur les migrations déjà appliquées), ni `-d` sur
  `project_name`, `package_name` ou `database` (refusé par le verrou structurel).
- Relire et appliquer les migrations à la main, après une sauvegarde de la base.
- Sous Windows, la **première** mise à jour d'un projet `v0.4.0` / `v0.5.0` (sans `.gitattributes`) peut
  faire apparaître dans `git status` des dizaines de fichiers « modifiés » par leurs seules fins de ligne :
  vérifier les vrais changements après `git add -A` avec `git diff --cached --name-status` (voir le
  README du projet généré).

---

## Tester le générateur

Les tests génèrent les projets dans des dossiers temporaires indépendants, hors du dépôt.

```powershell
# Tests rapides (~1 h) : génération (4 projets), mise à jour Copier (E2.2), migrations concurrentes
# (E2.3), diagnostic check_update (E2.4), verrou structurel (E2.4), variables d'environnement (E2.5),
# documentation (E2.6), mise à jour des vraies versions v0.4.0 / v0.5.0 (E2.7)
python -m unittest discover -s tests -v

# Tests complets : + npm ci, migrations, tests Django/React, lint, build, PostgreSQL réel (Docker),
# mises à jour depuis une copie de travail CRLF (core.autocrlf=true)
$env:GENERATOR_FULL = "1"; python -m unittest discover -s tests -v; Remove-Item Env:GENERATOR_FULL

# Un seul fichier de tests
python -m unittest discover -s tests -p "test_structure_lock.py" -v

# Version candidate préparée mais pas encore taguée (voir « Publier une version » dans CLAUDE.md)
$env:GENERATOR_RELEASE = "v0.6.0"; python -m unittest discover -s tests -p "test_documentation.py" -v; Remove-Item Env:GENERATOR_RELEASE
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

- Sans Docker, les tests sur une base PostgreSQL réelle sont **ignorés** (« Docker indisponible »). Avec
  Docker, ils s'exécutent dans un projet Compose temporaire (identifiants aléatoires, port libre)
  supprimé à la fin, volume compris.

---

## Limites connues

- `copier update` peut produire des conflits (marqueurs, migrations concurrentes) qui exigent une
  intervention manuelle ; Copier renvoie 0 malgré eux.
- La protection des paramètres structurants empêche les changements **accidentels** ; un contournement
  délibéré (modification de `.copier-answers.yml`, `-d structure_lock=…`) n'est détecté qu'après coup
  par `check_update.py`.
- `init_env.py` crée `backend/.env` en recopiant l'exemple : seuls `SECRET_KEY` et `POSTGRES_PASSWORD`
  sont générés à la création. `--add-missing` (mise à jour) applique une classification plus stricte,
  non exhaustive : certaines variables sensibles doivent être renseignées à la main.
- `frontend/.env` n'est pas géré par les scripts (signalement seulement).
- Projets générés avec `copier copy . …` : chaque mise à jour exige le contournement décrit plus haut
  (`_src_path` relatif). Le comportement de Copier n'est pas corrigé, seulement évité.
- Le générateur n'a pas encore de dépôt Git distant : les projets enregistrent son chemin **local absolu**.
  Déplacer ou renommer le dossier du générateur, ou mettre à jour depuis un autre poste, fait échouer
  `copier update` (sans modifier le projet).
- Première mise à jour des projets `v0.4.0` / `v0.5.0` sous Windows : modifications apparentes des fins de
  ligne dans `git status`, sans effet sur le contenu enregistré (testé : seuls les vrais changements sont
  commités). Les fichiers créés par l'utilisateur peuvent rester en CRLF dans la copie de travail.
