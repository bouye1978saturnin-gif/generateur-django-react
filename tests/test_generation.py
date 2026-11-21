"""Tests du générateur Copier.

Chaque classe génère un projet dans un dossier temporaire indépendant (hors du dépôt),
puis vérifie le résultat. Le dépôt n'est jamais modifié.

    python -m unittest discover -s tests -v                  # tests rapides
    $env:GENERATOR_FULL="1"; python -m unittest discover -s tests -v   # + tests Django et npm du projet généré

Dépendances : copier (requirements-dev.txt), git, et pour les tests complets Node.js/npm.
"""

import ast
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest
import warnings
from pathlib import Path

from copier import run_copy

REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = REPO_ROOT / "template"
TEMPLATE_SUFFIX = ".jinja"
ANSWERS_FILE = ".copier-answers.yml"

# Noms et motifs qui ne doivent jamais apparaître dans un projet généré
SENSITIVE_NAMES = {".env", "db.sqlite3", "db.sqlite3-journal", "node_modules", ".venv", ".venv_old",
                   "__pycache__", "staticfiles", "dist", ".git", ".pytest_cache", "htmlcov"}
SENSITIVE_SUFFIXES = (".pyc", ".pyo", ".key", ".pem", ".log")

ESSENTIAL_FILES = [
    ".gitignore",
    "README.md",
    "CLAUDE.md",
    ANSWERS_FILE,
    "backend/manage.py",
    "backend/requirements.txt",
    "backend/Procfile",
    "backend/.env.example",
    "backend/config/settings.py",
    "backend/config/urls.py",
    "backend/config/wsgi.py",
    "backend/config/asgi.py",
    "backend/accounts/models.py",
    "backend/accounts/views.py",
    "backend/accounts/serializers.py",
    "backend/accounts/urls.py",
    "backend/accounts/tests.py",
    "backend/accounts/migrations/0001_initial.py",
    "backend/core/views.py",
    "backend/core/tests.py",
    "frontend/package.json",
    "frontend/package-lock.json",
    "frontend/vite.config.js",
    "frontend/index.html",
    "frontend/.env.example",
    "frontend/.oxlintrc.json",
    "frontend/src/index.css",
    "frontend/src/main.jsx",
    "frontend/src/App.jsx",
    "frontend/src/api/client.js",
    "frontend/src/api/client.test.js",
    "frontend/src/features/auth/AuthContext.jsx",
    "frontend/src/features/auth/session.js",
    "frontend/src/routes/AppRouter.jsx",
    "frontend/src/routes/ProtectedRoute.jsx",
]


def git_visible_template_files():
    """Fichiers de template/ que Copier voit : suivis, ou nouveaux et non ignorés par Git."""
    output = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "--", "template"],
        cwd=REPO_ROOT, capture_output=True, text=True, check=True,
    ).stdout
    files = set()
    for line in output.splitlines():
        relative = Path(line).relative_to("template")
        if (TEMPLATE_DIR / relative).is_file():  # ignore les suppressions non encore validées
            files.add(relative.as_posix())
    return files


def generated_files(root):
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


def generate(destination, **data):
    with warnings.catch_warnings():
        # Pendant le développement, le dépôt contient des changements non validés : Copier les inclut.
        warnings.simplefilter("ignore")
        run_copy(str(REPO_ROOT), str(destination), data=data, defaults=True,
                 quiet=True, unsafe=False, vcs_ref="HEAD")


