# CLAUDE.md — Générateur Copier React + Django

Ce dépôt est un **générateur** : le code du projet généré vit dans `template/`.
Les règles du projet généré (stack, sécurité, fichiers sensibles, commandes) sont dans
`template/CLAUDE.md` et s'appliquent à tout ce qui se trouve sous `template/`.

## Organisation

| Chemin | Rôle |
|---|---|
| `copier.yml` | Questions, `_subdirectory: template`, `_templates_suffix: .jinja`, exclusions |
| `template/` | Code du projet généré |
| `tests/test_generation.py` | Génération : fichiers, rendu Jinja, ports, sécurité, `init_env.py` (E1), fins de ligne (E2.1) |
| `tests/test_update.py`, `tests/test_update_migrations.py` | `copier update` : personnalisations (E2.2), migrations concurrentes (E2.3) |
| `tests/test_update_code_merge.py` | Fusion de code personnalisé (`settings.py`, `urls.py`, `Navbar.jsx`), conflit résolu à la main, idempotence, SQLite et PostgreSQL (E3.5) |
| `tests/test_check_update.py`, `tests/test_structure_lock.py` | Diagnostic (E2.4-A), verrou structurel (E2.4-B) |
| `tests/test_env_sync.py`, `tests/test_documentation.py` | Variables d'environnement (E2.5), documentation (E2.6), politique de validation : niveaux D/F et exception de date (chantier 2.3) |
| `tests/test_version_upgrade.py` | Mise à jour des vraies versions publiées (`RELEASES` : empreintes des tags) vers la version courante (E2.7, E3.5 ter) |
| `requirements-dev.txt` | Outillage du générateur (copier) — ne pas mélanger avec `template/backend/requirements.txt` |
| `CHANGELOG.md` | Versions publiées (tags) et changements non publiés ; notes d'intervention manuelle |
| `LICENSE` | Licence MIT du générateur (pas des projets générés) |

## Règles du générateur

- Ne rendre par Jinja **que** les fichiers qui en ont besoin (suffixe `.jinja`) : les fichiers JSX,
  Python et JSON sans variable restent copiés à l'identique.
- Dans un fichier `.jinja`, protéger toute syntaxe `{{ }}`, `{% %}` ou `{# #}` légitime (JSX,
  gabarits Django) par `{% raw %}…{% endraw %}`.
- Ne jamais poser de question sur un secret ; la `SECRET_KEY` est créée après la génération.
- `_exclude` remplace la liste par défaut de Copier : en conserver les entrées.
- Toute modification de `template/` doit garder `package.json` et `package-lock.json` cohérents.
- Tester dans un dossier temporaire, jamais dans le dépôt.
- Un nouveau fichier de modèle doit être visible par Git (`git check-ignore --no-index -v <fichier>`
  ne doit rien afficher) : Copier ignore silencieusement les fichiers ignorés. Les `.env.example.jinja`
  bénéficient d'une exception dans les trois `.gitignore`.
- Ports : toute valeur liée à `django_port` / `react_port` doit rester cohérente entre `vite.config.js`,
  `frontend/.env.example`, `backend/.env.example`, `settings.py` (CORS) et `scripts/dev.py`.
- Le nom affiché passe par `src/config/app.js` (`tojson`) et `index.html` (`| e`) : toujours échapper.
- Base de données : SQLite reste le défaut et ne doit dépendre ni de Docker ni de psycopg. Le bloc SQLite
  de `settings.py` est figé par un test (rétrocompatibilité).
- PostgreSQL : identifiants uniquement dans `backend/.env` (`POSTGRES_*` + `DATABASE_URL` interpolée) ;
  jamais de mot de passe dans `compose.yaml` ; port publié sur `127.0.0.1` seulement ; aucun message
  d'erreur ne doit reprendre `DATABASE_URL`.
- Fichiers conditionnels : nom rendu vide ⇒ fichier non généré (`{% if database == 'postgresql' %}…{% endif %}`).
- Paramètres structurants (`project_name`, `package_name`, `database`) : figés après la génération. Ne jamais
  supprimer ni rendre interactive la question `structure_lock` (`ask: false`, jamais `when`), ni retirer
  `_external_data.previous` (protection des projets générés sans verrou), ni les conditions de leurs validateurs
  et la valeur par défaut `UNSET` (aucun choix silencieux) : tout changement via `copier update`/`recopy` est
  refusé avant écriture. Aucune fonctionnalité « unsafe » (`_tasks`, `_migrations`) : pas de `--trust`.
