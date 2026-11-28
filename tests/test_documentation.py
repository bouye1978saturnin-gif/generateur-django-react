"""Tests de la documentation (lot E2.6) : contenu, commandes réellement vérifiées, scénarios exécutés.

Documents couverts : README.md et CLAUDE.md (racine), CHANGELOG.md, et les documents générés
(README.md, CLAUDE.md) d'un projet SQLite et d'un projet PostgreSQL.

Vérifications :
  - sections et avertissements de sécurité présents ; cohérence README / CLAUDE.md / CHANGELOG / Git ;
  - options documentées réelles : Copier (`--help`), scripts (argparse), `manage.py <commande> --help`,
    scripts npm de package.json, services de compose.yaml ;
  - commandes compatibles Windows PowerShell 5.1 ; aucune commande dangereuse présentée comme solution ;
  - rendu Jinja SQLite et PostgreSQL sans syntaxe résiduelle ;
  - scénario documenté EXÉCUTÉ tel quel par powershell.exe dans un projet temporaire : génération,
    versionnement, mise à jour, diagnostic, variables, abandon par stash, validation, fusion, revert,
    sauvegarde et restauration SQLite ;
  - suite complète (GENERATOR_FULL=1) : sauvegarde PostgreSQL réelle avec Docker et restauration dans
    une base de vérification séparée, dans un projet Compose jetable (jamais une base existante).
  - versions (lot E2.8-A) : CHANGELOG, README et tags Git cohérents (`release_problems`) ; version candidate
    admise avant son tag uniquement avec GENERATOR_RELEASE=vX.Y.Z ; mécanisme testé sur des dépôts
    temporaires (jamais de tag dans le dépôt réel).

    python -m unittest discover -s tests -p "test_documentation.py" -v
"""

import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

from test_generation import (
    ANSWERS_FILE, BACKEND_PYTHON, COPIER_CLI, DEFAULT_PROJECT, FICTIVE_DATABASE_URL, PROJECT_B, REPO_ROOT,
    TEMPLATE_DIR, backend_python_has_psycopg, copier_data_args, env_without_overrides, free_local_port, generate,
    git_env, load_init_env_module,
)
from test_update import build_two_version_template

ROOT_DOCS = ("README.md", "CLAUDE.md", "CHANGELOG.md")
GENERATED_DOCS = ("README.md", "CLAUDE.md")
POWERSHELL = shutil.which("powershell") if os.name == "nt" else None
FULL = os.getenv("GENERATOR_FULL") == "1"

# Blocs de commandes documentés et exécutés tels quels par les scénarios (placeholders substitués)
INIT_COMMANDS = ["git init", "git add -A", 'git commit -m "chore: génération initiale"']
VERSION_COMMANDS = ["Select-String -Path .copier-answers.yml -Pattern '^_commit:'",
                    "Select-String -Path .copier-answers.yml -Pattern '^_src_path:'"]
CLEAN_COMMANDS = ["git status --short", "git branch --show-current"]
BRANCH_COMMAND = "git switch -c mise-a-jour-modele"
TAGS_COMMAND = "git ls-remote --tags CHEMIN_OU_URL_DU_GENERATEUR"
UPDATE_COMMAND = "copier update --skip-answered --defaults"
UPDATE_VERSION_COMMAND = "copier update --skip-answered --defaults --vcs-ref vX.Y.Z"
EXAMINE_COMMANDS = ["git status", "git diff --stat", "git diff --name-only --diff-filter=U", "git diff --check"]
CHECK_COMMAND = "python scripts/check_update.py"
ADD_MISSING_COMMAND = "python scripts/init_env.py --add-missing"
MIGRATION_CHECK_COMMANDS = ["cd backend", "python manage.py makemigrations --check --dry-run",
                            "python manage.py migrate --plan", "cd .."]
VALIDATE_COMMANDS = ["git status", "git add -A", "git diff --cached --name-status",
                     'git commit -m "chore: mise à jour du modèle"',
                     "python scripts/check_update.py --ref main", "git switch main", "git merge mise-a-jour-modele"]
STASH_COMMANDS = ['git stash push --include-untracked -m "mise-a-jour-abandonnee"', "git stash list",
                  "git stash show --include-untracked --stat 'stash@{0}'", "git switch main",
                  "git branch -d mise-a-jour-modele"]
NOT_MERGED_COMMAND = "git log --oneline main..mise-a-jour-modele"
REVERT_COMMANDS = ["git log --oneline -5", "git revert --no-edit HASH_DU_COMMIT"]
RESTORE_MIGRATION_COMMAND = "git checkout HEAD -- backend/accounts/migrations/0002_exemple.py"
SQLITE_BACKUP = ["Test-Path backend\\db.sqlite3", "Copy-Item backend\\db.sqlite3 ..\\sauvegarde-{project}-db.sqlite3",
                 "python -c \"import sqlite3; print(sqlite3.connect(r'..\\sauvegarde-{project}-db.sqlite3')"
                 ".execute('PRAGMA integrity_check').fetchone()[0])\""]
SQLITE_RESTORE = ["Move-Item backend\\db.sqlite3 ..\\avant-restauration-{project}-db.sqlite3",
                  "Copy-Item ..\\sauvegarde-{project}-db.sqlite3 backend\\db.sqlite3"]
COMPOSE = "docker compose --env-file backend/.env"
PG_BACKUP = [f"{COMPOSE} up -d --wait",
             f"{COMPOSE} exec -T db sh -c 'pg_dump -U $POSTGRES_USER -d $POSTGRES_DB -F c -f /tmp/sauvegarde.dump'",
             f"{COMPOSE} cp db:/tmp/sauvegarde.dump ..\\sauvegarde-{{project}}.dump",
             f"{COMPOSE} exec -T db rm /tmp/sauvegarde.dump",
             "Test-Path ..\\sauvegarde-{project}.dump"]
PG_VERIFY = [f"{COMPOSE} cp ..\\sauvegarde-{{project}}.dump db:/tmp/verification.dump",
             f"{COMPOSE} exec -T db sh -c 'createdb -U $POSTGRES_USER verification_sauvegarde'",
             f"{COMPOSE} exec -T db sh -c 'pg_restore -U $POSTGRES_USER -d verification_sauvegarde --no-owner "
             "/tmp/verification.dump'",
             f"{COMPOSE} exec -T db sh -c 'psql -U $POSTGRES_USER -d verification_sauvegarde -c ''SELECT count(*) "
             "FROM django_migrations'''",
             f"{COMPOSE} exec -T db sh -c 'dropdb -U $POSTGRES_USER verification_sauvegarde'",
             f"{COMPOSE} exec -T db rm /tmp/verification.dump"]