class GeneratedProjectTestCase(unittest.TestCase):
    """Génère une seule fois le projet par défaut dans un dossier temporaire indépendant."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="copier-gen-test-")
        cls.project = Path(cls._tmp.name) / "projet-genere"
        generate(cls.project)
        cls.files = generated_files(cls.project)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()


class GenerationTests(GeneratedProjectTestCase):

    def test_1_generation_completes_outside_repository(self):
        self.assertTrue(self.project.is_dir())
        self.assertFalse(self.project.resolve().is_relative_to(REPO_ROOT),
                         "la génération de test doit se faire hors du dépôt")

    def test_2_essential_files_are_present(self):
        missing = [f for f in ESSENTIAL_FILES if f not in self.files]
        self.assertEqual(missing, [], f"fichiers essentiels absents : {missing}")

    def test_3_sensitive_and_local_files_are_excluded(self):
        offending = sorted(
            f for f in self.files
            if set(Path(f).parts) & SENSITIVE_NAMES or f.endswith(SENSITIVE_SUFFIXES)
        )
        self.assertEqual(offending, [], f"fichiers sensibles ou locaux générés : {offending}")
        # Les modèles .env.example restent présents (aucune valeur réelle)
        self.assertIn("backend/.env.example", self.files)
        self.assertIn("frontend/.env.example", self.files)

    def test_3b_env_examples_contain_no_real_secret(self):
        for example in ("backend/.env.example", "frontend/.env.example"):
            for line in (self.project / example).read_text(encoding="utf-8").splitlines():
                if line.startswith("SECRET_KEY="):
                    self.assertEqual(line, "SECRET_KEY=remplace-par-une-vraie-cle-secrete")

    def test_4_non_template_files_are_copied_unaltered(self):
        """JSX, Python, JSON... : tout fichier sans suffixe .jinja est copié sans altération du contenu.

        Les fins de ligne sont comparées à part (test_4d) : la copie de travail locale peut être en
        CRLF sous Windows alors que Git enregistre et livre du LF (.gitattributes).
        Les fichiers binaires sont comparés octet pour octet.
        """
        expected = {f for f in git_visible_template_files() if not f.endswith(TEMPLATE_SUFFIX)}
        self.assertTrue(any(f.endswith(".jsx") for f in expected))
        for relative in sorted(expected):
            with self.subTest(fichier=relative):
                self.assertIn(relative, self.files)
                generated = (self.project / relative).read_bytes()
                source = (TEMPLATE_DIR / relative).read_bytes()
                if b"\0" in source:  # binaire
                    self.assertEqual(generated, source)
                else:
                    self.assertEqual(generated.replace(b"\r\n", b"\n"), source.replace(b"\r\n", b"\n"))

    def test_4d_text_files_use_lf_line_endings(self):
        """Fins de ligne identiques sur toutes les machines, quel que soit core.autocrlf."""
        for relative in sorted(self.files):
            data = (self.project / relative).read_bytes()
            if b"\0" not in data:
                with self.subTest(fichier=relative):
                    self.assertNotIn(b"\r\n", data)

    def test_4b_no_unexpected_files(self):
        """Le projet généré contient exactement les fichiers du modèle (rendus) et rien d'autre."""
        expected = set()
        for relative in git_visible_template_files():
            if relative.endswith(TEMPLATE_SUFFIX):
                relative = relative[: -len(TEMPLATE_SUFFIX)].replace(
                    "{{_copier_conf.answers_file}}", ANSWERS_FILE)
            expected.add(relative)
        self.assertEqual(self.files, expected)

    def test_4c_django_and_react_syntax_preserved(self):
        """Les syntaxes {{ }} / {% %} légitimes (JSX, commentaires Django) restent intactes."""
        settings = (self.project / "backend/config/settings.py").read_text(encoding="utf-8")
        self.assertIn("{% static %}", settings)  # commentaire Django, fichier non rendu par Jinja

    def test_5_python_files_are_valid(self):
        python_files = [f for f in self.files if f.endswith(".py")]
        self.assertGreater(len(python_files), 10)
        for relative in python_files:
            with self.subTest(fichier=relative):
                ast.parse((self.project / relative).read_text(encoding="utf-8"), filename=relative)

    def test_5b_json_files_are_valid(self):
        json_files = [f for f in self.files if f.endswith(".json")]
        self.assertIn("frontend/package.json", json_files)
        for relative in json_files:
            with self.subTest(fichier=relative):
                json.loads((self.project / relative).read_text(encoding="utf-8"))

    def test_5c_package_json_and_lock_are_consistent(self):
        package = json.loads((self.project / "frontend/package.json").read_text(encoding="utf-8"))
        lock = json.loads((self.project / "frontend/package-lock.json").read_text(encoding="utf-8"))
        self.assertEqual(lock["name"], package["name"])
        self.assertEqual(lock["packages"][""]["name"], package["name"])
        self.assertEqual(lock["packages"][""].get("dependencies"), package.get("dependencies"))
        self.assertEqual(lock["packages"][""].get("devDependencies"), package.get("devDependencies"))

    def test_5d_rendered_files_have_no_leftover_jinja(self):
        """Seuls les fichiers issus d'un .jinja sont contrôlés : ailleurs, {{ }} peut être légitime."""
        rendered = [f[: -len(TEMPLATE_SUFFIX)].replace("{{_copier_conf.answers_file}}", ANSWERS_FILE)
                    for f in git_visible_template_files() if f.endswith(TEMPLATE_SUFFIX)]
        self.assertIn(ANSWERS_FILE, rendered)
        for relative in rendered:
            with self.subTest(fichier=relative):
                content = (self.project / relative).read_text(encoding="utf-8")
                for marker in ("{{", "}}", "{%", "%}", "{#", "#}"):
                    self.assertNotIn(marker, content)

    def test_5e_answers_file_records_template_version(self):
        answers = (self.project / ANSWERS_FILE).read_text(encoding="utf-8")
        self.assertIn("_commit:", answers)
        self.assertIn("_src_path:", answers)

    def test_6_existing_features_are_preserved(self):
        def read(relative):
            return (self.project / relative).read_text(encoding="utf-8")

        settings = read("backend/config/settings.py")
        for marker in ('"rest_framework"', '"rest_framework_simplejwt.token_blacklist"', '"corsheaders"',
                       'AUTH_USER_MODEL = "accounts.User"', '"ROTATE_REFRESH_TOKENS": True',
                       '"BLACKLIST_AFTER_ROTATION": True', 'SECRET_KEY = os.environ["SECRET_KEY"]'):
            self.assertIn(marker, settings)
        self.assertIn('@import "tailwindcss"', read("frontend/src/index.css"))
        self.assertIn("tailwindcss()", read("frontend/vite.config.js"))
        self.assertIn("<ProtectedRoute />", read("frontend/src/routes/AppRouter.jsx"))
        urls = read("backend/accounts/urls.py")
        for route in ("register/", "login/", "token/refresh/", "logout/", "me/"):
            self.assertIn(f'"{route}"', urls)
        requirements = read("backend/requirements.txt")
        for package in ("Django==", "djangorestframework==", "djangorestframework_simplejwt=="):
            self.assertIn(package, requirements)
        package = json.loads(read("frontend/package.json"))
        for dependency in ("react", "react-router-dom", "axios", "tailwindcss", "@tailwindcss/vite"):
            self.assertIn(dependency, package["dependencies"])
        self.assertIn("vite", package["devDependencies"])


