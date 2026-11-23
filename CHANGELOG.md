# Changelog

Historique du générateur, fondé uniquement sur les tags et commits présents dans le dépôt Git.
Une version n'est **publiée** que lorsqu'un tag Git annoté la désigne : `copier copy` et
`copier update` utilisent le dernier tag. Tout le reste figure sous « Non publié ».

Format : versions publiées (tags), puis changements non publiés ; pour chacune, améliorations,
corrections, changements nécessitant une intervention manuelle et limitations connues.

---

## Non publié

Changements présents sur la branche principale après le dernier tag, **disponibles pour les projets
seulement à partir de la prochaine version taguée**.

Aucun changement non publié pour l'instant.

---

## [0.6.0] — 2026-11-23

Tag `v0.6.0` (commit de publication) : « Version 0.6.0 : mises à jour Copier sécurisées ». Le tag annoté
désigne le commit validé qui contient cette section ; son empreinte ne peut pas figurer dans ce commit.

### Notes de version

- **Mises à jour Copier encadrées** : diagnostic en lecture seule après `copier update`
  (`scripts/check_update.py`), paramètres structurants (`project_name`, `package_name`, `database`)
  protégés, nouvelles variables d'environnement ajoutées par `init_env.py --add-missing`, fins de ligne LF
  imposées. Copier **9.19.1** minimum.
- **Projets `v0.4.0` / `v0.5.0`** : première mise à jour vérifiée (SQLite et PostgreSQL, projets
  personnalisés, données conservées). Suivre la procédure du `README.md` du projet généré, sur une branche
  dédiée, après une sauvegarde de la base ; voir les interventions manuelles ci-dessous.
- Aucun changement du code Django ou React, des migrations ni des dépendances du projet généré.

### Améliorations

- `55c1a7d` — Fins de ligne LF imposées dans les projets générés (`.gitattributes`), y compris avec
  `core.autocrlf=true` sous Windows : plus de modifications artificielles lors de `copier update`.
- `de3abe4` — Tests de `copier update` entre deux versions : personnalisations React, Django et
  configuration conservées, fichiers ignorés (`.env`, base, dépendances) intacts, refus d'un dépôt
  non propre, `--pretend` sans écriture.
- `2ba9bd1` — Tests des migrations Django concurrentes : détection par `makemigrations --check` et
  `migrate --plan`, aucune fusion automatique ; mise en évidence du danger de `--conflict rej`.
- `73c6dc6` — `scripts/check_update.py` : diagnostic **en lecture seule** après une mise à jour
  (conflits, marqueurs, `.rej`, migrations existantes modifiées, paramètres structurants, conflits de
  migrations Django sans connexion à la base). Codes de sortie : 0 aucun problème, 1 avertissements,
  2 erreurs, 3 diagnostic impossible ; `DIAGNOSTIC INCOMPLET` si Django n'a pas pu être interrogé.
- `ff6ebd9` — Protection des paramètres structurants (`project_name`, `package_name`, `database`) :
  tout changement pendant `copier update` ou `copier recopy` est refusé **avant écriture** (verrou
  `structure_lock` ; anciennes réponses pour les projets générés sans verrou). Version minimale de
  Copier relevée à 9.19.1.
- `2fb6cb2` — `scripts/init_env.py` signale les variables d'environnement ajoutées par le modèle et
  `init_env.py --add-missing` les ajoute à `backend/.env` sans modifier les valeurs existantes ;
  `check_update.py` signale les variables manquantes.
- `107da46` — Documentation (lot E2.6) : génération depuis un tag, procédure de mise à jour, récupération
  après incident, sauvegarde SQLite et PostgreSQL ; tests documentaires (`tests/test_documentation.py`).
- `09771a9` — Tests de mise à jour des **vraies** versions `v0.4.0` et `v0.5.0` vers la version courante
  (`tests/test_version_upgrade.py` : SQLite et PostgreSQL, projet non personnalisé, personnalisé, avec
  application métier ; copie de travail CRLF et PostgreSQL réel dans la suite complète) ; documentation de
  la génération par chemin absolu et des effets des fins de ligne sous Windows.

### Corrections

- `73c6dc6` — Le diagnostic n'utilise plus `git diff`, qui pouvait réécrire `.git/index` juste après
  une mise à jour : commandes Git de plomberie en lecture seule.
- `09771a9` — Documentation : la génération utilisait `copier copy . …` ; Copier enregistre alors
  `_src_path: .`, et `copier update` lancé depuis le projet échoue. Génération documentée avec un chemin
  absolu (`copier copy "$PWD" …`).

### Changements nécessitant une intervention manuelle

À la première mise à jour d'un projet `v0.4.0` ou `v0.5.0` vers `v0.6.0` :