- Documentation générée : commandes compatibles Windows PowerShell 5.1 (pas de `&&`).
- Tests PostgreSQL : `GENERATOR_BACKEND_PYTHON` (interpréteur avec psycopg) ; tests sur base réelle
  seulement si Docker est disponible, sinon ignorés avec un message explicite — ne jamais les présenter
  comme exécutés.

## Versions et publication

- **Code développé ≠ version publiée.** Un changement commité sur la branche principale n'est disponible
  pour les projets qu'une fois tagué : `copier copy` et `copier update` utilisent le **dernier tag**.
  Le noter sous « Non publié » dans `CHANGELOG.md` tant qu'aucun tag ne le contient.
- Tags SemVer **annotés** (`vMAJEUR.MINEUR.CORRECTIF`), posés uniquement sur un commit validé (tests
  rapides et complets verts sur le dernier changement de niveau F, changements ultérieurs validés à leur niveau
  ou par l'« Exception : date de publication ») : `git tag -a v0.6.0 -m "…"`. **Jamais** de tag sans décision explicite
  du propriétaire, jamais déplacé ni supprimé une fois publié, jamais posé sur un commit non validé.
- Publier un tag (`git push origin v0.6.0`) est une décision du propriétaire, après mise à jour de
  `CHANGELOG.md` (section de version, interventions manuelles, limites).
- Tester l'état courant (non tagué) : `copier copy --vcs-ref HEAD "$PWD" ..\essai`. Un projet ainsi généré
  ne doit pas être distribué : il ne pourra pas être mis à jour vers le dernier tag (« downgrading »).
- Toujours documenter la génération avec un chemin **absolu** (`"$PWD"`) ou une URL Git, jamais `.` :
  Copier enregistre `_src_path` tel quel, et un chemin relatif fait échouer `copier update` lancé depuis
  le projet (contournement documenté dans les README, testé par `tests/test_version_upgrade.py`).

- Le modèle `template/` est issu du boilerplate interne (commits `87c7b64` à `b7316ff`, intégré en `083c396`) :
  il n'a pas de version propre et suit celle du générateur (versionnement commun, décision du propriétaire).

## Niveaux de validation

Le niveau se déduit du **diff réel** (ajouts, suppressions, renommages et changements de mode compris), jamais
d'une déclaration : `python tests/test_documentation.py --niveau main` (code 0 : niveau D ; 1 : niveau F ;
2 : erreur). **En cas de doute : niveau F.**

- Fichiers admissibles au niveau D (liste exhaustive, modification seulement) : `README.md`, `CHANGELOG.md`,
  `CLAUDE.md` (section « Organisation » seulement).
- **Niveau D** — documentation racine seule : tous les fichiers changés sont dans cette liste, aucun n'est
  ajouté, supprimé, renommé ni changé de mode. Validation : `test_documentation.py` complet avec
  `GENERATOR_BACKEND_PYTHON` (aucun échec, tests ignorés justifiés), `git diff --check`, et chaque commande
  documentée nouvelle ou modifiée (listée par `--niveau`) **réellement exécutée** dans un dossier temporaire
  isolé. Une commande de publication (push, tag, GitHub Release), destructive ou soumise à une autorisation
  distincte n'est **jamais** exécutée pour satisfaire cette règle : simulation appropriée (`--dry-run`, dépôt
  temporaire) ou demande d'autorisation au propriétaire. Pas de suites longues.
- **Niveau F** — tout le reste : `template/`, `tests/`, `copier.yml`, `requirements-dev.txt`, `.gitattributes`,
  `.gitignore`, `LICENSE`, tout fichier ajouté, supprimé, renommé ou non reconnu, et **toute modification des
  règles de CLAUDE.md** (validation, sécurité, maintenance, publication : toute section autre que
  « Organisation »). Une modification **mixte** (D et F) relève intégralement du niveau F. Validation : suite
  rapide **puis** suite complète (`GENERATOR_FULL=1`, Docker, `GENERATOR_BACKEND_PYTHON`), l'une après
  l'autre, la complète seulement si la rapide a le code 0 (voir « Environnement des suites longues »).
- Le commit doit être **identique au diff validé** (comparaison de `git diff` avec le patch archivé avant les
  tests) ; sinon, nouvelle validation.
- Une règle nouvelle ou assouplie ne s'applique **jamais** au commit qui l'introduit : celui-ci est validé selon
  les règles en vigueur avant lui.

## Exception : date de publication

Seule exception à la validation complète d'un commit à taguer. Conditions, **toutes** requises :