# Jamais dans un bloc de commandes (la documentation peut les citer comme interdits, en prose)
FORBIDDEN_IN_COMMANDS = ["git reset --hard", "git clean -x", "git clean -fdx", "git clean -xdf", "--conflict rej",
                         "git add backend/.env", "git add -f", "structure_lock=", "--fake", "git stash drop",
                         "git branch -D", "pg_dump >", "&&", "||"]


def powershell_blocks(text):
    return re.findall(r"```powershell\n(.*?)```", text, re.DOTALL)


def command_lines(text):
    """Commandes des blocs PowerShell : une par ligne (ou par segment « ; »), sans commentaire."""
    lines = []
    for block in powershell_blocks(text):
        for line in block.splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                line = re.split(r"\s+#\s", line, maxsplit=1)[0].rstrip()
                lines += [segment.strip() for segment in re.split(r"\s;\s", line) if segment.strip()]
    return lines


def normalized(text):
    return " ".join(text.split())


def fill(command, project):
    return command.replace("{project}", project)


def long_options(line):
    return set(re.findall(r"(?<![\w-])(--[a-z][a-z-]*)", line))


def help_text(command, cwd=None, env=None):
    result = subprocess.run(command, cwd=cwd, env=env or env_without_overrides(), capture_output=True, text=True,
                            encoding="utf-8",
                            errors="replace", timeout=300)
    return result.stdout + result.stderr