- Le projet doit être un dépôt Git **propre** ; travailler sur une branche dédiée.
- Après `copier update --skip-answered --defaults` : lancer `python scripts/check_update.py`, résoudre
  les conflits signalés, puis `python scripts/init_env.py --add-missing`.
- Renseigner **à la main** les variables signalées « à configurer manuellement » (jamais de valeur
  d'exemple recopiée pour elles).
- Relire et appliquer les migrations après une sauvegarde de la base.
- Projet généré avec `copier copy . …` (`_src_path: .`) : lancer `copier update` depuis le dossier du
  générateur avec le chemin absolu du projet (`(Resolve-Path ..\projet).Path`), à chaque mise à jour, sans
  modifier `.copier-answers.yml`.
- Windows (`core.autocrlf=true`), copie de travail en CRLF : `git status` peut afficher des dizaines de
  fichiers modifiés par leurs seules fins de ligne ; vérifier avec `git diff --cached --name-status` après
  `git add -A` (seuls les vrais changements sont enregistrés). Les fichiers de l'utilisateur peuvent rester
  en CRLF dans la copie de travail, sans effet sur le dépôt.

### Limitations connues

- `copier update` peut produire des conflits et renvoie 0 malgré eux : seul le diagnostic et la revue
  de `git status` / `git diff` font foi. `--conflict rej` peut remplacer une migration déjà appliquée.
- Le verrou structurel protège contre les changements accidentels ; un contournement délibéré n'est
  détecté qu'après coup par `check_update.py`.
- `--add-missing` : classification des secrets par règles déterministes **non exhaustive** (une valeur
  sensible sous un nom anodin, sans motif reconnaissable, serait recopiée).
- **Création initiale** de `backend/.env` (comportement de `v0.5.0`, inchangé) : seules `SECRET_KEY` et
  `POSTGRES_PASSWORD` sont générées ; les autres valeurs d'exemple sont recopiées, y compris pour une
  variable sensible au nom atypique. `--add-missing` (mise à jour) est plus strict.
- Une variable renommée par le modèle, ou dont la valeur d'exemple change, n'est jamais propagée aux
  `.env` existants. `frontend/.env` n'est pas géré (signalement seulement).
- `_src_path` relatif : le contournement évite le comportement de Copier sans le corriger ; il est à
  répéter à chaque mise à jour des projets concernés.
- PostgreSQL : la conservation des données lors de la mise à jour depuis `v0.4.0` / `v0.5.0` n'est vérifiée
  sur une base réelle que dans la suite complète, avec Docker.
- Distribution : le générateur n'a pas de dépôt Git distant. Les projets enregistrent le chemin **local
  absolu** du générateur (`_src_path`) : déplacer ou renommer son dossier, ou mettre à jour depuis un
  autre poste, fait échouer `copier update`.

---

## [0.5.0] — 2026-11-21

Tag `v0.5.0` (commit `66d1f32`) : « Lot E1 valide : initialisation securisee des environnements ».

### Améliorations

- `66d1f32` — `scripts/init_env.py` : crée `backend/.env` à partir de `backend/.env.example` avec une
  `SECRET_KEY` (et, pour PostgreSQL, un `POSTGRES_PASSWORD`) générée, jamais affichée ; n'écrase jamais
  un `.env` existant ; écriture atomique ; droits `0600` sous Linux et macOS.

### Changements nécessitant une intervention manuelle

- Projets existants : `backend/.env` n'est pas modifié ; lancer `python scripts/init_env.py` pour
  vérifier les secrets restés à leur valeur d'exemple.

### Limitations connues

- Seules `SECRET_KEY` et `POSTGRES_PASSWORD` sont générées ; les autres valeurs d'exemple sont recopiées.

---

## [0.4.0] — 2026-11-21

Tag `v0.4.0` (commit `ab31aa9`) : « Lot D validé : SQLite et PostgreSQL ». Première version publiée du
générateur Copier (lots A à D).

### Améliorations

- `592f07e`, `1503d3b` — Préparation du boilerplate et générateur Copier minimal.
- `c1971c7` — Génération configurable : nom technique, nom affiché, package Django, ports.
- `ab31aa9` — Choix de la base : SQLite (défaut) ou PostgreSQL (`compose.yaml`, `DATABASE_URL`
  obligatoire et validée, psycopg 3).

### Limitations connues

- Mise à jour par `copier update` non outillée (ni diagnostic, ni protection des paramètres
  structurants, ni fins de ligne imposées).

Historique antérieur au générateur (boilerplate) : `15c8294`, `3622128`, `703cf68`, `fcac3b7`,
`cca3e36`, `7e13b66`.