1. un commit **exclusivement consacré à la date**, sans aucune modification fonctionnelle associée ;
2. son parent est le commit candidat **préalablement validé** (suites rapide et complète vertes) ;
3. diff **strictement limité à la date** de la version concernée (titre `## [X.Y.Z] — AAAA-MM-JJ` du
   CHANGELOG et, au besoin, la date de cette version dans le README) :
   `python tests/test_documentation.py --date-seulement HEAD~1 --cible HEAD` doit répondre 0 ;
4. **autorisation écrite préalable** du propriétaire ;
5. `test_documentation.py` vert avec les paramètres de publication appropriés (`GENERATOR_RELEASE=vX.Y.Z`
   avant le tag, sans cette variable après) ;
6. preuves conservées ; le message de commit cite l'empreinte complète du commit validé.

Toute autre modification annule l'exception : le commit relève alors du niveau F.

## Autorisations distinctes

Six décisions **distinctes** et explicites du propriétaire ; aucune n'est **jamais déduite** d'une validation
précédente ni d'une autre autorisation :

1. **Création du commit** (fichiers ajoutés un par un, jamais `git add -A` dans le dépôt du générateur) ;
2. **Intégration locale** dans `main` (`git merge --ff-only`, jamais de commit de fusion) ;
3. **Push de `main`** ;
4. **Création du tag** (annoté, sur un commit validé) ;
5. **Publication du tag** ;
6. **Création de la GitHub Release** (tag existant, aucun fichier joint, corps vérifié après publication).

Un **push atomique** de `main` et du tag (`git push --atomic origin refs/heads/main refs/tags/vX.Y.Z`) n'est
possible que sur autorisation explicite couvrant les deux. Les étapes 1 et 2 ne publient rien : seul un tag
publié change ce que reçoivent les utilisateurs.

## Environnement des suites longues

Avant **toute** suite rapide ou complète, et de nouveau à la fin :

- VS Code **et ses installateurs** (`CodeSetup`) fermés, contrôlés par nom, chemin et ligne de commande ; aucun
  programme lancé depuis `%TEMP%` (cause connue de `WinError 32` / `WinError 5`) ; aucun ancien processus de
  test actif ;
- poste **sur secteur** au début et à la fin, couvercle ouvert, **maintien d'éveil** actif ; un événement
  Kernel-Power pendant l'exécution (105 changement d'alimentation, 42 mise en veille, 107 reprise) rend la
  suite **non retenue** : elle est relancée ;
- suite complète : Docker opérationnel (`docker info` code 0) ;
- `GENERATOR_BACKEND_PYTHON` défini **pour le seul processus des tests**, vers un interpréteur où `django` et
  `psycopg` s'importent (vérifié avant) ; `GENERATOR_RELEASE` absent sauf version candidate ;
  `PYTHONIOENCODING` et `PYTHONUTF8` retirés ; variables restaurées ensuite ;
- espace disque et mémoire suffisants ; aucune autre suite en parallèle ;
- les services et conteneurs des autres projets ne sont **jamais** arrêtés (les tests sur base réelle
  choisissent un port libre).

## Gestion des échecs

- Arrêt immédiat ; journaux conservés tels quels ; **aucune correction ni relance automatique**.
- Diagnostic écrit, cause classée (code, environnement, outil externe) avec ses preuves ; le code de sortie 0
  d'un outil ne suffit pas à conclure.
- Relance seulement sur autorisation, dans un **nouveau journal** (jamais écrasé) ; après un échec
  d'environnement corrigé, la suite concernée est relancée **entièrement**.
- Un résultat n'est jamais déduit ni présenté comme exécuté : un test ignoré n'est pas un test réussi.

## Preuves et traçabilité

- Journaux et rapports **hors du dépôt**, dans un dossier durable par lot ou chantier.
- Chaque journal de suite consigne : commande exacte, versions (Python, Copier, interpréteur backend, Node.js,
  npm, Git, Docker), variables utiles, début, fin, durée, **code de sortie réel**, alimentation.
- Empreintes SHA256 par lot (`SHA256SUMS-…`), **jamais réécrites** : une nouvelle version d'une preuve est un
  nouveau fichier ; les preuves précédentes sont vérifiées avant chaque étape.
- Aucune surveillance ne garde un journal ouvert pendant son écriture (pas de `tail -F`) : lecture ponctuelle.

## Contrôles automatisés et procéduraux