class DocumentationChecks:
    """Documents générés pour un projet DATA (rendu réel par Copier)."""

    DATA = None
    EXPECTED = DEFAULT_PROJECT

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="copier-doc-test-")
        cls.project = Path(cls._tmp.name) / cls.EXPECTED["project_name"]
        generate(cls.project, cls.DATA)
        cls.readme = (cls.project / "README.md").read_text(encoding="utf-8")
        cls.claude = (cls.project / "CLAUDE.md").read_text(encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    @property
    def is_postgresql(self):
        return self.EXPECTED["database"] == "postgresql"

    def readme_commands(self):
        return command_lines(self.readme)

    def assert_documented(self, *commands):
        documented = set(self.readme_commands())
        for command in commands:
            with self.subTest(commande=command):
                self.assertIn(fill(command, self.EXPECTED["project_name"]), documented)

    # 1. Sections essentielles
    def test_sections_are_present(self):
        for heading in ("### 0. Projet tout juste généré : le versionner", "## Mettre à jour un projet généré",
                        "### Prérequis", "### Procédure", "### Première mise à jour sous Windows : fins de ligne",
                        "### Sécurité des mises à jour",
                        "### Variables d'environnement : création et mise à jour",
                        "### Migrations Django après une mise à jour", "### Sauvegarder et restaurer la base",
                        "## Récupérer après une mise à jour problématique"):
            with self.subTest(section=heading):
                self.assertIn(f"\n{heading}\n", self.readme)
        self.assertIn("### Mise à jour depuis le générateur", self.claude)
        for step in range(1, 14):
            self.assertIn(f"**{step}. ", self.readme, f"étape {step} de la procédure")

    # 3. Codes de sortie de check_update.py
    def test_exit_codes_match_check_update(self):
        source = (self.project / "scripts" / "check_update.py").read_text(encoding="utf-8")
        documented = dict(re.findall(r"^\| `([0-3])` \| (.+?) \|$", self.readme, re.MULTILINE))
        actual = dict(re.findall(r"^    ([0-3])  (.+)$", source, re.MULTILINE))
        self.assertEqual(sorted(documented), ["0", "1", "2", "3"])
        self.assertEqual(documented, actual, "tableau du README identique à la docstring du script")
        module = load_init_env_module(self.project / "scripts" / "check_update.py")
        self.assertEqual((module.EXIT_OK, module.EXIT_WARNING, module.EXIT_ERROR, module.EXIT_IMPOSSIBLE), (0, 1, 2, 3))
        self.assertIn("DIAGNOSTIC INCOMPLET", self.readme)
        self.assertIn(module.INCOMPLETE, source)

    # 2. Options CLI documentées
    def test_documented_script_options_exist(self):
        scripts = {"scripts/check_update.py": None, "scripts/init_env.py": None, "scripts/dev.py": None}
        for script in scripts:
            scripts[script] = help_text([sys.executable, script, "--help"], cwd=self.project)
        for document in (self.readme, self.claude):
            for line in command_lines(document):
                for script, usage in scripts.items():
                    if script in line:
                        for option in long_options(line):
                            with self.subTest(ligne=line, option=option):
                                self.assertIn(option, usage)

    def test_documented_copier_options_exist(self):
        usage = {sub: help_text(COPIER_CLI + [sub, "--help"]) for sub in ("copy", "update")}
        lines = [line for line in command_lines(self.readme) + command_lines(self.claude) if line.startswith("copier ")]
        self.assertIn(UPDATE_COMMAND, lines)
        for line in lines:
            subcommand = line.split()[1]
            for option in long_options(line):
                with self.subTest(ligne=line, option=option):
                    self.assertIn(option, usage[subcommand])

    def test_documented_django_commands_and_options_exist(self):
        env = env_without_overrides(SECRET_KEY=secrets.token_urlsafe(50), DEBUG="True")
        if self.is_postgresql:
            if not backend_python_has_psycopg():
                self.skipTest(f"psycopg absent de {BACKEND_PYTHON} : définir GENERATOR_BACKEND_PYTHON")
            env["DATABASE_URL"] = FICTIVE_DATABASE_URL
        commands = {}
        for line in command_lines(self.readme) + command_lines(self.claude):
            match = re.search(r"python manage\.py (\w+)(.*)$", line)
            if match:
                commands.setdefault(match.group(1), set()).update(long_options(match.group(2)))
        self.assertTrue({"makemigrations", "migrate", "test", "check"} <= set(commands))
        for command, options in sorted(commands.items()):
            usage = help_text([BACKEND_PYTHON, "manage.py", command, "--help"], cwd=self.project / "backend", env=env)
            with self.subTest(commande=command):
                self.assertNotIn("Unknown command", usage)
            for option in options:
                with self.subTest(commande=command, option=option):
                    self.assertIn(option, usage)

    def test_documented_npm_scripts_and_docker_services_exist(self):
        scripts = json.loads((self.project / "frontend" / "package.json").read_text(encoding="utf-8"))["scripts"]
        lines = command_lines(self.readme) + command_lines(self.claude)
        npm = {m.group(1) for line in lines for m in [re.match(r"npm (?:run )?(\w+)", line)] if m}
        for name in npm - {"ci", "install"}:
            with self.subTest(script=name):
                self.assertIn(name, scripts)
        self.assertTrue({"test", "build", "lint"} <= npm)
        docker_lines = [line for line in lines if line.startswith("docker compose")]
        if not self.is_postgresql:
            self.assertEqual(docker_lines, [], "aucune commande Docker pour un projet SQLite")
            return
        services = set(yaml.safe_load((self.project / "compose.yaml").read_text(encoding="utf-8"))["services"])
        used = set()
        for line in docker_lines:
            used |= set(re.findall(r"(?:exec(?: -T)?|logs) (\w+)", line))
            used |= set(re.findall(r"(?:^|\s)(\w+):/", line))
        self.assertEqual(used - services, set(), "services Docker documentés absents de compose.yaml")
        self.assertIn("db", used)

    # 4 et 7. PowerShell 5.1 et commandes dangereuses
    def test_commands_are_powershell_compatible_and_safe(self):
        for document in (self.readme, self.claude):
            for line in command_lines(document):
                with self.subTest(ligne=line):
                    for forbidden in FORBIDDEN_IN_COMMANDS:
                        self.assertNotIn(forbidden, line)
                    if line.startswith("copier update"):
                        self.assertNotRegex(line, r"\s(-d|--data|--data-file)\s", "aucune réponse forcée en mise à jour")
                    self.assertNotRegex(line, r"^(export|source|rm -rf|cp) ", "syntaxe bash")
                    self.assertNotRegex(line, r"(?<!')stash@\{", "stash@{n} doit être entre apostrophes")
                    if "pg_dump" in line or "pg_restore" in line:
                        self.assertNotRegex(line, r"\s>\s", "pas de redirection PowerShell pour une sauvegarde")

    # 5 et 6. Rendu Jinja
    def test_jinja_rendering_per_database(self):
        for name, text in (("README.md", self.readme), ("CLAUDE.md", self.claude)):
            for marker in ("{{", "{%", "{#"):
                with self.subTest(document=name, marqueur=marker):
                    self.assertNotIn(marker, text)
        project = self.EXPECTED["project_name"]
        if self.is_postgresql:
            self.assert_documented(*PG_BACKUP, *PG_VERIFY)
            self.assertNotIn("Copy-Item backend\\db.sqlite3", self.readme)
            self.assertIn("`SECRET_KEY`, `POSTGRES_PASSWORD`, ou nom finissant", self.readme)
        else:
            self.assert_documented(*SQLITE_BACKUP, *SQLITE_RESTORE)
            self.assertNotIn("pg_dump", self.readme)
            self.assertNotIn("POSTGRES_PASSWORD", self.readme)
        self.assertIn(f"sauvegarde-{project}", self.readme)

    # 8. Avertissements de sécurité
    def test_security_warnings_are_present(self):
        readme, claude = normalized(self.readme), normalized(self.claude)
        for warning in ("**ne garantit pas une fusion sans conflit**", "Copier peut renvoyer le code 0 malgré",
                        "Un échec de Copier ne garantit pas l'absence de modification",
                        "Ne jamais utiliser `--conflict rej`", "protège contre les modifications **accidentelles**",
                        "ne jamais modifier `.copier-answers.yml` à la main",
                        "Ne jamais versionner, afficher ni partager", "Ne jamais y copier un secret d'un autre projet",
                        "**ne restaure pas**", "ne jamais utiliser `git reset --hard`", "**non exhaustive**",
                        "`python manage.py check` ne détecte **pas** les conflits de migrations",
                        "Ne jamais lancer `makemigrations --merge` ni `migrate` sans avoir relu",
                        "Ne pas modifier `.copier-answers.yml` : lancer la mise à jour depuis le dossier où "
                        "`copier copy` avait été exécuté",
                        "des **dizaines de fichiers « modifiés »** alors que leur contenu est inchangé",
                        "Ne pas modifier la configuration Git globale"):
            with self.subTest(avertissement=warning):
                self.assertIn(warning, readme)
        for rule in ("Ne jamais contourner le verrou structurel", "Ne jamais modifier `.copier-answers.yml` à la main",
                     "Ne jamais afficher, recopier ni commiter les valeurs de `backend/.env`",
                     "Ne jamais appliquer une migration conflictuelle sans vérification",
                     "Préserver les fichiers de l'utilisateur", "Demander une validation explicite"):
            with self.subTest(regle=rule):
                self.assertIn(rule, claude)

    def test_documented_procedure_commands_are_present(self):
        self.assert_documented(*INIT_COMMANDS, *VERSION_COMMANDS, *CLEAN_COMMANDS, BRANCH_COMMAND, TAGS_COMMAND,
                               UPDATE_COMMAND, UPDATE_VERSION_COMMAND, *EXAMINE_COMMANDS, CHECK_COMMAND,
                               ADD_MISSING_COMMAND, *MIGRATION_CHECK_COMMANDS, *VALIDATE_COMMANDS, *STASH_COMMANDS,
                               *REVERT_COMMANDS, RESTORE_MIGRATION_COMMAND, NOT_MERGED_COMMAND)

    # 10. Scénario documenté exécuté tel quel (PowerShell 5.1)
    @unittest.skipUnless(POWERSHELL, "scénario PowerShell 5.1 : Windows uniquement (powershell.exe)")
    def test_documented_update_scenario_runs_in_powershell(self):
        if self.is_postgresql and not backend_python_has_psycopg():
            self.skipTest(f"psycopg absent de {BACKEND_PYTHON} : définir GENERATOR_BACKEND_PYTHON")
        scenario = DocumentedScenario(self, self.DATA, self.EXPECTED)
        try:
            scenario.run()
        finally:
            scenario.cleanup()


class DocumentedScenario:
    """Exécute les commandes documentées par powershell.exe dans un projet temporaire."""

    def __init__(self, test, data, expected):
        self.test, self.data, self.expected = test, data, expected
        self._tmp = tempfile.TemporaryDirectory(prefix="copier-doc-scenario-")
        self.root = Path(self._tmp.name)
        self.env = {k: v for k, v in git_env("false").items() if k != "PYTHONDONTWRITEBYTECODE"}
        for key in ("SECRET_KEY", "DATABASE_URL", "DJANGO_SETTINGS_MODULE"):
            self.env.pop(key, None)
        self.main = "main"

    def cleanup(self):
        self._tmp.cleanup()

    def substitute(self, command):
        command = fill(command, self.expected["project_name"])
        command = command.replace("CHEMIN_OU_URL_DU_GENERATEUR", str(self.template_repo))
        command = re.sub(r"\bmain\b", self.main, command)
        if command.startswith("python "):
            command = f"& '{BACKEND_PYTHON}' " + command[len("python "):]
        elif command.startswith("copier "):
            command = f"& '{sys.executable}' -m copier " + command[len("copier "):]
        return command

    def ps(self, command, expected_code=0, cwd=None, replace=None):
        """Une commande DOCUMENTÉE, exécutée seule par powershell.exe ; renvoie sa sortie.

        `replace` : substitution d'un exemple (hash, nom de migration) faite APRÈS la vérification.
        """
        self.test.assertIn(fill(command, self.expected["project_name"]), set(command_lines(self.test.readme)),
                           "commande exécutée = commande documentée")
        for old, new in (replace or {}).items():
            command = command.replace(old, new)
        script = self.substitute(command) + "; exit $LASTEXITCODE"
        result = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", script],
                                cwd=cwd or self.project, env=self.env, capture_output=True, timeout=900)
        output = result.stdout.decode("utf-8", "replace") + result.stderr.decode("utf-8", "replace")
        if expected_code is not None:
            self.test.assertEqual(result.returncode, expected_code, f"{command}\n{output[-3000:]}")
        return output

    def run(self):
        test = self.test
        self.template_repo = build_two_version_template(test, self.root / "modele")
        self.project = self.root / self.expected["project_name"]
        copy = subprocess.run(COPIER_CLI + ["copy", "--defaults", "--quiet", "--vcs-ref", "v1.0.0",
                                            *copier_data_args(self.data), str(self.template_repo), str(self.project)],
                              env=self.env, capture_output=True, text=True, encoding="utf-8", timeout=600)
        test.assertEqual(copy.returncode, 0, copy.stderr[-2000:])

        # Installation, étape 0, puis init_env.py
        for command in INIT_COMMANDS:
            self.ps(command)
        self.ps("python scripts/init_env.py")
        test.assertTrue((self.project / "backend" / ".env").is_file())

        # Procédure de mise à jour, étapes 1 à 8
        test.assertIn("_commit: v1.0.0", self.ps(VERSION_COMMANDS[0]))
        test.assertIn("_src_path:", self.ps(VERSION_COMMANDS[1]))
        test.assertEqual(self.ps(CLEAN_COMMANDS[0]).strip(), "", "dépôt propre")
        self.main = self.ps(CLEAN_COMMANDS[1]).strip()
        test.assertTrue(self.main)
        self.ps(BRANCH_COMMAND)
        test.assertIn("refs/tags/v1.1.0", self.ps(TAGS_COMMAND))
        self.ps(UPDATE_COMMAND)
        for command in EXAMINE_COMMANDS:
            self.ps(command)
        test.assertIn("NOUVELLE_OPTION", self.ps(CHECK_COMMAND, expected_code=1))
        self.ps(ADD_MISSING_COMMAND)
        self.ps(CHECK_COMMAND, expected_code=0)
        if not self.test.is_postgresql:  # étape 10 : la base PostgreSQL exige Docker (suite complète)
            backend = self.project / "backend"
            for command in MIGRATION_CHECK_COMMANDS[1:3]:
                self.ps(command, cwd=backend)

        # Récupération : abandon d'une mise à jour non commitée, par stash vérifié
        env_before = (self.project / "backend" / ".env").read_bytes()
        for command in STASH_COMMANDS[:2]:
            self.ps(command)
        stash = self.ps(STASH_COMMANDS[2])
        test.assertIn("README.md", stash)
        test.assertIn("0002_v110.py", stash, "fichiers non suivis inclus dans le stash")
        for command in STASH_COMMANDS[3:]:
            self.ps(command)
        test.assertEqual(self.ps(CLEAN_COMMANDS[0]).strip(), "", "retour à l'état d'avant la mise à jour")
        test.assertIn("_commit: v1.0.0", self.ps(VERSION_COMMANDS[0]))
        test.assertIn("mise-a-jour-abandonnee", self.ps(STASH_COMMANDS[1]), "le stash est conservé")
        test.assertEqual((self.project / "backend" / ".env").read_bytes(), env_before, "fichiers ignorés intacts")

        # Mise à jour validée, puis fusionnée (étape 13), puis annulée (incident « déjà fusionnée »)
        self.ps(BRANCH_COMMAND)
        self.ps(UPDATE_COMMAND)
        self.ps(ADD_MISSING_COMMAND)
        for command in VALIDATE_COMMANDS:
            self.ps(command)
        test.assertIn("_commit: v1.1.0", self.ps(VERSION_COMMANDS[0]))
        test.assertEqual(self.ps(NOT_MERGED_COMMAND).strip(), "", "branche entièrement fusionnée")
        self.ps(RESTORE_MIGRATION_COMMAND, replace={"0002_exemple.py": "0001_initial.py"})
        merged = self.ps(REVERT_COMMANDS[0]).split()[0]
        self.ps(REVERT_COMMANDS[1], replace={"HASH_DU_COMMIT": merged})
        test.assertIn("_commit: v1.0.0", self.ps(VERSION_COMMANDS[0]), "revert : modèle v1.0.0")
        test.assertEqual(self.ps(CLEAN_COMMANDS[0]).strip(), "")

        # Sauvegarde et restauration SQLite (procédure documentée)
        if not self.test.is_postgresql:
            self.sqlite_backup_and_restore()

    def sqlite_backup_and_restore(self):
        test, project_name = self.test, self.expected["project_name"]
        database = self.project / "backend" / "db.sqlite3"
        database.unlink(missing_ok=True)
        with sqlite3.connect(database) as db:
            db.execute("CREATE TABLE donnees (valeur TEXT)")
            db.execute("INSERT INTO donnees VALUES ('avant')")
        db.close()
        test.assertIn("True", self.ps(SQLITE_BACKUP[0]))
        self.ps(SQLITE_BACKUP[1])
        test.assertEqual(self.ps(SQLITE_BACKUP[2]).strip(), "ok", "intégrité de la sauvegarde")
        backup = self.root / f"sauvegarde-{project_name}-db.sqlite3"
        test.assertTrue(backup.is_file(), "sauvegarde hors du projet")
        with sqlite3.connect(database) as db:
            db.execute("UPDATE donnees SET valeur = 'apres'")
        db.close()
        for command in SQLITE_RESTORE:
            self.ps(command)
        with sqlite3.connect(database) as db:
            restored = db.execute("SELECT valeur FROM donnees").fetchone()[0]
        db.close()
        test.assertEqual(restored, "avant", "base restaurée")
        with sqlite3.connect(self.root / f"avant-restauration-{project_name}-db.sqlite3") as db:
            kept = db.execute("SELECT valeur FROM donnees").fetchone()[0]
        db.close()
        test.assertEqual(kept, "apres", "état antérieur conservé avant la restauration")
        test.assertEqual(self.ps(CLEAN_COMMANDS[0]).strip(), "", "aucune sauvegarde dans le dépôt")


