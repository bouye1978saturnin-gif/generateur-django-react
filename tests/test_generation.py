"""Tests du générateur Copier.

Chaque classe génère un projet dans un dossier temporaire indépendant (hors du dépôt),
puis vérifie le résultat. Le dépôt n'est jamais modifié.

    python -m unittest discover -s tests -v                            # tests rapides
    $env:GENERATOR_FULL="1"; python -m unittest discover -s tests -v   # + npm ci, migrations, tests Django/React, lint, build

Variables optionnelles :
- GENERATOR_BACKEND_PYTHON : interpréteur pour les commandes Django des projets générés
  (défaut : celui qui lance les tests). Il doit contenir psycopg pour vérifier les projets PostgreSQL,
  sinon ces vérifications sont ignorées avec un message explicite.
- Docker (commande `docker` disponible, démon démarré) : active les tests sur un PostgreSQL réel,
  dans un projet Compose temporaire supprimé à la fin (volume compris).

Dépendances : copier (requirements-dev.txt), git, Django (backend/requirements.txt), Node.js/npm
pour les tests complets.
"""

import ast
import hashlib
import html
import importlib.util
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest import mock

import dj_database_url
import jinja2
import yaml
from copier import run_copy
from dotenv import dotenv_values

REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = REPO_ROOT / "template"
TEMPLATE_SUFFIX = ".jinja"
ANSWERS_FILE = ".copier-answers.yml"
BACKEND_PYTHON = os.getenv("GENERATOR_BACKEND_PYTHON") or sys.executable
PSYCOPG_VERSION = "3.3.9"
POSTGRES_IMAGE = "postgres:17"

# Valeurs par défaut de copier.yml (aucune réponse fournie) : projet C de la recette
DEFAULT_PROJECT = {
    "project_name": "mon-projet",
    "app_display_name": "Mon Projet",
    "package_name": "mon_projet",
    "django_port": 8000,
    "react_port": 5173,
    "database": "sqlite",
}
PROJECT_A = {
    "project_name": "gestion-stock",
    "app_display_name": "Gestion de stock",
    "package_name": "gestion_stock",
    "django_port": 8100,
    "react_port": 5180,
    "database": "sqlite",
}
PROJECT_B = {
    "project_name": "facturation-ia",
    "app_display_name": "Facturation IA",
    "package_name": "facturation_ia",
    "django_port": 8200,
    "react_port": 5190,
    "database": "postgresql",
}
# Nom affiché avec caractères à échapper (HTML, JavaScript, Markdown)
PROJECT_SPECIAL_CHARS = {
    "project_name": "outil-special",
    "app_display_name": "L'outil \"Stock\" & <Co> | été",
    "package_name": "outil_special",
    "django_port": 8300,
    "react_port": 5200,
    "database": "sqlite",
}

# Bloc base de données SQLite du lot C : doit rester identique (rétrocompatibilité)
SQLITE_DATABASE_BLOCK = '''DATABASE_URL = os.getenv("DATABASE_URL")

if DATABASE_URL:
    DATABASES = {"default": dj_database_url.parse(DATABASE_URL, conn_max_age=600)}
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }
'''

# Noms et motifs qui ne doivent jamais apparaître dans un projet généré
SENSITIVE_NAMES = {".env", "db.sqlite3", "db.sqlite3-journal", "node_modules", ".venv", ".venv_old",
                   "__pycache__", "staticfiles", "dist", ".git", ".pytest_cache", "htmlcov"}
SENSITIVE_SUFFIXES = (".pyc", ".pyo", ".key", ".pem", ".log")

# Syntaxes Django/React légitimes dans un fichier rendu par Jinja (protégées par {% raw %})
ALLOWED_TEMPLATE_SYNTAX = {"backend/{package}/settings.py": ["{% static %}"]}

# Tests Django qui ne touchent pas la base (SimpleTestCase) : exécutables sans serveur PostgreSQL
DATABASE_FREE_TESTS = ["core.tests_postgresql", "core.tests.ProductionSettingsTests",
                       "core.tests.AdminPathSettingsTests", "core.tests.LoggingSettingsTests",
                       "core.tests.ProcfileTests"]
FICTIVE_DATABASE_URL = "postgresql://fictif:fictif@127.0.0.1:5432/fictif"


def essential_files(package, database):
    files = [
        ".gitignore", ".gitattributes", "README.md", "CLAUDE.md", ANSWERS_FILE, "scripts/dev.py",
        "scripts/init_env.py", "scripts/check_update.py",
        "backend/manage.py", "backend/requirements.txt", "backend/Procfile", "backend/.env.example",
        f"backend/{package}/__init__.py", f"backend/{package}/settings.py", f"backend/{package}/urls.py",
        f"backend/{package}/wsgi.py", f"backend/{package}/asgi.py",
        "backend/accounts/models.py", "backend/accounts/views.py", "backend/accounts/serializers.py",
        "backend/accounts/urls.py", "backend/accounts/tests.py", "backend/accounts/migrations/0001_initial.py",
        "backend/core/views.py", "backend/core/tests.py",
        "frontend/package.json", "frontend/package-lock.json", "frontend/vite.config.js",
        "frontend/index.html", "frontend/.env.example", "frontend/.oxlintrc.json",
        "frontend/src/index.css", "frontend/src/main.jsx", "frontend/src/App.jsx",
        "frontend/src/config/app.js", "frontend/src/api/client.js", "frontend/src/api/client.test.js",
        "frontend/src/features/auth/AuthContext.jsx", "frontend/src/features/auth/session.js",
        "frontend/src/routes/AppRouter.jsx", "frontend/src/routes/ProtectedRoute.jsx",
        "frontend/src/components/ui/Navbar.jsx", "frontend/src/pages/HomePage.jsx",
    ]
    if database == "postgresql":
        files += ["compose.yaml", "backend/core/tests_postgresql.py"]
    return files


def git_visible_template_files():
    """Fichiers de template/ que Copier voit : suivis, ou nouveaux et non ignorés par Git."""
    output = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "--", "template"],
        cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout
    files = set()
    for line in output.splitlines():
        relative = Path(line).relative_to("template")
        if (TEMPLATE_DIR / relative).is_file():  # ignore les suppressions non encore validées
            files.add(relative.as_posix())
    return files


_PATH_ENV = jinja2.Environment(undefined=jinja2.StrictUndefined)


def rendered_path(template_relative, answers):
    """Chemin produit par Copier pour un fichier du modèle, ou None s'il n'est pas généré.

    Chaque segment est rendu par Jinja comme le fait Copier : un segment vide
    (ex. `{% if database == 'postgresql' %}compose.yaml{% endif %}`) exclut le fichier.
    """
    context = {**answers, "_copier_conf": {"answers_file": ANSWERS_FILE}}
    if template_relative.endswith(TEMPLATE_SUFFIX):  # Copier retire le suffixe avant de tester le nom vide
        template_relative = template_relative[: -len(TEMPLATE_SUFFIX)]
    segments = []
    for segment in template_relative.split("/"):
        rendered = _PATH_ENV.from_string(segment).render(context)
        if not rendered:
            return None
        segments.append(rendered)
    return "/".join(segments)


def generated_files(root):
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


def generate(destination, data=None):
    with warnings.catch_warnings():
        # Pendant le développement, le dépôt contient des changements non validés : Copier les inclut.
        warnings.simplefilter("ignore")
        run_copy(str(REPO_ROOT), str(destination), data=data or {}, defaults=True,
                 quiet=True, unsafe=False, vcs_ref="HEAD")


# Sortie redirigée : sans PYTHONIOENCODING, un enfant Python écrit dans l'encodage local (cp1252 sous Windows), alors que
# les tests décodent en UTF-8. Les environnements des enfants l'imposent donc au lieu de dépendre du parent (P11, P12) ;
# une valeur explicite reste prioritaire (test de console limitée).
CHILD_PYTHON_IO = {"PYTHONIOENCODING": "utf-8"}


def backend_env(database="sqlite", database_url=None):
    env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "DJANGO_SETTINGS_MODULE")}
    # Clé générée pour le test uniquement, jamais écrite sur disque
    env.update({"SECRET_KEY": secrets.token_urlsafe(50), "DEBUG": "True", "PYTHONDONTWRITEBYTECODE": "1",
                **CHILD_PYTHON_IO})
    if database == "postgresql":
        env["DATABASE_URL"] = database_url or FICTIVE_DATABASE_URL
    return env


def backend_python_has_psycopg():
    result = subprocess.run([BACKEND_PYTHON, "-c", "import psycopg"], capture_output=True, timeout=60)
    return result.returncode == 0


# ── Initialisation de backend/.env (lot E1) ──────────────────────────────────

INIT_ENV = "scripts/init_env.py"
EXAMPLE_SECRETS = {"SECRET_KEY": "remplace-par-une-vraie-cle-secrete",
                   "POSTGRES_PASSWORD": "dev-local-uniquement-a-changer"}
# Variables qui, présentes dans l'environnement du test, masqueraient celles de backend/.env
ENV_OVERRIDES = ("SECRET_KEY", "DATABASE_URL", "DJANGO_SETTINGS_MODULE", "POSTGRES_DB", "POSTGRES_USER",
                 "POSTGRES_PASSWORD", "POSTGRES_PORT")


