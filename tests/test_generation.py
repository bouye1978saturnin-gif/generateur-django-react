"""Tests du générateur Copier.

Chaque classe génère un projet dans un dossier temporaire indépendant (hors du dépôt),
puis vérifie le résultat. Le dépôt n'est jamais modifié.

    python -m unittest discover -s tests -v                            # tests rapides
    $env:GENERATOR_FULL="1"; python -m unittest discover -s tests -v   # + npm ci, migrations, tests Django/React, lint, build

Dépendances : copier (requirements-dev.txt), git, Django (backend/requirements.txt) pour les
vérifications d'import, et Node.js/npm pour les tests complets.
"""

import ast
import html
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest
import warnings
from pathlib import Path

import yaml
from copier import run_copy

REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = REPO_ROOT / "template"
TEMPLATE_SUFFIX = ".jinja"
ANSWERS_FILE = ".copier-answers.yml"

# Valeurs par défaut de copier.yml (aucune réponse fournie)
DEFAULT_PROJECT = {
    "project_name": "mon-projet",
    "app_display_name": "Mon Projet",
    "package_name": "mon_projet",
    "django_port": 8000,
    "react_port": 5173,
}
PROJECT_A = {
    "project_name": "gestion-stock",
    "app_display_name": "Gestion de stock",
    "package_name": "gestion_stock",
    "django_port": 8100,
    "react_port": 5180,
}
PROJECT_B = {
    "project_name": "facturation-ia",
    "app_display_name": "Facturation IA",
    "package_name": "facturation_ia",
    "django_port": 8200,
    "react_port": 5190,
}
# Nom affiché avec caractères à échapper (HTML, JavaScript, Markdown)
PROJECT_SPECIAL_CHARS = {
    "project_name": "outil-special",
    "app_display_name": "L'outil \"Stock\" & <Co> | été",
    "package_name": "outil_special",
    "django_port": 8300,
    "react_port": 5200,
}

# Noms et motifs qui ne doivent jamais apparaître dans un projet généré
SENSITIVE_NAMES = {".env", "db.sqlite3", "db.sqlite3-journal", "node_modules", ".venv", ".venv_old",
                   "__pycache__", "staticfiles", "dist", ".git", ".pytest_cache", "htmlcov"}
SENSITIVE_SUFFIXES = (".pyc", ".pyo", ".key", ".pem", ".log")

# Syntaxes Django/React légitimes dans un fichier rendu par Jinja (protégées par {% raw %})
ALLOWED_TEMPLATE_SYNTAX = {"backend/{package}/settings.py": ["{% static %}"]}


def essential_files(package):
    return [
        ".gitignore", "README.md", "CLAUDE.md", ANSWERS_FILE, "scripts/dev.py",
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


def rendered_path(template_relative, answers):
    """Chemin produit par Copier pour un fichier du modèle."""
    path = template_relative.replace("{{package_name}}", answers["package_name"])
    path = path.replace("{{_copier_conf.answers_file}}", ANSWERS_FILE)
    if path.endswith(TEMPLATE_SUFFIX):
        path = path[: -len(TEMPLATE_SUFFIX)]
    return path


def generated_files(root):
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


def generate(destination, data=None):
    with warnings.catch_warnings():
        # Pendant le développement, le dépôt contient des changements non validés : Copier les inclut.
        warnings.simplefilter("ignore")
        run_copy(str(REPO_ROOT), str(destination), data=data or {}, defaults=True,
                 quiet=True, unsafe=False, vcs_ref="HEAD")


def assert_html_title(test, page, expected_name):
    """Le <title> affiche exactement le nom, sans HTML actif (caractères spéciaux échappés)."""
    match = re.search(r"<title>(.*?)</title>", page, re.DOTALL)
    test.assertIsNotNone(match)
    test.assertEqual(html.unescape(match.group(1)), expected_name)
    test.assertNotIn("<", match.group(1))
    test.assertNotRegex(match.group(1), r"&(?!(amp|lt|gt|quot|#\d+|#x[0-9a-fA-F]+);)")


def backend_env():
    env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "DJANGO_SETTINGS_MODULE")}
    # Clé générée pour le test uniquement, jamais écrite sur disque
    env.update({"SECRET_KEY": secrets.token_urlsafe(50), "DEBUG": "True", "PYTHONDONTWRITEBYTECODE": "1"})
    return env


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