| Contrôle | Automatisé | Où |
|---|---|---|
| Niveau D/F du diff réel (ajouts, suppressions, renommages, modes, sections de CLAUDE.md) | oui | `validation_level`, `ValidationPolicyTests` |
| Liste des commandes documentées nouvelles ou modifiées | oui | `changed_command_lines` (affichée par `--niveau`) |
| Exécution réelle de ces commandes | non : procédural | dossier temporaire isolé |
| Diff limité à la date d'une seule version | oui | `release_date_problems`, `--date-seulement` |
| Parent validé, autorisation écrite, message du commit de date | non : procédural | preuves du lot |
| Cohérence CHANGELOG, README et tags | oui | `release_problems`, `ReleaseProcessTests` |
| Présence de ces règles dans CLAUDE.md | oui | `PolicyDocumentationTests` |
| Environnement des suites longues, six autorisations, gestion des échecs, preuves | non : procédural | journaux et rapports |

## Précautions pour les mises à jour Copier

- Le code de sortie 0 de `copier update` ne prouve pas l'absence de conflit : les tests vérifient
  marqueurs, `.rej`, index Git et `scripts/check_update.py` (lecture seule, codes 0/1/2/3).
- **Migrations du modèle** : ne jamais modifier ni renommer une migration déjà publiée (elle peut être
  appliquée chez les utilisateurs) ; toute évolution = nouvelle migration au nom distinctif
  (`python manage.py makemigrations <app> --name modele_<sujet>`) pour limiter les collisions de noms
  avec les migrations des utilisateurs. Signaler dans `CHANGELOG.md` toute migration ajoutée.
- **Variables d'environnement** (`backend/.env.example`) : jamais de vraie valeur. Nommer toute nouvelle
  variable secrète avec un suffixe `_SECRET`, `_PASSWORD`, `_TOKEN` ou `_KEY` : `init_env.py --add-missing`
  lui génère alors une valeur aléatoire. Sinon, une valeur factice (`remplace-par-…`, `votre-…`, `…-a-changer`),
  un nom sensible (`…_DSN`, `…_AUTH_…`) ou une URL avec mot de passe littéral la rendent MANUELLE (non
  recopiée, signalée). Attention : à la **création** du `.env`, seules `SECRET_KEY` et `POSTGRES_PASSWORD`
  sont générées ; le reste de l'exemple est recopié. Une variable renommée ou dont la valeur d'exemple
  change n'est jamais propagée aux `.env` existants : le documenter dans `CHANGELOG.md`.
- Ne jamais documenter `--conflict rej` ni `-d` sur un paramètre structurant comme une procédure.
- **Versions sources des tests de mise à jour** (`tests/test_version_upgrade.py`) : `RELEASES` (tags publiés,
  ajoutés seulement après leur publication) est la seule liste ; `SOURCES` en dérive (`tuple(RELEASES)`) et ne
  se modifie jamais à part. Tout ajout ou changement dans `RELEASES` impose :
  1. d'examiner ses conséquences sur chaque scénario (verrou structurel : `OLD_RELEASES` dans
     `tests/test_structure_lock.py`, situation D, sources de `test_frontend_after_update`) ;
  2. de déclarer dans `CLONE_EOL` les fins de ligne attendues du clone de cette version sous
     `core.autocrlf=true` (`"crlf"` ou `"lf"`, aucune valeur par défaut) ;
  3. de les déduire des règles `.gitattributes` de cette version (`git show <tag>:template/.gitattributes`),
     jamais d'une hypothèse silencieuse ;
  4. de valider la matrice complète, SQLite et PostgreSQL, suite rapide **et** suite complète
     (`GENERATOR_FULL=1`, Docker, `GENERATOR_BACKEND_PYTHON`) : la variante « autre poste », npm et
     PostgreSQL réel ne tournent qu'en suite complète ; aucun tag sans ces deux suites vertes ;
  5. de conserver les journaux et les véritables codes de sortie de ces suites (jamais un résultat déduit).

## Commandes

```powershell
.venv\Scripts\activate
pip install -r requirements-dev.txt
python -m unittest discover -s tests -v                       # tests rapides (~1 h)
$env:GENERATOR_FULL = "1"; python -m unittest discover -s tests -v; Remove-Item Env:GENERATOR_FULL
copier copy "$PWD" ..\mon-projet                              # générer un projet (dernier tag)
copier copy --vcs-ref HEAD "$PWD" ..\essai                    # essayer l'état courant (non distribuable)
python tests/test_documentation.py --niveau main              # niveau D ou F du diff réel (0 : D, 1 : F, 2 : erreur)
python tests/test_documentation.py --date-seulement HEAD~1 --cible HEAD   # exception de date (0 : conforme)
```

## Avant une publication (tag)