def env_without_overrides(**extra):
    """Environnement sans variable de configuration : seul backend/.env fait foi (sauf `extra`, prioritaire)."""
    env = {k: v for k, v in os.environ.items() if k not in ENV_OVERRIDES}
    env.update({"PYTHONDONTWRITEBYTECODE": "1", **CHILD_PYTHON_IO, **extra})
    return env


def init_env_sandbox(project, destination, full_backend=False):
    """Copie isolée du projet pour exécuter init_env.py sans toucher au projet généré partagé."""
    ignore = shutil.ignore_patterns("__pycache__", ".env", "db.sqlite3", "staticfiles")
    shutil.copytree(project / "scripts", destination / "scripts", ignore=ignore)
    if full_backend:
        shutil.copytree(project / "backend", destination / "backend", ignore=ignore)
        if (project / "compose.yaml").is_file():
            shutil.copy2(project / "compose.yaml", destination)
    else:
        (destination / "backend").mkdir(parents=True)
        shutil.copy2(project / "backend" / ".env.example", destination / "backend")
    return destination


def run_init_env(root, env=None, python=None):
    # Sortie redirigée : sans PYTHONIOENCODING, Python écrit dans l'encodage local (cp1252 sous Windows), alors que le
    # test décode en UTF-8. On l'impose (sauf `env` explicite : test de console limitée) au lieu de dépendre du parent.
    if env is None:
        env = env_without_overrides(PYTHONIOENCODING="utf-8")
    return subprocess.run([python or sys.executable, INIT_ENV], cwd=root, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)


def active_env_values(path):
    """Valeurs brutes (sans interpolation) des lignes actives d'un fichier .env."""
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^([A-Za-z_]\w*)=(.*)$", line)
        if match:
            values[match.group(1)] = match.group(2)
    return values


def assert_not_leaked(test, secret, *outputs):
    """Échec sans jamais reproduire le secret dans le message."""
    test.assertTrue(len(secret) >= 20, "secret trop court pour un contrôle fiable")
    for output in outputs:
        test.assertFalse(secret in output, "un secret apparaît dans la sortie du script")


def sha256(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def load_init_env_module(path):
    """Importe une copie de init_env.py (ROOT dérivé de son emplacement : le bac à sable)."""
    spec = importlib.util.spec_from_file_location(f"init_env_{secrets.token_hex(4)}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ── Fins de ligne et core.autocrlf (lot E2.1) ────────────────────────────────

COPIER_CLI = [sys.executable, "-m", "copier"]
GIT_IDENTITY = {"GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
                "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.invalid"}
# Modifications apportées par la version fictive v1.1.0 du modèle (dépôt temporaire uniquement)
TEMPLATE_V11_README_LINE = "Ligne ajoutée par la version 1.1.0 du modèle."
TEMPLATE_V11_VIEWS_LINE = "# Ajout de la version 1.1.0 du modèle"


def git_env(autocrlf):
    """Environnement Git avec core.autocrlf imposé, sans toucher à la configuration de l'utilisateur.

    GIT_CONFIG_COUNT/KEY/VALUE (Git >= 2.31) prime sur ~/.gitconfig et est hérité par les
    commandes Git lancées par Copier.
    """
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_CONFIG_")}
    env.update(GIT_IDENTITY, GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.autocrlf",
               GIT_CONFIG_VALUE_0=autocrlf, PYTHONDONTWRITEBYTECODE="1", **CHILD_PYTHON_IO)  # Copier : enfant Python
    return env


def run_git(test, args, cwd, env, check=True):
    result = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=300)
    if check:
        test.assertEqual(result.returncode, 0, f"git {' '.join(args)} : {result.stderr[-2000:]}")
    return result


def edit_text(path, old, new):
    text = path.read_text(encoding="utf-8")
    if old not in text:
        raise AssertionError(f"{path.name} : texte attendu introuvable ({old!r})")
    path.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")


def build_template_repo(test, destination, with_gitattributes=True):
    """Dépôt Git temporaire du générateur, versions fictives v1.0.0 puis v1.1.0.

    Instantané de l'arbre de travail (changements non validés compris) : les tags n'existent
    que dans ce dépôt jetable, jamais dans le dépôt réel.
    """
    listing = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                             cwd=REPO_ROOT, capture_output=True, check=True).stdout.decode("utf-8")
    for relative in filter(None, listing.split("\0")):
        source = REPO_ROOT / relative
        if not source.is_file() or (not with_gitattributes and relative == "template/.gitattributes"):
            continue
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    env = git_env("false")
    run_git(test, ["init", "-q"], destination, env)
    run_git(test, ["add", "-A"], destination, env)
    run_git(test, ["commit", "-q", "-m", "modèle v1.0.0"], destination, env)
    run_git(test, ["tag", "v1.0.0"], destination, env)
    edit_text(destination / "template/README.md.jinja", "## Installation",
              f"## Nouveautés\n\n{TEMPLATE_V11_README_LINE}\n\n## Installation")
    views = destination / "template/backend/core/views.py"
    views.write_bytes(views.read_bytes() + f"\n{TEMPLATE_V11_VIEWS_LINE}\n".encode("utf-8"))
    run_git(test, ["commit", "-q", "-am", "modèle v1.1.0"], destination, env)
    run_git(test, ["tag", "v1.1.0"], destination, env)
    return destination


def copier_data_args(data):
    return [arg for key, value in (data or {}).items() for arg in ("-d", f"{key}={value}")]


def text_files_with_crlf(root):
    """Fichiers texte (sans octet nul) contenant au moins une fin de ligne CRLF, hors .git."""
    found = []
    for path in root.rglob("*"):
        if path.is_file() and ".git" not in path.relative_to(root).parts:
            data = path.read_bytes()
            if b"\0" not in data and b"\r\n" in data:
                found.append(path.relative_to(root).as_posix())
    return sorted(found)


def porcelain_paths(status_output):
    return sorted(line[3:] for line in status_output.splitlines() if line.strip())


def assert_html_title(test, page, expected_name):
    """Le <title> affiche exactement le nom, sans HTML actif (caractères spéciaux échappés)."""
    match = re.search(r"<title>(.*?)</title>", page, re.DOTALL)
    test.assertIsNotNone(match)
    test.assertEqual(html.unescape(match.group(1)), expected_name)
    test.assertNotIn("<", match.group(1))
    test.assertNotRegex(match.group(1), r"&(?!(amp|lt|gt|quot|#\d+|#x[0-9a-fA-F]+);)")


class GeneratedProjectMixin:
    """Génère une fois par classe le projet décrit par DATA (None : valeurs par défaut)."""

    DATA = None
    EXPECTED = DEFAULT_PROJECT

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="copier-gen-test-")
        cls.project = Path(cls._tmp.name) / cls.EXPECTED["project_name"]
        generate(cls.project, cls.DATA)
        cls.files = generated_files(cls.project)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def read(self, relative):
        return (self.project / relative).read_text(encoding="utf-8")

    @property
    def pkg(self):
        return self.EXPECTED["package_name"]

    @property
    def is_postgresql(self):
        return self.EXPECTED["database"] == "postgresql"

    def require_backend_driver(self):
        if self.is_postgresql and not backend_python_has_psycopg():
            self.skipTest(f"psycopg absent de {BACKEND_PYTHON} : définir GENERATOR_BACKEND_PYTHON "
                          "vers un interpréteur où backend/requirements.txt (PostgreSQL) est installé")


