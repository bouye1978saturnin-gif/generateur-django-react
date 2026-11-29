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
| `tests/test_env_sync.py`, `tests/test_documentation.py` | Variables d'environnement (E2.5), documentation (E2.6) |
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
  rapides et complets verts) : `git tag -a v0.6.0 -m "…"`. **Jamais** de tag sans décision explicite
  du propriétaire, jamais déplacé ni supprimé une fois publié, jamais posé sur un commit non validé.
- Publier un tag (`git push origin v0.6.0`) est une décision du propriétaire, après mise à jour de
  `CHANGELOG.md` (section de version, interventions manuelles, limites).
- Tester l'état courant (non tagué) : `copier copy --vcs-ref HEAD "$PWD" ..\essai`. Un projet ainsi généré
  ne doit pas être distribué : il ne pourra pas être mis à jour vers le dernier tag (« downgrading »).
- Toujours documenter la génération avec un chemin **absolu** (`"$PWD"`) ou une URL Git, jamais `.` :
  Copier enregistre `_src_path` tel quel, et un chemin relatif fait échouer `copier update` lancé depuis
  le projet (contournement documenté dans les README, testé par `tests/test_version_upgrade.py`).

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
- [ ] Suites longues sous Windows : poste sur secteur, **couvercle ouvert**, sans mise en veille (une veille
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

- [ ] Tests du générateur verts (rapides et complets)
- [ ] `git status` : aucun `.env`, `db.sqlite3`, `.venv*`, `node_modules` proposé
- [ ] Les fichiers protégés listés dans `template/CLAUDE.md` ne sont modifiés qu'avec justification