class SqliteDocumentationTests(DocumentationChecks, unittest.TestCase):
    """Documents générés pour un projet SQLite."""


class PostgresqlDocumentationTests(DocumentationChecks, unittest.TestCase):
    """Documents générés pour un projet PostgreSQL (projet B)."""
    DATA = EXPECTED = PROJECT_B

    @unittest.skipUnless(FULL, "test PostgreSQL réel : suite complète uniquement (GENERATOR_FULL=1)")
    @unittest.skipUnless(POWERSHELL, "commandes PowerShell 5.1 : Windows uniquement (powershell.exe)")
    def test_postgresql_backup_and_restore_with_docker(self):
        """Sauvegarde et restauration documentées, dans un projet Compose jetable et une base séparée."""
        docker = shutil.which("docker")
        if docker is None or subprocess.run([docker, "info"], capture_output=True, timeout=60).returncode != 0:
            self.skipTest("Docker indisponible : sauvegarde et restauration PostgreSQL NON exécutées")
        if not backend_python_has_psycopg():
            self.skipTest(f"psycopg absent de {BACKEND_PYTHON} : définir GENERATOR_BACKEND_PYTHON")
        tmp = tempfile.TemporaryDirectory(prefix="copier-doc-pg-")
        self.addCleanup(tmp.cleanup)
        project = Path(tmp.name) / self.EXPECTED["project_name"]
        generate(project, self.DATA)
        subprocess.run([sys.executable, "scripts/init_env.py"], cwd=project, env=env_without_overrides(),
                       capture_output=True, check=True)
        # Isolation : projet Compose et port jetables (prioritaires sur compose.yaml et backend/.env)
        env = env_without_overrides(COMPOSE_PROJECT_NAME=f"copier-doc-{secrets.token_hex(4)}",
                                    POSTGRES_PORT=str(free_local_port()))
        # Garde-fou AVANT toute commande Docker qui écrit : le projet Compose effectif doit être le projet
        # jetable (jamais celui de l'utilisateur, `name:` de compose.yaml), sinon arrêt immédiat.
        config = subprocess.run([docker, "compose", "--env-file", "backend/.env", "config", "--format", "json"],
                                cwd=project, env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(config.returncode, 0, "docker compose config a échoué")
        if json.loads(config.stdout).get("name") != env["COMPOSE_PROJECT_NAME"]:
            self.fail("isolation Docker non garantie : test arrêté avant toute écriture")
        self.addCleanup(subprocess.run, [docker, "compose", "--env-file", "backend/.env", "down", "-v",
                                         "--remove-orphans"], cwd=project, env=env, capture_output=True, timeout=300)
        name = self.EXPECTED["project_name"]

        documented = set(command_lines(self.readme))

        def ps(command):
            command = fill(command, name)
            self.assertIn(command, documented, "commande exécutée = commande documentée")
            script = command + "; exit $LASTEXITCODE"
            result = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", script], cwd=project,
                                    env=env, capture_output=True, timeout=900)
            output = result.stdout.decode("utf-8", "replace") + result.stderr.decode("utf-8", "replace")
            self.assertEqual(result.returncode, 0, f"{command}\n{output[-3000:]}")
            return output

        def sql(database, query):
            """Requête de contrôle propre au test (lancée sans PowerShell : guillemets doubles pour sh)."""
            result = subprocess.run([docker, "compose", "--env-file", "backend/.env", "exec", "-T", "db", "sh", "-c",
                                     f'psql -U $POSTGRES_USER -d {database} -tAc "{query}"'], cwd=project, env=env,
                                    capture_output=True, text=True, timeout=120)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout.strip()

        ps(PG_BACKUP[0])
        manage = [BACKEND_PYTHON, "manage.py"]
        for args in (["migrate", "--noinput"],
                     ["shell", "-c", "from accounts.models import User; "
                                     "User.objects.create(email='verif@example.invalid', username='verif')"]):
            result = subprocess.run(manage + args, cwd=project / "backend", env=env, capture_output=True, text=True,
                                    encoding="utf-8", timeout=300)
            self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        project_db = sql("$POSTGRES_DB", "SELECT count(*) FROM accounts_user")
        migrations = sql("$POSTGRES_DB", "SELECT count(*) FROM django_migrations")

        for command in PG_BACKUP[1:4]:
            ps(command)
        self.assertIn("True", ps(PG_BACKUP[4]))
        backup = project.parent / f"sauvegarde-{name}.dump"
        self.assertTrue(backup.is_file() and backup.read_bytes().startswith(b"PGDMP"), "sauvegarde pg_dump (binaire)")
        for command in PG_VERIFY[:3]:
            ps(command)
        self.assertIn(migrations, ps(PG_VERIFY[3]), "base de vérification exploitable")
        self.assertEqual(sql("verification_sauvegarde", "SELECT email FROM accounts_user"), "verif@example.invalid")
        for command in PG_VERIFY[4:]:
            ps(command)
        self.assertEqual(sql("$POSTGRES_DB", "SELECT count(*) FROM accounts_user"), project_db,
                         "base du projet intacte (restauration non destructive)")
        self.assertEqual(sql("postgres", "SELECT count(*) FROM pg_database WHERE datname = "
                                         "'verification_sauvegarde'"), "0", "base de vérification supprimée")