@unittest.skipUnless(os.getenv("GENERATOR_FULL") == "1",
                     "tests complets désactivés (définir GENERATOR_FULL=1)")
class GeneratedProjectSuiteTests(GeneratedProjectTestCase):
    """Lance les suites existantes du projet généré : check, migrations, tests Django, npm."""

    def run_checked(self, command, cwd, env=None, timeout=900):
        result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=timeout)
        self.assertEqual(result.returncode, 0,
                         f"{' '.join(map(str, command))} a échoué :\n{result.stdout[-3000:]}\n{result.stderr[-3000:]}")
        return result

    def backend_env(self):
        env = {k: v for k, v in os.environ.items() if k != "DATABASE_URL"}
        # Clé générée pour ce test uniquement, jamais écrite sur disque
        env.update({"SECRET_KEY": secrets.token_urlsafe(50), "DEBUG": "True",
                    "PYTHONDONTWRITEBYTECODE": "1"})
        return env

    def test_backend_check_migrations_and_tests(self):
        backend = self.project / "backend"
        env = self.backend_env()
        self.run_checked([sys.executable, "manage.py", "check"], backend, env)
        self.run_checked([sys.executable, "manage.py", "makemigrations", "--check", "--dry-run"], backend, env)
        self.run_checked([sys.executable, "manage.py", "test", "--noinput"], backend, env, timeout=1800)

    def test_frontend_install_test_lint_build(self):
        npm = shutil.which("npm")
        if npm is None:
            self.skipTest("npm introuvable")
        frontend = self.project / "frontend"
        self.run_checked([npm, "ci", "--no-audit", "--no-fund"], frontend)
        self.run_checked([npm, "test"], frontend)
        self.run_checked([npm, "run", "lint"], frontend)
        self.run_checked([npm, "run", "build"], frontend)


if __name__ == "__main__":
    unittest.main()