- [ ] Tests rapides et complets verts, PostgreSQL réel compris (Docker, `GENERATOR_BACKEND_PYTHON`), dont
      `tests/test_version_upgrade.py` : mise à jour depuis **chaque** version publiée vers la nouvelle
      (une fois la version publiée, l'ajouter à `RELEASES` avec l'objet du tag et le commit visé, vérifiés par `git rev-parse`)
- [ ] `CHANGELOG.md` : section de version, interventions manuelles, limites connues
- [ ] Documentation (README racine, `template/README.md.jinja`) à jour ; tests `test_documentation.py` verts
- [ ] `LICENSE` présent ; prérequis (Python, Node.js exigé par Vite, Copier, Docker) cohérents entre le README
      racine et `template/README.md.jinja`
- [ ] Distribution publique : l'URL du README (`bouye1978saturnin-gif/generateur-django-react`) est celle du
      dépôt réellement publié (jamais d'URL inventée ni de marqueur restant) ; génération et mise à jour depuis
      cette URL vérifiées à la main après le push (non couvertes par les tests)
- [ ] Date de la section de version du `CHANGELOG.md` = jour réel de création du tag, vérifiée juste avant le
      commit définitif et le tag
- [ ] Confidentialité avant le push : aucune adresse e-mail personnelle dans les auteurs, committers et taggers
      (`git log --all --format='%an %ae %cn %ce'`, `git cat-file -p <tag>`) ni dans les fichiers suivis
- [ ] Commit tagué validé selon « Niveaux de validation » (ou « Exception : date de publication »)
- [ ] Suites longues sous Windows (« Environnement des suites longues ») : poste sur secteur, **couvercle ouvert**, sans mise en veille (une veille
      provoque des `TimeoutExpired` à délai négatif, sans rapport avec le code)
- [ ] Décision explicite du propriétaire pour créer et publier le tag

## Publier une version

Les tests documentaires (`release_problems` dans `tests/test_documentation.py`) exigent que chaque version
du CHANGELOG et du README corresponde à un tag **annoté** contenu dans HEAD. Seule exception : la version
candidate déclarée par `GENERATOR_RELEASE=vX.Y.Z`, strictement supérieure au dernier tag, avant son tag.

1. **Préparer** (commit de publication, sans tag) : déplacer le contenu de « Non publié » dans
   `## [X.Y.Z] — AAAA-MM-JJ` (date prévue du tag), avec la ligne
   ``Tag `vX.Y.Z` (commit de publication) : « message du tag »`` et des notes de version ; laisser
   « Non publié » vide ; annoncer `vX.Y.Z` dans le README (« Dernière version publiée »).
2. **Valider** ce commit : suites rapide puis complète (Docker), avec `$env:GENERATOR_RELEASE = "vX.Y.Z"`.
   Entre ce commit et le tag, les tests documentaires **échouent sans** `GENERATOR_RELEASE` : c'est voulu.
3. **Corriger** si nécessaire par de nouveaux commits (le tag se pose sur le dernier commit validé, qui doit
   contenir la section). **Abandonner** avant le tag : `git revert` du commit de publication (jamais de
   `git reset --hard` sur une branche partagée).
4. **Taguer**, sur décision explicite du propriétaire : `git tag -a vX.Y.Z -m "message du tag" <commit validé>`.
   Puis `python -m unittest discover -s tests -p "test_documentation.py" -v` **sans** `GENERATOR_RELEASE`.
   Un tag publié n'est jamais déplacé ni supprimé ; « (commit de publication) » peut ensuite être remplacé
   par l'empreinte du commit du tag, dans un commit ultérieur.
5. **Publier** (`git push origin vX.Y.Z`) : décision distincte du propriétaire. Première publication : pousser
   aussi la branche (`git push origin main`) et les tags antérieurs déjà créés. Distribuer uniquement par Git
   (dépôt ou `git archive`), jamais une copie ou une archive ZIP du dossier local : `template/` peut y contenir
   des fichiers ignorés (`backend/.env`, `db.sqlite3`, `node_modules`). Avant un premier push public, vérifier
   les adresses e-mail des auteurs de commits (`git log --format='%ae'`), publiées avec l'historique.

## Avant un commit

- [ ] Validation du niveau du diff réel (« Niveaux de validation ») : niveau F = tests du générateur verts
      (rapides et complets) ; niveau D = `test_documentation.py`, `git diff --check`, commandes modifiées exécutées
- [ ] `git status` : aucun `.env`, `db.sqlite3`, `.venv*`, `node_modules` proposé
- [ ] Les fichiers protégés listés dans `template/CLAUDE.md` ne sont modifiés qu'avec justification