# ── Cohérence des versions et publication (lot E2.8-A) ───────────────────────
#
# Une version n'est publiée que par un tag annoté. Le CHANGELOG désigne le commit d'un tag :
#   - soit par son empreinte : « Tag `vX.Y.Z` (commit `abcdef1`) » ;
#   - soit par « Tag `vX.Y.Z` (commit de publication) », valable seulement si le commit désigné par le
#     tag contient lui-même cette section et cette ligne (vérifié dans Git) : un commit ne peut pas
#     contenir sa propre empreinte.
# GENERATOR_RELEASE=vX.Y.Z (mode publication) admet UNE version candidate, strictement supérieure au
# dernier tag, AVANT la création de son tag : sa section et son annonce dans le README. Rien d'autre
# n'est assoupli.

RELEASE_ENV = "GENERATOR_RELEASE"
VERSION_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
SECTION_RE = re.compile(r"^## \[(\d+\.\d+\.\d+)\] — \d{4}-\d{2}-\d{2}$")
PUBLICATION_COMMIT = "(commit de publication)"


def version_key(tag):
    return tuple(map(int, VERSION_RE.match(tag).groups()))


def release_problems(repo, changelog, readme, release=None):
    """Incohérences entre CHANGELOG, README et tags Git du dépôt `repo` (liste vide : cohérent)."""
    def git(*args):
        return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, encoding="utf-8",
                              errors="replace")

    def is_commit(ref):
        return git("cat-file", "-e", f"{ref}^{{commit}}").returncode == 0

    def is_ancestor(commit, ref):
        return git("merge-base", "--is-ancestor", commit, ref).returncode == 0

    problems = []
    tags = sorted((t for t in git("tag", "-l", "v*").stdout.split() if VERSION_RE.match(t)), key=version_key)
    latest = tags[-1] if tags else None
    candidate = None
    if release:
        if not VERSION_RE.match(release):
            return [f"{RELEASE_ENV}={release!r} : format attendu vX.Y.Z"]
        if release not in tags:  # tag déjà créé : mode publication sans effet, contrôles stricts
            if latest and version_key(release) <= version_key(latest):
                problems.append(f"{release} : version candidate non supérieure au dernier tag {latest}")
            candidate = release
    newest = candidate or latest

    # Découpage : « Non publié » puis une section par version, dans l'ordre décroissant
    headings = re.findall(r"^## .*$", changelog, re.MULTILINE)
    if not headings or headings[0] != "## Non publié":
        problems.append("« ## Non publié » doit être la première section du CHANGELOG")
    blocks, versions = {}, []
    for part in re.split(r"(?m)^(?=## )", changelog):
        heading = part.split("\n", 1)[0]
        if heading.startswith("## ["):
            match = SECTION_RE.match(heading)
            if not match:
                problems.append(f"titre de version mal formé : {heading!r} (attendu « ## [X.Y.Z] — AAAA-MM-JJ »)")
                continue
            version = f"v{match.group(1)}"
            if version in blocks:
                problems.append(f"{version} : section en double")
            blocks[version] = part
            versions.append(version)
    unreleased = changelog.split("\n## [", 1)[0]
    if versions != sorted(versions, key=version_key, reverse=True):
        problems.append(f"sections de version non classées de la plus récente à la plus ancienne : {versions}")
    if candidate and (not versions or versions[0] != candidate):
        problems.append(f"{candidate} : la version candidate doit être la première section de version")

    for version in versions:
        if version not in tags and version != candidate:
            problems.append(f"{version} : section sans tag Git (version candidate : mode {RELEASE_ENV}={version})")
    for name, text in (("CHANGELOG.md", changelog), ("README.md", readme)):
        for mention in sorted(set(re.findall(r"`(v\d+\.\d+\.\d+)`", text))):
            if mention not in tags and mention != candidate:
                problems.append(f"{name} : {mention} mentionnée mais absente des tags Git")
    if newest and f"Dernière version publiée (tag Git) : **`{newest}`**" not in readme:
        problems.append(f"README.md : la dernière version annoncée doit être {newest}")

    for commit in sorted(set(re.findall(r"`([0-9a-f]{7})`", changelog))):
        if not is_commit(commit):
            problems.append(f"commit {commit} mentionné mais inexistant")

    for tag in tags:
        tagged = git("rev-parse", f"{tag}^{{commit}}").stdout.strip()
        if git("cat-file", "-t", f"refs/tags/{tag}").stdout.strip() != "tag":
            problems.append(f"{tag} : tag léger ; un tag de version doit être annoté (git tag -a)")
        if not is_ancestor(tagged, "HEAD"):
            problems.append(f"{tag} : le commit du tag n'appartient pas à l'historique de HEAD")
        block = blocks.get(tag)
        if block is None:
            problems.append(f"{tag} : tag absent du CHANGELOG")
            continue
        by_hash = f"Tag `{tag}` (commit `{tagged[:7]}`)"
        by_publication = f"Tag `{tag}` {PUBLICATION_COMMIT}"
        if by_hash in block:
            pass
        elif by_publication in block:
            published = git("show", f"{tagged}:CHANGELOG.md").stdout
            if f"## [{tag[1:]}]" not in published or by_publication not in published:
                problems.append(f"{tag} : « {PUBLICATION_COMMIT} » exige que le commit du tag contienne cette "
                                f"section (tag posé sur un autre commit ?)")
        else:
            problems.append(f"{tag} : ligne « Tag `{tag}` (commit `{tagged[:7]}`) » ou « {by_publication} » absente "
                            f"ou empreinte incorrecte")
        for commit in re.findall(r"`([0-9a-f]{7})`", block):
            if is_commit(commit) and not is_ancestor(commit, tagged):
                problems.append(f"{tag} : le commit {commit} cité n'est pas inclus dans ce tag")

    if candidate and candidate in blocks:
        block = blocks[candidate]
        if f"Tag `{candidate}` {PUBLICATION_COMMIT}" not in block:
            problems.append(f"{candidate} : ligne « Tag `{candidate}` {PUBLICATION_COMMIT} » absente")
        for commit in re.findall(r"`([0-9a-f]{7})`", block):
            if is_commit(commit) and (not is_ancestor(commit, "HEAD") or (latest and is_ancestor(commit, latest))):
                problems.append(f"{candidate} : le commit {commit} cité n'est pas un nouveau commit de HEAD")
    elif candidate:
        problems.append(f"{candidate} : section « ## [{candidate[1:]}] — AAAA-MM-JJ » absente du CHANGELOG")

    for commit in re.findall(r"`([0-9a-f]{7})`", unreleased):
        if not is_commit(commit):
            continue
        if latest and is_ancestor(commit, latest):
            problems.append(f"Non publié : le commit {commit} est déjà contenu dans {latest}")
        if candidate and is_ancestor(commit, "HEAD"):
            problems.append(f"Non publié : le commit {commit} serait publié dans {candidate} (à déplacer)")
    return problems