class GenerationChecks(GeneratedProjectMixin):
    """Vérifications communes à tous les projets générés."""

    # ── Structure, exclusions, contenu copié ─────────────────────────────────

    def test_01_generation_completes_outside_repository(self):
        self.assertTrue(self.project.is_dir())
        self.assertFalse(self.project.resolve().is_relative_to(REPO_ROOT),
                         "la génération de test doit se faire hors du dépôt")

    def test_02_essential_files_are_present(self):
        missing = [f for f in essential_files(self.pkg, self.EXPECTED["database"]) if f not in self.files]
        self.assertEqual(missing, [], f"fichiers essentiels absents : {missing}")

    def test_03_sensitive_and_local_files_are_excluded(self):
        offending = sorted(
            f for f in self.files
            if set(Path(f).parts) & SENSITIVE_NAMES or f.endswith(SENSITIVE_SUFFIXES)
        )
        self.assertEqual(offending, [], f"fichiers sensibles ou locaux générés : {offending}")
        self.assertIn("backend/.env.example", self.files)
        self.assertIn("frontend/.env.example", self.files)

    def test_03b_env_examples_contain_no_real_secret(self):
        for example in ("backend/.env.example", "frontend/.env.example"):
            for line in self.read(example).splitlines():
                if line.startswith("SECRET_KEY="):
                    self.assertEqual(line, "SECRET_KEY=remplace-par-une-vraie-cle-secrete")
                if line.startswith("POSTGRES_PASSWORD="):
                    self.assertEqual(line, "POSTGRES_PASSWORD=dev-local-uniquement-a-changer")

    def test_03c_no_personal_paths_or_old_project_name(self):
        """Ni chemin local (dossier personnel, dépôt du générateur) ni nom de l'ancien boilerplate."""
        forbidden = {str(Path.home()), Path.home().as_posix(), str(REPO_ROOT), REPO_ROOT.as_posix()}
        for relative in sorted(self.files):
            data = (self.project / relative).read_bytes()
            if b"\0" in data:
                continue
            text = data.decode("utf-8")
            if relative == ANSWERS_FILE:  # _src_path : vérifié à part (test_12)
                text = "\n".join(l for l in text.splitlines() if not l.startswith("_src_path:"))
            with self.subTest(fichier=relative):
                self.assertIsNone(re.search("boilerpla", text, re.IGNORECASE))
                for value in forbidden:
                    self.assertNotIn(value, text)

    def test_04_non_template_files_are_copied_unaltered(self):
        """JSX, Python, JSON... : un fichier sans suffixe .jinja est copié sans altération du contenu.

        Les fins de ligne sont contrôlées à part (test_04c) : la copie de travail locale peut être
        en CRLF sous Windows alors que Git enregistre et livre du LF (.gitattributes).
        """
        expected = {f for f in git_visible_template_files() if not f.endswith(TEMPLATE_SUFFIX)}
        self.assertTrue(any(f.endswith(".jsx") for f in expected))
        for template_relative in sorted(expected):
            relative = rendered_path(template_relative, self.EXPECTED)
            if relative is None:  # fichier conditionnel non généré pour ce projet
                continue
            with self.subTest(fichier=relative):
                self.assertIn(relative, self.files)
                generated = (self.project / relative).read_bytes()
                source = (TEMPLATE_DIR / template_relative).read_bytes()
                if b"\0" in source:
                    self.assertEqual(generated, source)
                else:
                    self.assertEqual(generated.replace(b"\r\n", b"\n"), source.replace(b"\r\n", b"\n"))

    def test_04b_no_unexpected_files(self):
        expected = {rendered_path(f, self.EXPECTED) for f in git_visible_template_files()} - {None}
        self.assertEqual(self.files, expected)

    def test_04c_text_files_use_lf_line_endings(self):
        for relative in sorted(self.files):
            data = (self.project / relative).read_bytes()
            if b"\0" not in data:
                with self.subTest(fichier=relative):
                    self.assertNotIn(b"\r\n", data)

    # ── Rendu Jinja ──────────────────────────────────────────────────────────

    def test_05_rendered_files_have_no_leftover_jinja(self):
        """Contrôle limité aux fichiers issus d'un .jinja : ailleurs (JSX...), {{ }} est légitime.

        Seules les balises ouvrantes sont recherchées : `}}` apparaît légitimement dans du Python
        ou du JavaScript. Les syntaxes Django protégées par {% raw %} sont autorisées.
        """
        rendered = [rendered_path(f, self.EXPECTED)
                    for f in git_visible_template_files() if f.endswith(TEMPLATE_SUFFIX)]
        rendered = [f for f in rendered if f is not None]
        self.assertIn(ANSWERS_FILE, rendered)
        allowed = {k.format(package=self.pkg): v for k, v in ALLOWED_TEMPLATE_SYNTAX.items()}
        for relative in rendered:
            with self.subTest(fichier=relative):
                content = self.read(relative)
                for legit in allowed.get(relative, []):
                    content = content.replace(legit, "")
                for marker in ("{{", "{%", "{#"):
                    self.assertNotIn(marker, content)

    def test_05b_django_and_react_syntax_preserved(self):
        self.assertIn("{% static %}", self.read(f"backend/{self.pkg}/settings.py"))
        self.assertIn('{"console": {"class": "logging.StreamHandler"}}',
                      self.read(f"backend/{self.pkg}/settings.py"))
        self.assertIn("element={<ProtectedRoute />}", self.read("frontend/src/routes/AppRouter.jsx"))
        self.assertIn("{APP_NAME}", self.read("frontend/src/components/ui/Navbar.jsx"))

    # ── Validité des fichiers ────────────────────────────────────────────────

    def test_06_python_files_are_valid(self):
        python_files = [f for f in self.files if f.endswith(".py")]
        self.assertGreater(len(python_files), 10)
        for relative in python_files:
            with self.subTest(fichier=relative):
                ast.parse(self.read(relative), filename=relative)

    def test_06b_json_and_yaml_files_are_valid(self):
        json_files = [f for f in self.files if f.endswith(".json")]
        self.assertIn("frontend/package-lock.json", json_files)
        for relative in json_files:
            with self.subTest(fichier=relative):
                json.loads(self.read(relative))
        for relative in [f for f in self.files if f.endswith((".yml", ".yaml"))]:
            with self.subTest(fichier=relative):
                yaml.safe_load(self.read(relative))

    def test_06c_package_json_and_lock_are_consistent(self):
        package = json.loads(self.read("frontend/package.json"))
        lock = json.loads(self.read("frontend/package-lock.json"))
        self.assertEqual(package["name"], self.EXPECTED["project_name"])
        self.assertEqual(lock["name"], package["name"])
        self.assertEqual(lock["version"], package["version"])
        root = lock["packages"][""]
        self.assertEqual(root["name"], package["name"])
        self.assertEqual(root["version"], package["version"])
        self.assertEqual(root.get("dependencies"), package.get("dependencies"))
        self.assertEqual(root.get("devDependencies"), package.get("devDependencies"))

    # ── Personnalisation Django ──────────────────────────────────────────────

    def test_07_django_package_is_customized(self):
        pkg = self.pkg
        self.assertTrue((self.project / "backend" / pkg).is_dir())
        if pkg != "config":
            self.assertFalse((self.project / "backend" / "config").exists())
        module = f"'{pkg}.settings'"
        self.assertIn(f"os.environ.setdefault('DJANGO_SETTINGS_MODULE', {module})", self.read("backend/manage.py"))
        self.assertIn(f"os.environ.setdefault('DJANGO_SETTINGS_MODULE', {module})", self.read(f"backend/{pkg}/wsgi.py"))
        self.assertIn(f"os.environ.setdefault('DJANGO_SETTINGS_MODULE', {module})", self.read(f"backend/{pkg}/asgi.py"))
        settings = self.read(f"backend/{pkg}/settings.py")
        self.assertIn(f'ROOT_URLCONF = "{pkg}.urls"', settings)
        self.assertIn(f'WSGI_APPLICATION = "{pkg}.wsgi.application"', settings)
        self.assertIn(f"gunicorn {pkg}.wsgi ", self.read("backend/Procfile"))
        self.assertIn("settings.SETTINGS_MODULE", self.read("backend/core/tests.py"))
        if pkg != "config":
            for relative in self.files:
                if not relative.endswith((".png", ".svg")):
                    with self.subTest(fichier=relative):
                        self.assertNotRegex(self.read(relative), r"\bconfig\.(settings|urls|wsgi)\b")

    def test_07b_django_imports_and_check(self):
        """Le package s'importe (settings, urls, wsgi, asgi) et `manage.py check` passe."""
        self.require_backend_driver()
        backend = self.project / "backend"
        probe = (
            "import django, importlib; django.setup(); "
            f"[importlib.import_module('{self.pkg}.' + m) for m in ('urls', 'wsgi', 'asgi')]; "
            "from django.conf import settings as s; "
            "print(s.SETTINGS_MODULE, s.ROOT_URLCONF, s.WSGI_APPLICATION, s.DATABASES['default']['ENGINE'])"
        )
        env = {**backend_env(self.EXPECTED["database"]), "DJANGO_SETTINGS_MODULE": f"{self.pkg}.settings"}
        result = subprocess.run([BACKEND_PYTHON, "-c", probe], cwd=backend, env=env,
                                capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        engine = "django.db.backends.postgresql" if self.is_postgresql else "django.db.backends.sqlite3"
        self.assertEqual(result.stdout.split(),
                         [f"{self.pkg}.settings", f"{self.pkg}.urls", f"{self.pkg}.wsgi.application", engine])
        check = subprocess.run([BACKEND_PYTHON, "manage.py", "check"], cwd=backend,
                               env=backend_env(self.EXPECTED["database"]),
                               capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(check.returncode, 0, check.stderr)

    # ── Personnalisation React ───────────────────────────────────────────────

    def test_08_display_name_is_centralized(self):
        name = self.EXPECTED["app_display_name"]
        app_js = self.read("frontend/src/config/app.js")
        declaration = re.search(r"^export const APP_NAME = (.+)$", app_js, re.MULTILINE)
        self.assertIsNotNone(declaration)
        self.assertEqual(json.loads(declaration.group(1)), name)  # littéral JS valide (JSON)
        for jsx in ("frontend/src/components/ui/Navbar.jsx", "frontend/src/pages/HomePage.jsx"):
            content = self.read(jsx)
            self.assertIn("import { APP_NAME } from", content)
            self.assertIn("{APP_NAME}", content)

    def test_08b_html_title_is_escaped(self):
        page = self.read("frontend/index.html")
        assert_html_title(self, page, self.EXPECTED["app_display_name"])
        self.assertIn('<html lang="fr">', page)

    # ── Ports : Vite, proxy, CORS, exemples d'environnement, script ─────────

    def test_09_ports_are_consistent(self):
        django_port, react_port = self.EXPECTED["django_port"], self.EXPECTED["react_port"]
        vite = self.read("frontend/vite.config.js")
        self.assertIn(f"const DEFAULT_FRONTEND_PORT = {react_port}\n", vite)
        self.assertIn(f"const DEFAULT_API_PROXY_TARGET = 'http://127.0.0.1:{django_port}'\n", vite)
        self.assertIn("strictPort: true", vite)
        frontend_env = self.read("frontend/.env.example")
        self.assertIn(f"\nFRONTEND_PORT={react_port}\n", frontend_env)
        self.assertIn(f"\nAPI_PROXY_TARGET=http://127.0.0.1:{django_port}\n", frontend_env)
        backend_env_example = self.read("backend/.env.example")
        self.assertIn(f"\nCORS_ALLOWED_ORIGINS=http://localhost:{react_port}\n", backend_env_example)
        self.assertIn(f"\nDJANGO_PORT={django_port}\n", backend_env_example)
        self.assertIn(f'env_list("CORS_ALLOWED_ORIGINS", "http://localhost:{react_port}")',
                      self.read(f"backend/{self.pkg}/settings.py"))
        dev_script = self.read("scripts/dev.py")
        self.assertIn(f'DEFAULT_DJANGO_PORT = "{django_port}"', dev_script)
        self.assertIn(f'DEFAULT_FRONTEND_PORT = "{react_port}"', dev_script)

    def test_09b_dev_script_help_runs(self):
        result = subprocess.run([sys.executable, "scripts/dev.py", "--help"], cwd=self.project,
                                env=env_without_overrides(), capture_output=True, text=True, encoding="utf-8",
                                timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("backend", result.stdout)

    # ── Documentation et réponses ────────────────────────────────────────────

    def test_10_documentation_is_customized(self):
        readme, claude = self.read("README.md"), self.read("CLAUDE.md")
        self.assertTrue(readme.startswith(f"# {self.EXPECTED['app_display_name']}\n"))
        self.assertIn(f"cd {self.EXPECTED['project_name']}\n", readme)
        self.assertIn(f"gunicorn {self.pkg}.wsgi", readme)
        self.assertIn(f"{self.EXPECTED['project_name']}/\n", claude)
        self.assertIn(f"`{self.pkg}/settings.py`", claude)
        self.assertIn(f"localhost:{self.EXPECTED['react_port']}", self.read("frontend/README.md"))

    def test_10b_powershell_commands_do_not_use_double_ampersand(self):
        """Windows PowerShell 5.1 ne connaît pas `&&` (seul le Procfile, exécuté sous Linux, l'utilise)."""
        for relative in ("README.md", "CLAUDE.md", "frontend/README.md"):
            for line in self.read(relative).splitlines():
                if "&&" in line:
                    with self.subTest(fichier=relative, ligne=line):
                        self.assertTrue(line.startswith("web: "), "seule la ligne Procfile peut contenir &&")

    def test_11_existing_features_are_preserved(self):
        settings = self.read(f"backend/{self.pkg}/settings.py")
        for marker in ('"rest_framework"', '"rest_framework_simplejwt"', '"rest_framework_simplejwt.token_blacklist"',
                       '"corsheaders"',
                       'AUTH_USER_MODEL = "accounts.User"', '"ROTATE_REFRESH_TOKENS": True',
                       '"BLACKLIST_AFTER_ROTATION": True', 'SECRET_KEY = os.environ["SECRET_KEY"]',
                       '"auth_login": "10/minute"', '"NUM_PROXIES": int(os.getenv("DRF_NUM_PROXIES", "0"))'):
            self.assertIn(marker, settings)
        self.assertIn('@import "tailwindcss"', self.read("frontend/src/index.css"))
        self.assertIn("tailwindcss()", self.read("frontend/vite.config.js"))
        self.assertIn("<ProtectedRoute />", self.read("frontend/src/routes/AppRouter.jsx"))
        urls = self.read("backend/accounts/urls.py")
        for route in ("register/", "login/", "token/refresh/", "logout/", "me/"):
            self.assertIn(f'"{route}"', urls)
        package = json.loads(self.read("frontend/package.json"))
        for dependency in ("react", "react-router-dom", "axios", "tailwindcss", "@tailwindcss/vite"):
            self.assertIn(dependency, package["dependencies"])

    def test_12_answers_file_records_choices(self):
        answers = yaml.safe_load(self.read(ANSWERS_FILE))
        for key, value in self.EXPECTED.items():
            self.assertEqual(answers[key], value)
        self.assertIn("_commit", answers)
        self.assertEqual(answers["_src_path"], str(REPO_ROOT))  # chemin passé à Copier (URL Git en distribution)

    def test_12b_structure_lock_is_recorded(self):
        """Lot E2.4-B : verrou des paramètres structurants enregistré à la génération (jamais demandé)."""
        answers = yaml.safe_load(self.read(ANSWERS_FILE))
        expected = "|".join(self.EXPECTED[key] for key in ("project_name", "package_name", "database"))
        self.assertEqual(answers["structure_lock"], expected)

    # ── Base de données ──────────────────────────────────────────────────────

    def test_13_database_choice_is_applied(self):
        settings = self.read(f"backend/{self.pkg}/settings.py")
        requirements = self.read("backend/requirements.txt")
        env_example = self.read("backend/.env.example")
        active_psycopg = re.findall(r"^psycopg\S*", requirements, re.MULTILINE)
        if self.is_postgresql:
            self.assertIn("compose.yaml", self.files)
            self.assertEqual(active_psycopg, [f"psycopg[binary]=={PSYCOPG_VERSION}"])
            self.assertNotIn("django.db.backends.sqlite3", settings)
            for message in ("DATABASE_URL est obligatoire", "DATABASE_URL est invalide",
                            "doit désigner une base PostgreSQL", "doit indiquer le nom de la base"):
                self.assertIn(message, settings)
            self.assertIn("conn_health_checks=True", settings)
            self.assertIn("\nDATABASE_URL=postgresql://", env_example)
            self.assertIn("## Base de données PostgreSQL", self.read("README.md"))
            self.assertIn("### Diagnostic PostgreSQL", self.read("README.md"))
        else:
            self.assertNotIn("compose.yaml", self.files)
            self.assertNotIn("backend/core/tests_postgresql.py", self.files)
            self.assertEqual(active_psycopg, [], "aucune dépendance PostgreSQL active pour SQLite")
            self.assertIn(f"# psycopg[binary]=={PSYCOPG_VERSION}", requirements)
            self.assertIn(SQLITE_DATABASE_BLOCK, settings, "bloc SQLite du lot C inchangé")
            self.assertNotRegex(env_example, r"(?m)^(POSTGRES_\w+|DATABASE_URL)=")
            readme = self.read("README.md")
            self.assertNotIn("docker compose --env-file", readme, "aucune commande Docker pour un projet SQLite")
            self.assertNotIn("Docker", readme.split("## Prérequis")[1].split("---")[0], "Docker non requis")
            self.assertIn("## Base de données SQLite", readme)

    def test_13b_env_example_database_url_matches_postgres_variables(self):
        """DATABASE_URL (interpolée comme par python-dotenv) reprend exactement les POSTGRES_*."""
        if not self.is_postgresql:
            values = dotenv_values(self.project / "backend/.env.example")
            self.assertNotIn("DATABASE_URL", values)
            return
        values = dotenv_values(self.project / "backend/.env.example")
        self.assertEqual(values["POSTGRES_DB"], self.pkg)
        self.assertEqual(values["POSTGRES_USER"], self.pkg)
        self.assertEqual(values["POSTGRES_PORT"], "5432")
        config = dj_database_url.parse(values["DATABASE_URL"])
        self.assertEqual(config["ENGINE"], "django.db.backends.postgresql")
        self.assertEqual(config["NAME"], values["POSTGRES_DB"])
        self.assertEqual(config["USER"], values["POSTGRES_USER"])
        self.assertEqual(config["PASSWORD"], values["POSTGRES_PASSWORD"])
        self.assertEqual(config["HOST"], "127.0.0.1")
        self.assertEqual(str(config["PORT"]), values["POSTGRES_PORT"])

    def test_13c_compose_file(self):
        if not self.is_postgresql:
            self.assertFalse((self.project / "compose.yaml").exists())
            return
        text = self.read("compose.yaml")
        compose = yaml.safe_load(text)
        self.assertEqual(compose["name"], self.EXPECTED["project_name"])
        self.assertEqual(list(compose["services"]), ["db"], "aucun conteneur Django ni React")
        db = compose["services"]["db"]
        self.assertEqual(db["image"], POSTGRES_IMAGE)
        self.assertEqual(db["ports"], ["127.0.0.1:${POSTGRES_PORT:-5432}:5432"], "jamais 0.0.0.0")
        self.assertEqual(db["volumes"], ["pgdata:/var/lib/postgresql/data"])
        self.assertIn("pgdata", compose["volumes"])
        self.assertIn("pg_isready", " ".join(db["healthcheck"]["test"]))
        for key in ("interval", "timeout", "retries", "start_period"):
            self.assertIn(key, db["healthcheck"])
        for variable in ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD"):
            self.assertRegex(db["environment"][variable], rf"^\$\{{{variable}:\?")
        # Aucun mot de passe écrit dans compose.yaml ; toutes ses variables existent dans .env.example
        self.assertNotIn("dev-local-uniquement", text)
        env_values = dotenv_values(self.project / "backend/.env.example")
        for variable in set(re.findall(r"\$\{(\w+)", text)):
            self.assertIn(variable, env_values)

    # ── Initialisation de backend/.env : scripts/init_env.py (lot E1) ────────
    # Chaque test travaille dans un bac à sable : le projet généré partagé n'est jamais modifié.

    def sandbox(self, full_backend=False):
        tmp = tempfile.TemporaryDirectory(prefix="copier-init-env-")
        self.addCleanup(tmp.cleanup)
        return init_env_sandbox(self.project, Path(tmp.name) / "projet", full_backend)

    @property
    def expected_secrets(self):
        return ["SECRET_KEY", "POSTGRES_PASSWORD"] if self.is_postgresql else ["SECRET_KEY"]

    def test_14_init_env_first_run_creates_env(self):
        root = self.sandbox()
        result = run_init_env(root)
        self.assertEqual(result.returncode, 0, result.stderr)
        env_path = root / "backend" / ".env"
        self.assertTrue(env_path.is_file())
        self.assertEqual(sorted(p.name for p in (root / "backend").iterdir()), [".env", ".env.example"],
                         "aucun fichier temporaire ne doit rester")
        raw = env_path.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), "pas de BOM")
        self.assertNotIn(b"\r\n", raw)
        self.assertTrue(raw.endswith(b"\n"))
        self.assertIn(f"valeurs générées (non affichées) : {', '.join(self.expected_secrets)}.", result.stdout)

        # Seules les lignes des secrets diffèrent de l'exemple
        example_lines = (root / "backend" / ".env.example").read_text(encoding="utf-8").splitlines()
        env_lines = raw.decode("utf-8").splitlines()
        self.assertEqual(len(env_lines), len(example_lines))
        changed = [e.split("=", 1)[0] for e, n in zip(example_lines, env_lines) if e != n]
        self.assertEqual(changed, self.expected_secrets)

        values = active_env_values(env_path)
        key = values["SECRET_KEY"]
        self.assertRegex(key, r"^[A-Za-z0-9_-]{50,}$")
        self.assertNotEqual(key, EXAMPLE_SECRETS["SECRET_KEY"])
        self.assertFalse(key.startswith("django-insecure-"))
        self.assertGreaterEqual(len(set(key)), 5)  # critère du contrôle Django security.W009
        assert_not_leaked(self, key, result.stdout, result.stderr)

        if self.is_postgresql:
            password = values["POSTGRES_PASSWORD"]
            self.assertTrue(re.fullmatch(r"[A-Za-z0-9]{32}", password), "mot de passe : 32 lettres ou chiffres")
            assert_not_leaked(self, password, result.stdout, result.stderr)
            interpolated = dotenv_values(env_path)
            config = dj_database_url.parse(interpolated["DATABASE_URL"])
            self.assertTrue(config["PASSWORD"] == password, "DATABASE_URL doit reprendre POSTGRES_PASSWORD")
            self.assertEqual(config["USER"], interpolated["POSTGRES_USER"])
            self.assertEqual(config["NAME"], interpolated["POSTGRES_DB"])
            self.assertEqual(str(config["PORT"]), interpolated["POSTGRES_PORT"])
        else:
            self.assertNotRegex(raw.decode("utf-8"), r"(?m)^(POSTGRES_\w+|DATABASE_URL)=",
                                "SQLite : configuration simple, sans base externe")
            self.assertNotIn("PostgreSQL", result.stdout)

    def test_14b_init_env_second_run_changes_nothing(self):
        root = self.sandbox()
        self.assertEqual(run_init_env(root).returncode, 0)
        env_path = root / "backend" / ".env"
        before, mtime = env_path.read_bytes(), env_path.stat().st_mtime_ns
        result = run_init_env(root)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("existe déjà : aucun changement", result.stdout)
        self.assertNotIn("ATTENTION", result.stdout)
        self.assertEqual(env_path.read_bytes(), before, "le .env existant ne doit pas changer")
        self.assertEqual(env_path.stat().st_mtime_ns, mtime, "le .env existant ne doit pas être réécrit")
        for name, value in active_env_values(env_path).items():
            if name in EXAMPLE_SECRETS:
                assert_not_leaked(self, value, result.stdout, result.stderr)

    def test_14c_existing_user_env_is_preserved(self):
        """Un .env écrit par l'utilisateur (même incomplet) est conservé octet pour octet."""
        root = self.sandbox()
        env_path = root / "backend" / ".env"
        user_content = b"# reglages perso\r\nSECRET_KEY=cle-personnelle-de-l-utilisateur-0123456789\r\nAUTRE=1\r\n"
        env_path.write_bytes(user_content)
        result = run_init_env(root)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(env_path.read_bytes(), user_content)
        assert_not_leaked(self, "cle-personnelle-de-l-utilisateur-0123456789", result.stdout, result.stderr)
        # E2.5 : variables du modèle absentes signalées par leur nom, sans écriture (fichier inchangé ci-dessus)
        self.assertIn("Variables du modèle absentes de backend/.env : DEBUG, ALLOWED_HOSTS", result.stdout)
        self.assertIn("--add-missing", result.stdout)
        if self.is_postgresql:  # POSTGRES_PASSWORD absent alors que l'exemple le définit
            self.assertIn("ATTENTION : POSTGRES_PASSWORD absent, vide ou à la valeur d'exemple", result.stdout)
        else:
            self.assertNotIn("ATTENTION", result.stdout)

    def test_14d_existing_env_with_example_secrets_is_reported(self):
        """Copie manuelle de l'exemple : signalée (noms seulement), jamais modifiée."""
        root = self.sandbox()
        env_path = root / "backend" / ".env"
        shutil.copy2(root / "backend" / ".env.example", env_path)
        before = env_path.read_bytes()
        result = run_init_env(root)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(env_path.read_bytes(), before)
        self.assertIn(f"ATTENTION : {', '.join(self.expected_secrets)} absent, vide ou à la valeur d'exemple",
                      result.stdout)
        for value in EXAMPLE_SECRETS.values():
            self.assertNotIn(value, result.stdout + result.stderr, "aucune valeur affichée, même d'exemple")

    def test_14e_secrets_are_unique_and_never_printed(self):
        runs = []
        for _ in range(2):
            root = self.sandbox()
            result = run_init_env(root)
            self.assertEqual(result.returncode, 0, result.stderr)
            runs.append((active_env_values(root / "backend" / ".env"), result.stdout + result.stderr))
        for name in self.expected_secrets:
            first, second = runs[0][0][name], runs[1][0][name]
            self.assertFalse(first == second, f"{name} doit être différent à chaque initialisation")
            for _, output in runs:
                assert_not_leaked(self, first, output)
                assert_not_leaked(self, second, output)

    def test_14f_env_is_ignored_by_generated_gitignore(self):
        if shutil.which("git") is None:
            self.skipTest("git introuvable")
        root = self.sandbox()
        shutil.copy2(self.project / ".gitignore", root)
        subprocess.run(["git", "init", "-q"], cwd=root, check=True, timeout=60)
        result = run_init_env(root)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("ATTENTION", result.stdout, "backend/.env doit être ignoré : aucun avertissement")
        ignored = subprocess.run(["git", "check-ignore", "-q", "backend/.env"], cwd=root, timeout=60)
        self.assertEqual(ignored.returncode, 0, "backend/.env doit être ignoré par le .gitignore généré")
        status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=root,
                                capture_output=True, text=True, timeout=60).stdout
        self.assertNotIn("backend/.env\n", status + "\n")
        self.assertIn("backend/.env.example", status)
        self.assertNotIn(".tmp", status, "aucun fichier temporaire visible par Git")

    def test_14g_warns_when_env_would_be_versioned(self):
        if shutil.which("git") is None:
            self.skipTest("git introuvable")
        root = self.sandbox()
        (root / ".gitignore").write_text("node_modules/\n", encoding="utf-8")  # .env non couvert
        subprocess.run(["git", "init", "-q"], cwd=root, check=True, timeout=60)
        result = run_init_env(root)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ATTENTION : backend/.env n'est pas ignoré par Git", result.stdout)

    @unittest.skipUnless(os.name == "posix", "droits POSIX (0600) : non applicable sous Windows (ACL du profil)")
    def test_14h_env_permissions_are_private(self):
        root = self.sandbox()
        self.assertEqual(run_init_env(root).returncode, 0)
        self.assertEqual((root / "backend" / ".env").stat().st_mode & 0o777, 0o600)

    def test_14i_invalid_example_writes_nothing(self):
        cases = {
            "exemple absent": None,
            "SECRET_KEY absente": "DEBUG=True\n# SECRET_KEY=commentee\n",
            "SECRET_KEY en double": "SECRET_KEY=a\nSECRET_KEY=b\n",
        }
        for label, content in cases.items():
            with self.subTest(cas=label):
                root = self.sandbox()
                example = root / "backend" / ".env.example"
                if content is None:
                    example.unlink()
                else:
                    example.write_text(content, encoding="utf-8")
                result = run_init_env(root)
                self.assertEqual(result.returncode, 1)
                self.assertIn("Erreur :", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertFalse((root / "backend" / ".env").exists(), "aucun fichier ne doit être créé")
                self.assertEqual([p.name for p in (root / "backend").iterdir() if p.name != ".env.example"], [])

    def test_14j_example_with_bom_and_crlf_is_supported(self):
        """Exemple réenregistré sous Windows (Bloc-notes, PowerShell 5.1) : BOM et CRLF."""
        root = self.sandbox()
        example = root / "backend" / ".env.example"
        text = example.read_text(encoding="utf-8")
        example.write_bytes(b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode("utf-8"))
        result = run_init_env(root)
        self.assertEqual(result.returncode, 0, result.stderr)
        raw = (root / "backend" / ".env").read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\r\n", raw)
        self.assertEqual(sorted(active_env_values(root / "backend" / ".env")),
                         sorted(active_env_values(self.project / "backend" / ".env.example")))

    def test_14k_failed_write_leaves_no_file_and_never_deletes_existing(self):
        """Erreur pendant l'écriture : ni .env incomplet ni fichier temporaire ; un .env existant reste intact."""
        root = self.sandbox()
        module = load_init_env_module(root / INIT_ENV)
        target = root / "backend" / ".env"
        backend_files = lambda: sorted(p.name for p in (root / "backend").iterdir())  # noqa: E731

        # 1. Échec avant publication (disque plein, antivirus...) : rien n'est créé
        with mock.patch.object(module.os, "fsync", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(OSError):
                module.write_new_file(target, "SECRET_KEY=x\n")
        self.assertEqual(backend_files(), [".env.example"])

        # 2. Repli sans lien physique, échec pendant l'écriture : seul le fichier créé ici est retiré
        fsync_calls = {"n": 0}

        def fsync_fails_second_time(fd):
            fsync_calls["n"] += 1
            if fsync_calls["n"] == 2:
                raise OSError(28, "No space left on device")

        with mock.patch.object(module.os, "link", side_effect=OSError(1, "Operation not permitted")), \
                mock.patch.object(module.os, "fsync", side_effect=fsync_fails_second_time):
            with self.assertRaises(OSError):
                module.write_new_file(target, "SECRET_KEY=x\n")
        self.assertEqual(backend_files(), [".env.example"])

        # 3. Fichier existant (créé entre-temps par l'utilisateur) : jamais remplacé ni supprimé,
        #    avec ou sans lien physique, même si l'écriture échoue
        target.write_bytes(b"SECRET_KEY=donnees-utilisateur\n")
        self.assertFalse(module.write_new_file(target, "SECRET_KEY=x\n"))
        with mock.patch.object(module.os, "link", side_effect=OSError(1, "Operation not permitted")):
            self.assertFalse(module.write_new_file(target, "SECRET_KEY=x\n"))
        with mock.patch.object(module.os, "fsync", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(OSError):
                module.write_new_file(target, "SECRET_KEY=x\n")
        self.assertEqual(target.read_bytes(), b"SECRET_KEY=donnees-utilisateur\n")
        self.assertEqual(backend_files(), [".env", ".env.example"])

        # 4. Par le script : une erreur d'écriture est signalée sans trace ni fichier
        target.unlink()
        with mock.patch.object(module.os, "fsync", side_effect=OSError(28, "No space left on device")), \
                mock.patch("sys.stderr") as stderr, mock.patch("sys.argv", [INIT_ENV]):
            self.assertEqual(module.main(), 1)
        message = "".join(call.args[0] for call in stderr.write.call_args_list)
        self.assertIn("écriture de backend/.env impossible", message)
        self.assertEqual(backend_files(), [".env.example"])

    def test_14l_django_reads_generated_env(self):
        """Django démarre avec le seul backend/.env produit (aucune variable injectée par le test)."""
        self.require_backend_driver()
        root = self.sandbox(full_backend=True)
        self.assertEqual(run_init_env(root).returncode, 0)
        values = active_env_values(root / "backend" / ".env")
        probe = ("import hashlib; from django.conf import settings as s; d = s.DATABASES['default']; "
                 "h = lambda v: hashlib.sha256(str(v).encode()).hexdigest(); "
                 "print('PROBE', h(s.SECRET_KEY), d['ENGINE'], h(d.get('PASSWORD', '')), "
                 "str(d.get('PORT', '')) or '-', sep='|')")
        result = subprocess.run([BACKEND_PYTHON, "manage.py", "shell", "-c", probe], cwd=root / "backend",
                                env=env_without_overrides(), capture_output=True, text=True, encoding="utf-8",
                                timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        line = next(l for l in result.stdout.splitlines() if l.startswith("PROBE|"))
        key_hash, engine, password_hash, port = line.split("|")[1:]
        self.assertEqual(key_hash, sha256(values["SECRET_KEY"]), "Django doit lire la SECRET_KEY générée")
        if self.is_postgresql:
            self.assertEqual(engine, "django.db.backends.postgresql")
            self.assertEqual(password_hash, sha256(values["POSTGRES_PASSWORD"]))
            self.assertEqual(port, "5432")
        else:
            self.assertEqual(engine, "django.db.backends.sqlite3")
        check = subprocess.run([BACKEND_PYTHON, "manage.py", "check"], cwd=root / "backend",
                               env=env_without_overrides(), capture_output=True, text=True, encoding="utf-8",
                               timeout=120)
        self.assertEqual(check.returncode, 0, check.stderr)
        for name in self.expected_secrets:
            assert_not_leaked(self, values[name], result.stdout, result.stderr, check.stdout, check.stderr)

    def test_14m_limited_console_encoding_does_not_crash(self):
        """Console sans accents (ASCII strict) : messages dégradés, jamais de plantage."""
        root = self.sandbox()
        result = run_init_env(root, env=env_without_overrides(PYTHONIOENCODING="ascii", PYTHONUTF8="0"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertTrue((root / "backend" / ".env").is_file())

    @unittest.skipUnless(os.name == "nt" and shutil.which("powershell"), "Windows PowerShell 5.1 : Windows uniquement")
    def test_14n_runs_from_windows_powershell(self):
        """Commande du README lancée par powershell.exe (5.1), deux fois : création puis conservation."""
        root = self.sandbox()
        python = sys.executable.replace("'", "''")
        command = (f"& '{python}' scripts/init_env.py; if ($LASTEXITCODE -ne 0) {{ exit $LASTEXITCODE }}; "
                   f"& '{python}' scripts/init_env.py; exit $LASTEXITCODE")
        result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
                                cwd=root, env=env_without_overrides(), capture_output=True, timeout=180)
        output = result.stdout.decode("utf-8", "replace") + result.stderr.decode("utf-8", "replace")
        self.assertEqual(result.returncode, 0, output)
        self.assertNotIn("Traceback", output)
        self.assertTrue((root / "backend" / ".env").is_file())
        values = active_env_values(root / "backend" / ".env")
        for name in self.expected_secrets:
            assert_not_leaked(self, values[name], output)

    def test_14o_documentation_describes_init_env(self):
        readme = self.read("README.md")
        self.assertIn("\npython scripts/init_env.py\n", readme)
        self.assertIn("copy backend\\.env.example backend\\.env", readme, "méthode manuelle conservée")
        self.assertNotIn("get_random_secret_key", readme)
        self.assertIn("scripts/init_env.py", self.read("CLAUDE.md"))
        self.assertIn("python scripts/init_env.py", self.read("backend/.env.example"))
        self.assertIn("python scripts/init_env.py", self.read("scripts/dev.py"))
        if self.is_postgresql:
            self.assertIn("`POSTGRES_PASSWORD` (repris par `DATABASE_URL`)", readme)
        else:
            self.assertNotIn("POSTGRES_PASSWORD", readme)
        result = subprocess.run([sys.executable, INIT_ENV, "--help"], cwd=self.project,
                                env=env_without_overrides(PYTHONIOENCODING="utf-8"),
                                capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("jamais", result.stdout)
        self.assertFalse((self.project / "backend" / ".env").exists(), "--help ne crée rien")


class DefaultProjectTests(GenerationChecks, unittest.TestCase):
    """Projet C : valeurs par défaut (aucune réponse fournie), SQLite."""


class ProjectATests(GenerationChecks, unittest.TestCase):
    """Projet A : SQLite, ports 8100/5180."""
    DATA = EXPECTED = PROJECT_A


class ProjectBTests(GenerationChecks, unittest.TestCase):
    """Projet B : PostgreSQL, ports 8200/5190."""
    DATA = EXPECTED = PROJECT_B


class SpecialCharactersProjectTests(GenerationChecks, unittest.TestCase):
    """Nom affiché avec apostrophe, guillemets, &, <, >, | et accent."""
    DATA = EXPECTED = PROJECT_SPECIAL_CHARS

    def test_markdown_table_pipe_is_escaped(self):
        self.assertIn("| Nom affiché | L'outil \"Stock\" & <Co> \\| été |", self.read("README.md"))


class ProjectsAreIndependentTests(unittest.TestCase):
    """Deux projets générés ne partagent aucune valeur propre à l'autre."""

    def test_a_and_b_do_not_share_specific_values(self):
        with tempfile.TemporaryDirectory(prefix="copier-gen-test-") as tmp:
            a, b = Path(tmp) / "a", Path(tmp) / "b"
            generate(a, PROJECT_A)
            generate(b, PROJECT_B)
            for project, other in ((a, PROJECT_B), (b, PROJECT_A)):
                for path in project.rglob("*"):
                    if path.is_file() and path.suffix not in (".png", ".svg"):
                        text = path.read_text(encoding="utf-8")
                        for value in (other["project_name"], other["package_name"], other["app_display_name"],
                                      f":{other['django_port']}", f":{other['react_port']}"):
                            with self.subTest(projet=project.name, fichier=path.name, valeur=value):
                                self.assertNotIn(value, text)


class ValidatorTests(unittest.TestCase):
    """Les réponses invalides sont refusées avant toute génération."""

    INVALID = [
        {"project_name": "Mon Projet"}, {"project_name": "1projet"}, {"project_name": "projet-"},
        {"project_name": "projet--x"}, {"project_name": "a"}, {"project_name": "x" * 51},
        {"project_name": "con"}, {"project_name": "node_modules"}, {"project_name": "projet_x"},
        {"package_name": "1abc"}, {"package_name": "Gestion"}, {"package_name": "gestion-stock"},
        {"package_name": "class"}, {"package_name": "accounts"}, {"package_name": "core"},
        {"package_name": "django"}, {"package_name": "rest_framework"}, {"package_name": "email"},
        {"package_name": "json"}, {"package_name": "x" * 51},
        {"app_display_name": ""}, {"app_display_name": "   "}, {"app_display_name": " Espace"},
        {"app_display_name": "x" * 61}, {"app_display_name": "Nom\tTab"},
        {"django_port": 80}, {"django_port": 70000}, {"react_port": 1023},
        {"django_port": 8100, "react_port": 8100},
        {"database": "mysql"}, {"database": "SQLite"}, {"database": "postgres"}, {"database": ""},
    ]

    def test_invalid_answers_are_rejected(self):
        for data in self.INVALID:
            with self.subTest(reponses=data), tempfile.TemporaryDirectory(prefix="copier-gen-test-") as tmp:
                destination = Path(tmp) / "projet"
                with self.assertRaises(ValueError):
                    generate(destination, data)
                self.assertFalse(destination.exists() and any(destination.iterdir()),
                                 "aucun fichier ne doit être généré")

    def test_project_name_reserved_as_package_is_rejected_by_default(self):
        """Un nom de projet dont le package dérivé est réservé échoue (ex. « core »)."""
        with tempfile.TemporaryDirectory(prefix="copier-gen-test-") as tmp:
            with self.assertRaises(ValueError):
                generate(Path(tmp) / "projet", {"project_name": "core"})

    def test_config_package_name_remains_accepted(self):
        with tempfile.TemporaryDirectory(prefix="copier-gen-test-") as tmp:
            generate(Path(tmp) / "projet", {"package_name": "config"})
            self.assertTrue((Path(tmp) / "projet" / "backend" / "config" / "settings.py").is_file())

    def test_database_default_is_sqlite(self):
        with tempfile.TemporaryDirectory(prefix="copier-gen-test-") as tmp:
            generate(Path(tmp) / "projet")
            answers = yaml.safe_load((Path(tmp) / "projet" / ANSWERS_FILE).read_text(encoding="utf-8"))
            self.assertEqual(answers["database"], "sqlite")


# ── Fins de ligne : génération, clone et copier update (lot E2.1) ────────────

class LineEndingChecks:
    """Le .gitattributes généré neutralise core.autocrlf : aucun CRLF, aucune modification artificielle.

    Chaque classe crée un dépôt de modèle jetable (tags fictifs v1.0.0 et v1.1.0) ; Copier et Git
    sont lancés en sous-processus avec core.autocrlf imposé par variables d'environnement.
    """

    DATA = None
    EXPECTED = DEFAULT_PROJECT

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="copier-eol-test-")
        cls.root = Path(cls._tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def setUp(self):
        if not hasattr(type(self), "template_repo"):
            type(self).template_repo = build_template_repo(self, self.root / "modele")

    def generated_project(self, name, autocrlf):
        """Projet généré en v1.0.0 puis versionné (premier commit), comme le ferait l'utilisateur."""
        env = git_env(autocrlf)
        project = self.root / name
        result = subprocess.run(COPIER_CLI + ["copy", "--defaults", "--quiet", "--vcs-ref", "v1.0.0",
                                              *copier_data_args(self.DATA), str(self.template_repo), str(project)],
                                env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=600)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        run_git(self, ["init", "-q"], project, env)
        run_git(self, ["add", "-A"], project, env)
        run_git(self, ["commit", "-q", "-m", "génération v1.0.0"], project, env)
        return project, env

    def assert_index_and_worktree_are_lf(self, project, env):
        """Index et copie de travail : LF pour tout fichier texte ; seul hero.png est binaire."""
        for line in run_git(self, ["ls-files", "--eol"], project, env).stdout.splitlines():
            info, path = line.split("\t", 1)
            index_eol, worktree_eol = info.split()[:2]
            with self.subTest(fichier=path):
                if path.endswith(".png"):
                    self.assertEqual((index_eol, worktree_eol), ("i/-text", "w/-text"))
                else:
                    self.assertIn(index_eol, ("i/lf", "i/none"))
                    self.assertIn(worktree_eol, ("w/lf", "w/none"))
        self.assertEqual(text_files_with_crlf(project), [])

    def check_checkout(self, autocrlf):
        project, env = self.generated_project(f"checkout-{autocrlf}", autocrlf)
        self.assertEqual(run_git(self, ["status", "--porcelain"], project, env).stdout, "")
        self.assert_index_and_worktree_are_lf(project, env)
        attributes = run_git(self, ["check-attr", "text", "eol", "--", "frontend/src/App.jsx",
                                    "frontend/src/assets/hero.png"], project, env).stdout
        self.assertIn("frontend/src/App.jsx: eol: lf", attributes)
        self.assertIn("frontend/src/assets/hero.png: text: unset", attributes)
        # Nouveau clone (autre poste, même réglage) : fichiers LF, aucune modification signalée
        clone = self.root / f"clone-{autocrlf}"
        run_git(self, ["clone", "-q", str(project), str(clone)], self.root, env)
        self.assertEqual(text_files_with_crlf(clone), [])
        self.assertEqual(run_git(self, ["status", "--porcelain"], clone, env).stdout, "")

    def check_update(self, autocrlf):
        project, env = self.generated_project(f"update-{autocrlf}", autocrlf)
        # Personnalisations React, Django et configuration, validées par l'utilisateur
        customizations = {
            "frontend/src/App.jsx": "// Personnalisation utilisateur (React)\n",
            "backend/accounts/admin.py": "# Personnalisation utilisateur (Django)\n",
            "frontend/vite.config.js": "// Personnalisation utilisateur (configuration)\n",
        }
        for relative, line in customizations.items():
            path = project / relative
            path.write_bytes(line.encode("utf-8") + path.read_bytes())
        run_git(self, ["commit", "-q", "-am", "personnalisations"], project, env)

        result = subprocess.run(COPIER_CLI + ["update", "--defaults", "--skip-answered", "--quiet"],
                                cwd=project, env=env, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=600)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])

        # Seuls les fichiers réellement modifiés par la v1.1.0 changent
        status = run_git(self, ["status", "--porcelain"], project, env).stdout
        self.assertEqual(porcelain_paths(status), [ANSWERS_FILE, "README.md", "backend/core/views.py"],
                         "modification artificielle détectée")
        numstat = {line.split("\t")[2]: tuple(line.split("\t")[:2])
                   for line in run_git(self, ["diff", "--numstat"], project, env).stdout.splitlines()}
        self.assertEqual(numstat[ANSWERS_FILE], ("1", "1"), "seul _commit change")
        self.assertEqual(numstat["backend/core/views.py"], ("2", "0"))
        self.assertEqual(numstat["README.md"][1], "0", "aucune ligne du README supprimée")
        self.assertIn(TEMPLATE_V11_README_LINE, self.read(project, "README.md"))
        self.assertIn("_commit: v1.1.0", self.read(project, ANSWERS_FILE))
        self.assertEqual(run_git(self, ["diff", "--check"], project, env, check=False).returncode, 0,
                         "ni marqueur de conflit ni espace parasite")
        for relative, line in customizations.items():
            self.assertTrue(self.read(project, relative).startswith(line), f"{relative} : personnalisation perdue")
        self.assertEqual(text_files_with_crlf(project), [])
        self.assertEqual(sorted(p.name for p in project.rglob("*.rej")), [], "aucun fichier .rej")

    @staticmethod
    def read(project, relative):
        return (project / relative).read_text(encoding="utf-8")

    def test_checkout_autocrlf_true(self):
        self.check_checkout("true")

    def test_checkout_autocrlf_false(self):
        self.check_checkout("false")

    def test_update_autocrlf_true(self):
        self.check_update("true")

    def test_update_autocrlf_false(self):
        self.check_update("false")


class SqliteLineEndingTests(LineEndingChecks, unittest.TestCase):
    """SQLite (valeurs par défaut)."""


class PostgresqlLineEndingTests(LineEndingChecks, unittest.TestCase):
    """PostgreSQL (projet B) : compose.yaml et tests_postgresql.py compris."""
    DATA = EXPECTED = PROJECT_B


class GitattributesControlTests(LineEndingChecks, unittest.TestCase):
    """Témoin : SANS template/.gitattributes, core.autocrlf=true produit bien des CRLF.

    Prouve que les tests ci-dessus détecteraient la suppression ou l'affaiblissement des règles.
    """

    def setUp(self):
        if not hasattr(type(self), "template_repo"):
            type(self).template_repo = build_template_repo(self, self.root / "modele", with_gitattributes=False)

    test_checkout_autocrlf_true = test_checkout_autocrlf_false = None
    test_update_autocrlf_true = test_update_autocrlf_false = None

    def test_without_gitattributes_autocrlf_true_creates_crlf(self):
        project, env = self.generated_project("temoin", "true")
        self.assertFalse((project / ".gitattributes").exists())
        clone = self.root / "temoin-clone"
        run_git(self, ["clone", "-q", str(project), str(clone)], self.root, env)
        self.assertNotEqual(text_files_with_crlf(clone), [], "le témoin doit reproduire le problème")


# ── Tests complets : installation, migrations, suites existantes ─────────────

def free_local_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class FullSuiteMixin(GeneratedProjectMixin):

    def run_checked(self, command, cwd, env=None, timeout=900):
        result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=timeout)
        self.assertEqual(result.returncode, 0,
                         f"{' '.join(map(str, command))} a échoué :\n{result.stdout[-3000:]}\n{result.stderr[-3000:]}")
        return result

    def run_backend_suite(self, env):
        backend = self.project / "backend"
        self.run_checked([BACKEND_PYTHON, "manage.py", "check"], backend, env)
        self.run_checked([BACKEND_PYTHON, "manage.py", "migrate", "--noinput"], backend, env)
        self.run_checked([BACKEND_PYTHON, "manage.py", "makemigrations", "--check", "--dry-run"], backend, env)
        result = self.run_checked([BACKEND_PYTHON, "manage.py", "test", "--noinput"], backend, env, timeout=1800)
        self.assertRegex(result.stderr, r"Ran \d+ tests")
        return result

    def require_docker(self):
        docker = shutil.which("docker")
        if docker is None:
            self.skipTest("Docker indisponible : connexion, migrations et tests Django sur PostgreSQL réel NON exécutés")
        if subprocess.run([docker, "info"], capture_output=True, timeout=60).returncode != 0:
            self.skipTest("Démon Docker arrêté : tests PostgreSQL réels NON exécutés")
        return docker

    def start_temporary_postgres(self):
        """PostgreSQL réel via le compose.yaml généré, dans un projet Compose jetable.

        Identifiants aléatoires, port libre, nom de projet unique : aucune ressource existante
        n'est touchée ; conteneur et volume temporaires sont supprimés à la fin (down -v).
        """
        docker = self.require_docker()
        port, password = free_local_port(), secrets.token_hex(16)
        env_file = Path(self._tmp.name) / "postgres-test.env"
        env_file.write_text(f"POSTGRES_DB={self.pkg}\nPOSTGRES_USER={self.pkg}\n"
                            f"POSTGRES_PASSWORD={password}\nPOSTGRES_PORT={port}\n", encoding="utf-8")
        compose = [docker, "compose", "-p", f"copier-test-{secrets.token_hex(4)}",
                   "--env-file", str(env_file), "-f", str(self.project / "compose.yaml")]
        self.addCleanup(subprocess.run, compose + ["down", "-v", "--remove-orphans"],
                        cwd=self.project, capture_output=True, timeout=300)
        self.run_checked(compose + ["up", "-d", "--wait"], self.project, timeout=600)  # --wait : healthcheck OK
        state = self.run_checked(compose + ["ps", "--format", "json"], self.project).stdout
        self.assertIn('"Health":"healthy"', state.replace(" ", ""))
        return f"postgresql://{self.pkg}:{password}@127.0.0.1:{port}/{self.pkg}"

    def test_backend_migrations_and_tests(self):
        if not self.is_postgresql:
            self.run_backend_suite(backend_env())
            return
        self.require_backend_driver()
        database_url = self.start_temporary_postgres()
        env = backend_env("postgresql", database_url)
        probe = ("from django.db import connection; connection.ensure_connection(); "
                 "c = connection.cursor(); c.execute('SELECT version()'); print(c.fetchone()[0])")
        version = self.run_checked([BACKEND_PYTHON, "manage.py", "shell", "-c", probe],
                                   self.project / "backend", env).stdout
        self.assertIn("PostgreSQL 17", version)
        self.run_backend_suite(env)

    def test_init_env_then_migrate(self):
        """Lot E1 de bout en bout : init_env.py, puis base et Django avec le seul backend/.env.

        PostgreSQL : Docker Compose (--env-file backend/.env) et Django doivent utiliser le même port
        et les mêmes identifiants, y compris quand POSTGRES_PORT est remplacé par une variable
        d'environnement temporaire (port libre, pour ne gêner aucun autre projet).
        """
        tmp = tempfile.TemporaryDirectory(prefix="copier-init-env-")
        self.addCleanup(tmp.cleanup)
        root = init_env_sandbox(self.project, Path(tmp.name) / "projet", full_backend=True)
        backend = root / "backend"
        self.run_checked([sys.executable, INIT_ENV], root, env_without_overrides())
        values = active_env_values(backend / ".env")

        if not self.is_postgresql:
            env = env_without_overrides()
            self.run_checked([BACKEND_PYTHON, "manage.py", "migrate", "--noinput"], backend, env)
            self.assertTrue((backend / "db.sqlite3").is_file(), "SQLite : base créée dans backend/")
            return

        self.require_backend_driver()
        docker = self.require_docker()
        port = free_local_port()
        env = env_without_overrides(POSTGRES_PORT=str(port))  # variable temporaire, prioritaire sur le .env
        compose = [docker, "compose", "-p", f"copier-test-{secrets.token_hex(4)}",
                   "--env-file", str(backend / ".env"), "-f", str(root / "compose.yaml")]

        # Configuration effective vue par Docker Compose (sortie jamais reproduite : elle contient le mot de passe)
        config = subprocess.run(compose + ["config", "--format", "json"], cwd=root, env=env,
                                capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(config.returncode, 0, "docker compose config a échoué")
        db = json.loads(config.stdout)["services"]["db"]
        compose_env = db["environment"]
        self.assertEqual([(p["host_ip"], str(p["published"])) for p in db["ports"]], [("127.0.0.1", str(port))])

        # Configuration effective vue par Django (empreintes seulement)
        probe = ("import hashlib; from django.conf import settings as s; d = s.DATABASES['default']; "
                 "print('PROBE', d['HOST'], d['PORT'], d['NAME'], d['USER'], "
                 "hashlib.sha256(d['PASSWORD'].encode()).hexdigest(), sep='|')")
        result = self.run_checked([BACKEND_PYTHON, "manage.py", "shell", "-c", probe], backend, env)
        line = next(l for l in result.stdout.splitlines() if l.startswith("PROBE|"))
        host, django_port, name, user, password_hash = line.split("|")[1:]
        self.assertEqual((host, django_port), ("127.0.0.1", str(port)), "Django et Compose : même port")
        self.assertEqual(name, compose_env["POSTGRES_DB"])
        self.assertEqual(user, compose_env["POSTGRES_USER"])
        self.assertEqual(password_hash, sha256(compose_env["POSTGRES_PASSWORD"]), "même mot de passe")
        self.assertEqual(password_hash, sha256(values["POSTGRES_PASSWORD"]), "mot de passe généré utilisé")

        # Base réelle : démarrage, connexion avec ces identifiants, migrations
        self.addCleanup(subprocess.run, compose + ["down", "-v", "--remove-orphans"],
                        cwd=root, env=env, capture_output=True, timeout=300)
        self.run_checked(compose + ["up", "-d", "--wait"], root, env, timeout=600)
        state = self.run_checked(compose + ["ps", "--format", "json"], root, env).stdout
        self.assertIn('"Health":"healthy"', state.replace(" ", ""))
        probe = ("from django.db import connection; c = connection.cursor(); "
                 "c.execute('SELECT current_user, current_database()'); print('PROBE', *c.fetchone(), sep='|')")
        result = self.run_checked([BACKEND_PYTHON, "manage.py", "shell", "-c", probe], backend, env)
        line = next(l for l in result.stdout.splitlines() if l.startswith("PROBE|"))
        self.assertEqual(line.split("|")[1:], [values["POSTGRES_USER"], values["POSTGRES_DB"]])
        self.run_checked([BACKEND_PYTHON, "manage.py", "migrate", "--noinput"], backend, env)
        self.run_checked([BACKEND_PYTHON, "manage.py", "makemigrations", "--check", "--dry-run"], backend, env)

    def test_backend_settings_tests_without_database(self):
        """PostgreSQL : tests de réglages (SimpleTestCase) exécutables sans serveur de base."""
        if not self.is_postgresql:
            self.skipTest("non applicable : projet SQLite (suite complète exécutée ailleurs)")
        self.require_backend_driver()
        result = self.run_checked([BACKEND_PYTHON, "manage.py", "test", "--noinput", *DATABASE_FREE_TESTS],
                                  self.project / "backend", backend_env("postgresql"))
        self.assertRegex(result.stderr, r"Ran \d+ tests")

    def test_frontend_install_tests_lint_build(self):
        npm = shutil.which("npm")
        if npm is None:
            self.skipTest("npm introuvable")
        frontend = self.project / "frontend"
        self.run_checked([npm, "ci", "--no-audit", "--no-fund"], frontend)
        self.run_checked([npm, "test"], frontend)
        self.run_checked([npm, "run", "lint"], frontend)
        build = self.run_checked([npm, "run", "build"], frontend)
        built = (frontend / "dist" / "index.html").read_text(encoding="utf-8")
        assert_html_title(self, built, self.EXPECTED["app_display_name"])
        self.assertIn("built in", build.stdout)


FULL = unittest.skipUnless(os.getenv("GENERATOR_FULL") == "1", "tests complets désactivés (GENERATOR_FULL=1)")


@FULL
class DefaultProjectFullSuite(FullSuiteMixin, unittest.TestCase):
    pass


@FULL
class ProjectAFullSuite(FullSuiteMixin, unittest.TestCase):
    DATA = EXPECTED = PROJECT_A


@FULL
class ProjectBFullSuite(FullSuiteMixin, unittest.TestCase):
    DATA = EXPECTED = PROJECT_B


if __name__ == "__main__":
    unittest.main()
