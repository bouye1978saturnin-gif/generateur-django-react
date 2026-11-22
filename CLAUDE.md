# CLAUDE.md — Générateur Copier React + Django

Ce dépôt est un **générateur** : le code du projet généré vit dans `template/`.
Les règles du projet généré (stack, sécurité, fichiers sensibles, commandes) sont dans
`template/CLAUDE.md` et s'appliquent à tout ce qui se trouve sous `template/`.

## Organisation

| Chemin | Rôle |
|---|---|
| `copier.yml` | Questions, `_subdirectory: template`, `_templates_suffix: .jinja`, exclusions |
| `template/` | Code du projet généré |
| `tests/test_generation.py` | Tests du générateur (unittest, génération en dossier temporaire) |
| `requirements-dev.txt` | Outillage du générateur (copier) — ne pas mélanger avec `template/backend/requirements.txt` |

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

## Commandes

```powershell
.venv\Scripts\activate
pip install -r requirements-dev.txt
python -m unittest discover -s tests -v                       # tests rapides
$env:GENERATOR_FULL = "1"; python -m unittest discover -s tests -v; Remove-Item Env:GENERATOR_FULL
copier copy . ..\mon-projet                                   # générer un projet
```

## Avant un commit

- [ ] Tests du générateur verts (rapides et complets)
- [ ] `git status` : aucun `.env`, `db.sqlite3`, `.venv*`, `node_modules` proposé
- [ ] Les fichiers protégés listés dans `template/CLAUDE.md` ne sont modifiés qu'avec justification
