# Générateur de projets React + Django

Générateur [Copier](https://copier.readthedocs.io/) qui crée un projet Django + React indépendant :
React 19 · Vite 8 · Tailwind CSS 4 · Django 5.2 · DRF · Simple JWT · SQLite ou PostgreSQL.

> **Versions.** Dernière version publiée (tag Git) : **`v0.6.2`** (version corrective de sécurité de `v0.6.1` :
> Django 5.2.19, React Router 7.18.5, déconnexion qui ne laisse aucun jeton dans le navigateur, session liée à
> chaque onglet, profil enregistré champ par champ, bouton désactivé pendant le chargement), publiée le
> 2026-12-10 avec ses [notes de version](https://github.com/bouye1978saturnin-gif/generateur-django-react/releases/tag/v0.6.2).
> Les commits ajoutés ensuite sur la branche principale sont des changements **non publiés** : ils ne sont
> disponibles pour les projets qu'à partir de la version taguée suivante.
> Une version n'est utilisable qu'une fois son tag publié sur le dépôt Git : `git ls-remote --tags` (voir
> ci-dessous) liste les versions publiées. Voir [CHANGELOG.md](CHANGELOG.md).

Distribué sous licence **MIT** (voir [LICENSE](LICENSE)). Les projets générés appartiennent à leurs
auteurs, qui choisissent librement leur propre licence.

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
├── LICENSE                 Licence MIT du générateur
├── tests/                  Tests du générateur (génération dans des dossiers temporaires)
└── template/               Code du projet généré (voir template/README.md.jinja)
```

Seuls les fichiers suffixés `.jinja` dans `template/` sont rendus par Jinja ; tous les autres
(JSX, Python, JSON…) sont copiés à l'identique. Un nom de fichier vide après rendu
(`{% if database == 'postgresql' %}compose.yaml{% endif %}`) n'est pas généré.

---

## Prérequis

- Python 3.11+ (Copier et le backend Django 5.2 du projet généré)
- Git (obligatoire : Copier lit le modèle via Git, et `copier update` exige que le projet soit un dépôt Git)
- Copier **9.19.1** ou plus récent (version minimale imposée par `copier.yml`)
- Node.js **20.19+** ou **22.12+** et npm 10+ pour le frontend du projet généré (exigence de Vite 8 ;
  Node.js 20.0 à 20.18 et 21.x ne conviennent pas)
- Docker avec Compose v2 pour la base PostgreSQL locale des projets `postgresql` (facultatif)
- Windows : des dossiers au chemin **court** (par exemple `C:\dev\…`) pour le générateur et les projets.
  Sans activation des chemins longs de Windows (réglage du poste), `pip install` échoue au-delà de
  260 caractères (`Could not install packages due to an OSError`, « Windows Long Path support ») ; le
  `README.md` du projet généré décrit la reprise (déplacer le projet, recréer `.venv`)

Installer Copier dans un environnement virtuel dédié (depuis le dossier du générateur, la version
utilisée par les tests est épinglée dans `requirements-dev.txt`) :

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
copier --version
```

L'activation est **facultative** : sous Windows PowerShell, `.venv\Scripts\activate` peut être refusé par la
politique d'exécution (« l'exécution de scripts est désactivée sur ce système »), à ne pas modifier pour ce
projet. Sans activation, appeler directement les programmes de l'environnement virtuel :

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\copier.exe --version
```

Les commandes `copier …` de ce README s'écrivent alors `.venv\Scripts\copier.exe …` (ou
`.venv-copier\Scripts\copier.exe …` pour l'environnement de la section suivante).

---

## Générer un projet

### Depuis le dépôt Git public (développeur externe)

Méthode recommandée pour utiliser le générateur sans le modifier : Copier télécharge lui-même le modèle
depuis son URL Git. Aucun clone manuel n'est nécessaire, et l'URL enregistrée dans le projet
(`_src_path`) reste valable sur n'importe quel poste, ce qui permet ensuite `copier update`.

Dépôt du générateur : <https://github.com/bouye1978saturnin-gif/generateur-django-react>
(URL Git : `https://github.com/bouye1978saturnin-gif/generateur-django-react.git`). Les commandes se
lancent depuis le dossier qui contiendra le projet.

```powershell
python -m venv .venv-copier
.venv-copier\Scripts\activate
python -m pip install copier==9.19.1
git ls-remote --tags https://github.com/bouye1978saturnin-gif/generateur-django-react.git
copier copy --vcs-ref v0.6.2 https://github.com/bouye1978saturnin-gif/generateur-django-react.git gestion-stock
```

- `git ls-remote --tags` liste les versions publiées ; `--vcs-ref` choisit la version (sans cette option :
  dernière version taguée). Le tag passé à `--vcs-ref` doit figurer dans cette liste (`v0.6.2` : dernière
  version publiée). Copier accepte aussi la forme courte
  `gh:bouye1978saturnin-gif/generateur-django-react`.
- Mise à jour ultérieure, **depuis le projet** : `copier update --skip-answered --defaults` (dernière version
  taguée), ou `copier update --skip-answered --defaults --vcs-ref v0.6.2` pour cibler explicitement `v0.6.2`
  (procédure complète dans le `README.md` du projet généré, section « Mettre à jour un projet généré »).
- Ne jamais générer depuis une **archive ZIP** du dépôt ou une copie de dossier : sans dépôt Git, Copier
  ne connaît pas les versions taguées et le projet ne pourra pas être mis à jour ; une copie de dossier
  local peut en outre contenir des fichiers ignorés par Git (`.env`, base locale, dépendances) qui
  n'appartiennent pas au modèle.

Les sections suivantes concernent le **dossier local** du générateur (mainteneur, ou clone Git complet).

### Version taguée ou commit non tagué

Sans option `--vcs-ref`, Copier génère depuis la **dernière version taguée** du générateur (actuellement
`v0.6.2` ; `git tag -l` liste les tags du dossier local), et non depuis l'état
courant du dépôt. C'est le comportement attendu pour un projet réel :

- un projet généré depuis un **tag** pourra être mis à jour vers une version plus récente ;
- un projet généré depuis un **commit non tagué** (`--vcs-ref HEAD`) ne peut pas être mis à jour vers
  le dernier tag : Copier refuse avec « You are downgrading… ». Réservé aux essais du mainteneur.

Les commandes se lancent **depuis le dossier du générateur**. Toujours désigner le générateur par un
**chemin absolu** (`"$PWD"` sous PowerShell) ou par une **URL Git**, jamais par `.` :

```powershell
# Interactif : Copier pose les questions (dont la base de données) ; dernière version taguée
copier copy "$PWD" ..\gestion-stock

# Version précise : un tag existant (git tag -l)
copier copy --vcs-ref v0.6.2 "$PWD" ..\gestion-stock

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

Avant toute mise à jour, sauvegarder la base de données (SQLite : copie de `backend/db.sqlite3`, serveur
arrêté ; PostgreSQL : section « Sauvegarder et restaurer la base » du `README.md` du projet), `backend/.env`
(contient des secrets : copie hors du dépôt Git) et commiter les personnalisations (`git status` vide).

```powershell
git status
git switch -c mise-a-jour-modele
copier update --skip-answered --defaults
python scripts/check_update.py
python scripts/init_env.py --add-missing
```

`copier update` sans `--vcs-ref` met à jour vers la **dernière version taguée**. Pour cibler une version
précise, par exemple `v0.6.2`, utiliser `copier update --skip-answered --defaults --vcs-ref v0.6.2` (Copier
9.19.1 ; le tag doit figurer dans `git ls-remote --tags`).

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
# documentation (E2.6), mise à jour des vraies versions publiées depuis v0.4.0 (E2.7), fusion de code
# personnalisé et résolution de conflit, SQLite et PostgreSQL (E3.5)
python -m unittest discover -s tests -v

# Tests complets : + npm ci, migrations, tests Django/React, lint, build, PostgreSQL réel (Docker),
# mises à jour depuis un clone sous core.autocrlf=true : copie de travail CRLF jusqu'à v0.5.0 (sans
# .gitattributes), LF depuis v0.6.0 (.gitattributes du modèle) ; personnalisations préservées, seuls les
# vrais changements commités, index (et copie de travail depuis v0.6.0) finalement en LF
$env:GENERATOR_FULL = "1"; python -m unittest discover -s tests -v; Remove-Item Env:GENERATOR_FULL

# Un seul fichier de tests
python -m unittest discover -s tests -p "test_structure_lock.py" -v

# Version candidate préparée mais pas encore taguée (voir « Publier une version » dans CLAUDE.md)
$env:GENERATOR_RELEASE = "v0.6.2"; python -m unittest discover -s tests -p "test_documentation.py" -v; Remove-Item Env:GENERATOR_RELEASE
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

- **Sécurité des projets générés** (détail : README du projet, « Protections de sécurité incluses ») : tokens
  JWT stockés dans `localStorage` (exposés en cas de faille XSS) ; access token valide jusqu'à 15 min après
  la déconnexion (seuls les refresh tokens sont révoqués) ; un refresh token dont la révocation échoue (serveur
  injoignable) ou celui d'une session remplacée par une nouvelle connexion sans déconnexion reste valide côté
  serveur jusqu'à son expiration (7 jours), sans être conservé par le navigateur ; plusieurs onglets : une
  connexion ou une déconnexion dans un onglet annule les requêtes des autres onglets et les recharge (saisies
  non enregistrées perdues), un onglet qui n'a pas encore reçu ce changement (retard de propagation non garanti
  par les navigateurs) agit encore sous le compte qu'il affiche, et une connexion, une déconnexion ou un
  renouvellement simultanés dans deux onglets peuvent, rarement, faire perdre une session (reconnexion
  nécessaire) sans qu'aucune requête soit envoyée sous un autre compte que celui affiché ; changement de mot de passe dans l'admin Django par enregistrement complet de
  l'utilisateur (comportement standard).
- `copier update` peut produire des conflits (marqueurs, migrations concurrentes) qui exigent une
  intervention manuelle ; Copier renvoie 0 malgré eux.
- Copier 9.19.1 affiche `Make sure Git >= 2.24 is installed to improve updates.` avec un Git récent
  (vérifié avec Git 2.56.1) : il passe `--inter-hunk-context=-1` à `git diff-tree`, que ces versions refusent,
  puis recommence automatiquement avec `0`. Ce message précis n'empêche pas la mise à jour si
  `git --version` indique 2.24 ou plus ; le résultat se vérifie toujours (`git status`, `check_update.py`).
- Sous **Git Bash**, les arguments commençant par `/` (`/tmp/…`) sont convertis en chemins Windows avant
  d'atteindre Docker : les commandes `docker compose … exec` documentées sont écrites pour PowerShell. Sous
  Git Bash, préfixer la commande concernée par `MSYS_NO_PATHCONV=1`.
- La protection des paramètres structurants empêche les changements **accidentels** ; un contournement
  délibéré (modification de `.copier-answers.yml`, `-d structure_lock=…`) n'est détecté qu'après coup
  par `check_update.py`.
- `init_env.py` crée `backend/.env` en recopiant l'exemple : seuls `SECRET_KEY` et `POSTGRES_PASSWORD`
  sont générés à la création. `--add-missing` (mise à jour) applique une classification plus stricte,
  non exhaustive : certaines variables sensibles doivent être renseignées à la main.
- `frontend/.env` n'est pas géré par les scripts (signalement seulement).
- Projets générés avec `copier copy . …` : chaque mise à jour exige le contournement décrit plus haut
  (`_src_path` relatif). Le comportement de Copier n'est pas corrigé, seulement évité.
- Un projet généré depuis un **dossier local** du générateur enregistre son chemin absolu : déplacer ou
  renommer ce dossier, ou mettre à jour depuis un autre poste, fait échouer `copier update` (sans modifier
  le projet). Générer depuis l'**URL Git** du dépôt publié évite cette limite ; les mises à jour exigent
  alors un accès réseau au dépôt.
- Le parcours depuis l'URL Git publique n'est vérifiable qu'une fois le dépôt publié : les tests du
  générateur utilisent des dépôts Git locaux.
- Première mise à jour des projets `v0.4.0` / `v0.5.0` sous Windows : modifications apparentes des fins de
  ligne dans `git status`, sans effet sur le contenu enregistré (testé : seuls les vrais changements sont
  commités). Les fichiers créés par l'utilisateur peuvent rester en CRLF dans la copie de travail.