class ReleaseProcessTests(unittest.TestCase):
    """Mécanisme de publication, sur des dépôts Git temporaires (jamais de tag dans le dépôt réel)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="copier-release-test-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.count = 0

    def git(self, repo, *args):
        result = subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                                 "-c", "commit.gpgSign=false", "-c", "tag.gpgSign=false", "-c", "core.autocrlf=false",
                                 "-c", "core.hooksPath=", *args], cwd=repo, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def write(self, repo, changelog, readme):
        (repo / "CHANGELOG.md").write_text(changelog, encoding="utf-8", newline="\n")
        (repo / "README.md").write_text(readme, encoding="utf-8", newline="\n")

    def commit(self, repo, message):
        (repo / "code.txt").write_text(message + "\n", encoding="utf-8", newline="\n")
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", message)
        return self.git(repo, "rev-parse", "--short=7", "HEAD")

    @staticmethod
    def changelog(sections, unreleased="Aucun changement non publié.\n"):
        text = "# Changelog\n\n## Non publié\n\n" + unreleased
        for version, body in sections:
            text += f"\n## [{version}] — 2026-11-23\n\n{body}\n"
        return text

    @staticmethod
    def readme(version):
        return f"> Dernière version publiée (tag Git) : **`{version}`**.\n"

    def published_repo(self):
        """v0.1.0 publiée (tag annoté, empreinte), puis un nouveau commit `feature` non publié."""
        self.count += 1
        repo = self.base / f"depot-{self.count}"
        repo.mkdir()
        self.git(repo, "init", "-q")
        first = self.commit(repo, "feat: première version")
        self.git(repo, "tag", "-a", "v0.1.0", "-m", "Version 0.1.0")
        self.v010 = ("0.1.0", f"Tag `v0.1.0` (commit `{first}`).\n\n- `{first}` — Première version.")
        self.write(repo, self.changelog([self.v010]), self.readme("v0.1.0"))
        feature = self.commit(repo, "feat: amélioration")
        return repo, feature

    def candidate(self, repo, feature, line=None, unreleased="Aucun changement non publié.\n"):
        """Section v0.2.0 préparée dans la copie de travail (pas encore commitée)."""
        line = line or f"Tag `v0.2.0` {PUBLICATION_COMMIT} : « Version 0.2.0 »."
        changelog = self.changelog([("0.2.0", f"{line}\n\n- `{feature}` — Amélioration."), self.v010], unreleased)
        self.write(repo, changelog, self.readme("v0.2.0"))
        return changelog, self.readme("v0.2.0")

    def problems(self, repo, release=None):
        return release_problems(repo, (repo / "CHANGELOG.md").read_text(encoding="utf-8"),
                                (repo / "README.md").read_text(encoding="utf-8"), release)

    def test_published_version_with_valid_tag(self):
        repo, _ = self.published_repo()
        self.assertEqual(self.problems(repo), [])
        self.assertEqual(self.problems(repo, "v0.1.0"), [], "mode publication sur une version déjà taguée : sans effet")

    def test_candidate_without_tag_is_accepted_only_in_release_mode(self):
        repo, feature = self.published_repo()
        self.candidate(repo, feature)
        self.assertEqual(self.problems(repo, "v0.2.0"), [], "avant le commit de publication")
        publication = self.commit(repo, "chore: préparer v0.2.0")
        self.assertEqual(self.problems(repo, "v0.2.0"), [], "commit de publication, avant le tag")
        # Tag annoté sur le commit validé : cohérent SANS mode publication, et sans aucune modification
        self.git(repo, "tag", "-a", "v0.2.0", publication, "-m", "Version 0.2.0")
        self.assertEqual(self.problems(repo), [], "après le tag")
        self.assertEqual(self.problems(repo, "v0.2.0"), [])
        # Plus tard, un commit correctif sur la branche : le tag reste cohérent ; l'empreinte peut être ajoutée
        self.commit(repo, "fix: correctif après publication")
        self.assertEqual(self.problems(repo), [])
        text = (repo / "CHANGELOG.md").read_text(encoding="utf-8")
        self.write(repo, text.replace(f"Tag `v0.2.0` {PUBLICATION_COMMIT}", f"Tag `v0.2.0` (commit `{publication}`)"),
                   self.readme("v0.2.0"))
        self.assertEqual(self.problems(repo), [])

    def test_announced_version_without_tag_and_without_release_mode_is_rejected(self):
        repo, feature = self.published_repo()
        self.candidate(repo, feature)
        problems = self.problems(repo)
        self.assertIn("v0.2.0 : section sans tag Git (version candidate : mode GENERATOR_RELEASE=v0.2.0)", problems)
        self.assertIn("CHANGELOG.md : v0.2.0 mentionnée mais absente des tags Git", problems)
        self.assertIn("README.md : la dernière version annoncée doit être v0.1.0", problems)

    def test_inconsistent_versions_and_tags_are_rejected(self):
        def expect(problems, fragment):
            self.assertTrue(any(fragment in p for p in problems), f"{fragment!r} attendu dans {problems}")

        with self.subTest("format du mode publication"):
            repo, feature = self.published_repo()
            self.candidate(repo, feature)
            expect(self.problems(repo, "0.2"), "format attendu vX.Y.Z")
        with self.subTest("version candidate non supérieure au dernier tag"):
            repo, feature = self.published_repo()
            self.candidate(repo, feature)
            expect(self.problems(repo, "v0.0.9"), "non supérieure au dernier tag v0.1.0")
        with self.subTest("mode publication sur une autre version que la section préparée"):
            repo, feature = self.published_repo()
            self.candidate(repo, feature)
            problems = self.problems(repo, "v0.3.0")
            expect(problems, "v0.3.0 : section « ## [0.3.0] — AAAA-MM-JJ » absente")
            expect(problems, "v0.2.0 : section sans tag Git")
        with self.subTest("candidate avec une empreinte (impossible dans son propre commit)"):
            repo, feature = self.published_repo()
            self.candidate(repo, feature, line=f"Tag `v0.2.0` (commit `{feature}`) : « Version 0.2.0 ».")
            expect(self.problems(repo, "v0.2.0"), f"ligne « Tag `v0.2.0` {PUBLICATION_COMMIT} » absente")
        with self.subTest("commit laissé dans « Non publié » alors qu'il serait publié"):
            repo, feature = self.published_repo()
            self.candidate(repo, feature, unreleased=f"- `{feature}` — Amélioration.\n")
            expect(self.problems(repo, "v0.2.0"), f"Non publié : le commit {feature} serait publié dans v0.2.0")
        with self.subTest("tag léger"):
            repo, feature = self.published_repo()
            self.candidate(repo, feature)
            publication = self.commit(repo, "chore: préparer v0.2.0")
            self.git(repo, "tag", "v0.2.0", publication)
            expect(self.problems(repo), "v0.2.0 : tag léger")
        with self.subTest("tag posé sur un commit qui ne contient pas la section"):
            repo, feature = self.published_repo()
            self.git(repo, "tag", "-a", "v0.2.0", feature, "-m", "Version 0.2.0")
            self.candidate(repo, feature)
            self.commit(repo, "chore: préparer v0.2.0")
            expect(self.problems(repo), "exige que le commit du tag contienne cette section")
        with self.subTest("empreinte incorrecte"):
            repo, feature = self.published_repo()
            self.candidate(repo, feature, line=f"Tag `v0.2.0` (commit `{feature}`) : « Version 0.2.0 ».")
            publication = self.commit(repo, "chore: préparer v0.2.0")
            self.git(repo, "tag", "-a", "v0.2.0", publication, "-m", "Version 0.2.0")
            expect(self.problems(repo), "empreinte incorrecte")
        with self.subTest("tag absent du CHANGELOG"):
            repo, feature = self.published_repo()
            self.git(repo, "tag", "-a", "v0.2.0", feature, "-m", "Version 0.2.0")
            expect(self.problems(repo), "v0.2.0 : tag absent du CHANGELOG")
        with self.subTest("sections mal classées"):
            repo, feature = self.published_repo()
            changelog, readme = self.candidate(repo, feature)
            head, v020, v010 = re.split(r"(?m)^(?=## \[)", changelog)
            expect(release_problems(repo, head + v010 + v020, readme, "v0.2.0"), "non classées")


class RootDocumentationTests(unittest.TestCase):
    """README.md, CLAUDE.md et CHANGELOG.md à la racine : contenu et cohérence avec Git et le code."""

    @classmethod
    def setUpClass(cls):
        cls.docs = {name: (REPO_ROOT / name).read_text(encoding="utf-8") for name in ROOT_DOCS}

    def test_sections_are_present(self):
        expected = {
            "README.md": ["## Générer un projet", "### Version taguée ou commit non tagué",
                          "### Premières étapes dans le projet généré", "## Mettre à jour un projet généré",
                          "## Tester le générateur", "## Limites connues"],
            "CLAUDE.md": ["## Versions et publication", "## Précautions pour les mises à jour Copier",
                          "## Avant une publication (tag)", "## Publier une version", "## Règles du générateur"],
            "CHANGELOG.md": ["## Non publié", "### Améliorations", "### Corrections",
                             "### Changements nécessitant une intervention manuelle", "### Limitations connues"],
        }
        for name, headings in expected.items():
            for heading in headings:
                with self.subTest(document=name, section=heading):
                    self.assertIn(f"\n{heading}\n", self.docs[name])

    def test_changelog_readme_and_tags_are_consistent(self):
        """Contrôles stricts ; seule exception : version candidate déclarée par GENERATOR_RELEASE."""
        release = os.getenv(RELEASE_ENV) or None
        problems = release_problems(REPO_ROOT, self.docs["CHANGELOG.md"], self.docs["README.md"], release)
        hint = "" if release else f" (version candidate non encore taguée : définir {RELEASE_ENV}=vX.Y.Z)"
        self.assertEqual(problems, [], "incohérences de version" + hint)

    def test_readme_matches_copier_version(self):
        readme = self.docs["README.md"]
        pinned = re.search(r"^copier==([\d.]+)$", (REPO_ROOT / "requirements-dev.txt").read_text(encoding="utf-8"),
                           re.MULTILINE).group(1)
        minimum = yaml.safe_load((REPO_ROOT / "copier.yml").read_text(encoding="utf-8"))["_min_copier_version"]
        self.assertEqual(pinned, minimum)
        self.assertIn(f"Copier **{minimum}**", readme)
        self.assertNotIn("copy backend\\.env.example", readme, "procédure obsolète supprimée")
        self.assertIn("python scripts/init_env.py", command_lines(readme))

    def test_secret_naming_convention_matches_init_env(self):
        module = load_init_env_module(TEMPLATE_DIR / "scripts" / "init_env.py")
        convention = ", ".join(f"`{suffix}`" for suffix in module.SECRET_SUFFIXES[:-1])
        convention += f" ou `{module.SECRET_SUFFIXES[-1]}`"
        self.assertIn(convention, self.docs["CLAUDE.md"])
        table = ", ".join(f"`{suffix}`" for suffix in module.SECRET_SUFFIXES)
        self.assertIn(table, (TEMPLATE_DIR / "README.md.jinja").read_text(encoding="utf-8"))

    def test_root_commands_are_safe_and_documented_options_exist(self):
        usage = {sub: help_text(COPIER_CLI + [sub, "--help"]) for sub in ("copy", "update")}
        for name in ("README.md", "CLAUDE.md"):
            for line in command_lines(self.docs[name]):
                with self.subTest(document=name, ligne=line):
                    for forbidden in FORBIDDEN_IN_COMMANDS:
                        self.assertNotIn(forbidden, line)
                    if line.startswith(("copier copy", "copier update")):
                        for option in long_options(line):
                            self.assertIn(option, usage[line.split()[1]])
                    if line.startswith("copier copy"):  # E2.7 : jamais « . » comme source (_src_path relatif)
                        self.assertNotRegex(line, r"\s\.\s", "générer avec un chemin absolu (\"$PWD\") ou une URL")
                    if line.startswith("copier update"):
                        self.assertNotRegex(line, r"\s(-d|--data|--data-file)\s")
                    if line == "copier --version":
                        self.assertIn("--version", help_text(COPIER_CLI + ["--help"]))
        readme, claude = normalized(self.docs["README.md"]), normalized(self.docs["CLAUDE.md"])
        for warning in ("**`copier update` ne garantit pas une fusion sans conflit**",
                        "ne jamais le versionner ni le partager", "changements **non publiés**",
                        "jamais par `.`", "le comportement de Copier, il l'évite",
                        "git diff --cached --name-status"):
            self.assertIn(warning, readme)
        commands = command_lines(self.docs["README.md"])
        self.assertIn('copier copy "$PWD" ..\\gestion-stock', commands)
        self.assertIn("copier update --skip-answered --defaults (Resolve-Path ..\\gestion-stock).Path", commands)
        self.assertIn("**Code développé ≠ version publiée.**", claude)
        self.assertIn("**Jamais** de tag sans décision explicite", claude)


if __name__ == "__main__":
    unittest.main()