class GenerationChecks(GeneratedProjectMixin):
    """Vérifications communes à tous les projets générés."""

    # ── Structure, exclusions, contenu copié ─────────────────────────────────

    def test_01_generation_completes_outside_repository(self):
        self.assertTrue(self.project.is_dir())
        self.assertFalse(self.project.resolve().is_relative_to(REPO_ROOT),
                         "la génération de test doit se faire hors du dépôt")

    def test_02_essential_files_are_present(self):
        missing = [f for f in essential_files(self.pkg) if f not in self.files]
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
            with self.subTest(fichier=relative):
                self.assertIn(relative, self.files)
                generated = (self.project / relative).read_bytes()
                source = (TEMPLATE_DIR / template_relative).read_bytes()
                if b"\0" in source:
                    self.assertEqual(generated, source)
                else:
                    self.assertEqual(generated.replace(b"\r\n", b"\n"), source.replace(b"\r\n", b"\n"))

    def test_04b_no_unexpected_files(self):
        expected = {rendered_path(f, self.EXPECTED) for f in git_visible_template_files()}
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

    def test_06b_json_files_are_valid(self):
        json_files = [f for f in self.files if f.endswith(".json")]
        self.assertIn("frontend/package-lock.json", json_files)
        for relative in json_files:
            with self.subTest(fichier=relative):
                json.loads(self.read(relative))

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
        backend = self.project / "backend"
        probe = (
            "import django, importlib; django.setup(); "
            f"[importlib.import_module('{self.pkg}.' + m) for m in ('urls', 'wsgi', 'asgi')]; "
            "from django.conf import settings as s; print(s.SETTINGS_MODULE, s.ROOT_URLCONF, s.WSGI_APPLICATION)"
        )
        env = {**backend_env(), "DJANGO_SETTINGS_MODULE": f"{self.pkg}.settings"}
        result = subprocess.run([sys.executable, "-c", probe], cwd=backend, env=env,
                                capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.split(),
                         [f"{self.pkg}.settings", f"{self.pkg}.urls", f"{self.pkg}.wsgi.application"])
        check = subprocess.run([sys.executable, "manage.py", "check"], cwd=backend, env=backend_env(),
                               capture_output=True, text=True, timeout=120)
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
                                capture_output=True, text=True, timeout=60)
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

    def test_11_existing_features_are_preserved(self):
        settings = self.read(f"backend/{self.pkg}/settings.py")
        for marker in ('"rest_framework"', '"rest_framework_simplejwt.token_blacklist"', '"corsheaders"',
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


class DefaultProjectTests(GenerationChecks, unittest.TestCase):
    """Valeurs par défaut : aucune réponse fournie."""


class ProjectATests(GenerationChecks, unittest.TestCase):
    DATA = EXPECTED = PROJECT_A


class ProjectBTests(GenerationChecks, unittest.TestCase):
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


# ── Tests complets : installation, migrations, suites existantes ─────────────

class FullSuiteMixin(GeneratedProjectMixin):

    def run_checked(self, command, cwd, env=None, timeout=900):
        result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=timeout)
        self.assertEqual(result.returncode, 0,
                         f"{' '.join(map(str, command))} a échoué :\n{result.stdout[-3000:]}\n{result.stderr[-3000:]}")
        return result

    def test_backend_migrations_and_tests(self):
        backend, env = self.project / "backend", backend_env()
        self.run_checked([sys.executable, "manage.py", "check"], backend, env)
        self.run_checked([sys.executable, "manage.py", "migrate", "--noinput"], backend, env)
        self.run_checked([sys.executable, "manage.py", "makemigrations", "--check", "--dry-run"], backend, env)
        result = self.run_checked([sys.executable, "manage.py", "test", "--noinput"], backend, env, timeout=1800)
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
