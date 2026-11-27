"""Fusion de code personnalisé lors de `copier update` : settings.py, urls.py, Navbar.jsx (E3.5, P8).

Complète test_update.py (E2.2 : zones différentes d'App.jsx, conflit détecté dans views.py) et
test_update_migrations.py (E2.3 : migrations concurrentes), qui ne couvrent ni les fichiers de code les plus
souvent personnalisés, ni la résolution manuelle documentée, ni l'état du projet après cette résolution.

Simulation LOCALE : un dépôt Git jetable du générateur (instantané de l'arbre de travail) reçoit deux
versions SYNTHÉTIQUES, v1.0.0 puis v1.1.0. Les tags n'existent que dans ce dépôt temporaire, jamais dans le
dépôt réel, et le code de production n'est pas modifié : seule la copie temporaire du modèle l'est. Cette
simulation ne remplace pas la mise à jour réelle depuis le dépôt GitHub publié (validation séparée).

Scénarios (projets SQLite, puis PostgreSQL) :
  A. Modèle et utilisateur modifient des zones différentes de settings.py, urls.py et Navbar.jsx :
     fusion sans conflit, les deux modifications sont présentes.
  B-F. Même zone de settings.py (INSTALLED_APPS) : conflit laissé en ligne et détecté (marqueurs, index,
     `git diff --check`, check_update.py code 2) ; résolution manuelle (ici : garder les deux côtés) ;
     données métier, paramètres structurants et secrets conservés après résolution.
  G. Idempotence : nouvelle mise à jour sur la même version sans aucun changement.

« Garder les deux côtés » est la résolution adaptée AUX CAS TESTÉS (deux lignes ajoutées à une même liste),
pas une règle générale : chaque conflit se résout selon son contenu.

PostgreSQL : A sans serveur (suite rapide) ; B-G sur une base réelle (Docker), dans un projet Compose jetable
dont l'isolation est vérifiée avant toute écriture — suite complète uniquement (GENERATOR_FULL=1).

    python -m unittest discover -s tests -p "test_update_code_merge.py" -v
"""

import hashlib
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

from test_generation import (
    ANSWERS_FILE, BACKEND_PYTHON, COPIER_CLI, DEFAULT_PROJECT, REPO_ROOT, backend_python_has_psycopg,
    copier_data_args, edit_text, env_without_overrides, free_local_port, git_env, run_git,
)
from test_update import STRUCTURAL_ANSWERS, files_with_conflict_markers
import test_version_upgrade as upgrade  # module (pas ses classes : elles seraient exécutées une seconde fois)

FULL = os.getenv("GENERATOR_FULL") == "1"

# ── Version synthétique v1.1.0 du modèle ─────────────────────────────────────
SETTINGS = "template/backend/{{package_name}}/settings.py.jinja"
URLS = "template/backend/{{package_name}}/urls.py"
NAVBAR = "template/frontend/src/components/ui/Navbar.jsx"
V11_APP = '    "nouvelle_app",  # application ajoutée par le modèle v1.1.0'
V11_SETTING = "NOUVEAU_REGLAGE_V110 = True"
V11_URL = "    # Route ajoutée par le modèle v1.1.0"
V11_HEADER = '<header className="sticky top-0 z-10 border-b border-gray-200 bg-white">'

# ── Personnalisations utilisateur ────────────────────────────────────────────
USER_TIME_ZONE = 'TIME_ZONE = "America/Montreal"'
USER_URL = "    # Route ajoutée par l'utilisateur"
USER_MENU = '<ul className="flex flex-col gap-2">'
USER_APP = '    "catalogue",  # application métier de l\'utilisateur'
CATALOGUE_MODELS = '''from django.db import models


class Produit(models.Model):
    nom = models.CharField(max_length=100, unique=True)
'''
CATALOGUE_MIGRATION = '''from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True
    dependencies = []
    operations = [
        migrations.CreateModel(name="Produit", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("nom", models.CharField(max_length=100, unique=True)),
        ]),
    ]
'''


def build_code_merge_template(test, destination):
    """Dépôt jetable : v1.0.0 = arbre de travail actuel ; v1.1.0 = changements synthétiques du code."""
    listing = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                             cwd=REPO_ROOT, capture_output=True, check=True).stdout.decode("utf-8")
    for relative in filter(None, listing.split("\0")):
        source = REPO_ROOT / relative
        if source.is_file():
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes())
    env = git_env("false")
    run_git(test, ["init", "-q"], destination, env)
    run_git(test, ["add", "-A"], destination, env)
    run_git(test, ["commit", "-q", "-m", "modèle v1.0.0"], destination, env)
    run_git(test, ["tag", "-a", "v1.0.0", "-m", "v1.0.0 (synthétique)"], destination, env)

    edit_text(destination / SETTINGS, '    "core",\n]', f'    "core",\n{V11_APP}\n]')
    settings = destination / SETTINGS
    settings.write_bytes(settings.read_bytes() + f"\n# Réglage ajouté par le modèle v1.1.0\n{V11_SETTING}\n".encode())
    edit_text(destination / URLS, '    path("api/v1/auth/", include("accounts.urls")),\n]',
              f'    path("api/v1/auth/", include("accounts.urls")),\n{V11_URL}\n]')
    edit_text(destination / NAVBAR, '<header className="border-b border-gray-200 bg-white">', V11_HEADER)
    app = destination / "template/backend/nouvelle_app"
    app.mkdir(parents=True)
    (app / "__init__.py").write_text("", encoding="utf-8", newline="\n")
    (app / "apps.py").write_text("from django.apps import AppConfig\n\n\nclass NouvelleAppConfig(AppConfig):\n"
                                 '    name = "nouvelle_app"\n', encoding="utf-8", newline="\n")
    run_git(test, ["add", "-A"], destination, env)
    run_git(test, ["commit", "-q", "-m", "modèle v1.1.0"], destination, env)
    run_git(test, ["tag", "-a", "v1.1.0", "-m", "v1.1.0 (synthétique)"], destination, env)
    return destination


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def resolve_keeping_both_sides(text):
    """Résolution documentée (README, étape 6) : côté utilisateur puis côté modèle, sans les marqueurs.

    Gère aussi le style diff3 (section de base `|||||||`, qui n'est pas conservée).
    """
    out, section = [], None  # None : hors conflit ; "ours", "base", "theirs"
    for line in text.splitlines(keepends=True):
        marker = line[:7]
        if marker == "<" * 7 and section is None:
            section = "ours"
        elif marker == "|" * 7 and section == "ours":
            section = "base"
        elif marker == "=" * 7 and section in ("ours", "base"):
            section = "theirs"
        elif marker == ">" * 7 and section == "theirs":
            section = None
        elif section != "base":
            out.append(line)
    if section is not None:
        raise AssertionError("conflit mal formé : marqueur de fin absent")
    return "".join(out)


class CodeMergeTests(unittest.TestCase):
    """Projet SQLite : la fusion de code ne dépend pas de la base."""
    DATA = None
    EXPECTED = DEFAULT_PROJECT

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="copier-code-merge-")
        cls.root = Path(cls._tmp.name)
        cls.template_repo = None

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def setUp(self):
        if type(self).template_repo is None:
            type(self).template_repo = build_code_merge_template(self, self.root / "modele")
        self.env = git_env("true")  # poste Windows typique
        self.extra_env = {}  # PostgreSQL réel : projet Compose jetable et port (voir prepare_database)

    # ── Outils ───────────────────────────────────────────────────────────────

    @property
    def pkg(self):
        return self.EXPECTED["package_name"]

    def git(self, project, *args, check=True):
        return run_git(self, list(args), project, self.env, check=check)

    def run_cmd(self, command, cwd, expected=0):
        result = subprocess.run(command, cwd=cwd, env=env_without_overrides(PYTHONIOENCODING="utf-8", **self.extra_env),
                                capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=600)
        if expected is not None:
            self.assertEqual(result.returncode, expected, f"{command[1:]} : {(result.stdout + result.stderr)[-3000:]}")
        return result

    def manage(self, project, *args):
        return self.run_cmd([BACKEND_PYTHON, "manage.py", *args], project / "backend").stdout

    def update(self, project):
        return subprocess.run(COPIER_CLI + ["update", "--skip-answered", "--defaults"], cwd=project, env=self.env,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)

    def answers(self, project):
        return yaml.safe_load((project / ANSWERS_FILE).read_text(encoding="utf-8"))

    def read(self, project, relative):
        return (project / relative).read_text(encoding="utf-8")

    def new_project(self, name):
        project = self.root / name
        result = subprocess.run(COPIER_CLI + ["copy", "--defaults", "--quiet", "--vcs-ref", "v1.0.0",
                                              *copier_data_args(self.DATA), str(self.template_repo), str(project)],
                                env=self.env, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=600)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.git(project, "init", "-q")
        self.git(project, "add", "-A")
        self.git(project, "commit", "-q", "-m", "chore: génération v1.0.0")
        self.run_cmd([sys.executable, "scripts/init_env.py"], project)
        return project

    def prepare_database(self, project):
        """SQLite : rien à faire (fichier local). PostgreSQL : voir PostgresqlCodeMergeTests."""

    def assert_no_conflict(self, project):
        self.assertEqual(files_with_conflict_markers(project), [])
        self.assertEqual(self.git(project, "diff", "--name-only", "--diff-filter=U").stdout, "")
        self.assertEqual(self.git(project, "diff", "--check", check=False).returncode, 0)
        self.assertEqual(sorted(p.name for p in project.rglob("*.rej")), [])

    # ── A. Zones différentes d'un même fichier ───────────────────────────────

    def test_a_different_zones_merge_without_conflict(self):
        project = self.new_project("zones-differentes")
        settings, urls = f"backend/{self.pkg}/settings.py", f"backend/{self.pkg}/urls.py"
        navbar = "frontend/src/components/ui/Navbar.jsx"
        edit_text(project / settings, 'TIME_ZONE = "Europe/Paris"', USER_TIME_ZONE)
        edit_text(project / urls, "urlpatterns = [\n", f"urlpatterns = [\n{USER_URL}\n")
        edit_text(project / navbar, '<ul className="flex flex-col gap-1">', USER_MENU)
        self.git(project, "commit", "-q", "-am", "feat: personnalisations (fuseau, route, menu)")

        result = self.update(project)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assert_no_conflict(project)
        for relative, user, template in ((settings, USER_TIME_ZONE, V11_APP), (settings, USER_TIME_ZONE, V11_SETTING),
                                         (urls, USER_URL, V11_URL), (navbar, USER_MENU, V11_HEADER)):
            with self.subTest(fichier=relative, modele=template):
                content = self.read(project, relative)
                self.assertIn(user, content, "personnalisation conservée")
                self.assertIn(template, content, "changement du modèle appliqué")
        self.assertNotIn('TIME_ZONE = "Europe/Paris"', self.read(project, settings))
        self.manage(project, "check")
        check = self.run_cmd([BACKEND_PYTHON, "scripts/check_update.py"], project, expected=None)
        self.assertEqual(check.returncode, 0, check.stdout[-3000:])

    # ── B à G. Même zone : conflit, résolution documentée, conservation, idempotence ──

    def test_b_to_g_same_zone_conflict_resolution_and_preservation(self):
        project = self.new_project("meme-zone")
        settings = f"backend/{self.pkg}/settings.py"
        catalogue = project / "backend/catalogue"
        (catalogue / "migrations").mkdir(parents=True)
        for relative, content in (("__init__.py", ""), ("migrations/__init__.py", ""),
                                  ("models.py", CATALOGUE_MODELS), ("migrations/0001_initial.py", CATALOGUE_MIGRATION)):
            (catalogue / relative).write_text(content, encoding="utf-8", newline="\n")
        edit_text(project / settings, '    "core",\n]', f'    "core",\n{USER_APP}\n]')
        self.git(project, "add", "-A")
        self.git(project, "commit", "-q", "-m", "feat: application métier catalogue")
        self.prepare_database(project)
        self.manage(project, "migrate", "--noinput")
        self.manage(project, "shell", "-c", "from catalogue.models import Produit; "
                                            "[Produit.objects.create(nom=n) for n in ('Clavier', 'Écran')]")
        env_digest, answers_before = sha256(project / "backend/.env"), self.answers(project)

        # B/C. Conflit laissé en ligne, code 0 de Copier, détection par Git et par le diagnostic
        result = self.update(project)
        self.assertEqual(result.returncode, 0, "Copier ne signale pas le conflit par son code de retour")
        self.assertEqual(files_with_conflict_markers(project), [settings])
        self.assertEqual(self.git(project, "diff", "--name-only", "--diff-filter=U").stdout.split(), [settings])
        self.assertNotEqual(self.git(project, "diff", "--check", check=False).returncode, 0)
        content = self.read(project, settings)
        self.assertIn(USER_APP, content, "version utilisateur présente dans le conflit")
        self.assertIn(V11_APP, content, "version du modèle proposée")
        self.assertIn(V11_SETTING, content, "zone sans conflit du même fichier appliquée")
        check = self.run_cmd([BACKEND_PYTHON, "scripts/check_update.py"], project, expected=None)
        self.assertEqual(check.returncode, 2, f"erreur attendue tant que le conflit existe\n{check.stdout[-3000:]}")

        # D. Résolution manuelle adaptée à ce cas (deux applications ajoutées) : garder les deux côtés, sans marqueurs
        (project / settings).write_text(resolve_keeping_both_sides(content), encoding="utf-8", newline="\n")
        self.git(project, "add", settings)
        self.assert_no_conflict(project)
        merged = self.read(project, settings)
        self.assertEqual((merged.count(USER_APP), merged.count(V11_APP)), (1, 1), "les deux applications gardées")
        check = self.run_cmd([BACKEND_PYTHON, "scripts/check_update.py"], project, expected=None)
        self.assertEqual(check.returncode, 0, check.stdout[-3000:])

        # E. Données métier conservées ; aucune migration en attente ni de fusion
        self.manage(project, "check")
        self.assertIn("No planned migration operations", self.manage(project, "migrate", "--plan"))
        self.manage(project, "makemigrations", "--check", "--dry-run")
        count = self.manage(project, "shell", "-c", "from catalogue.models import Produit; "
                                                    "print('PRODUITS', sorted(p.nom for p in Produit.objects.all()))")
        self.assertIn("PRODUITS ['Clavier', 'Écran']", count)

        # F. Paramètres structurants et secrets conservés
        answers_after = self.answers(project)
        self.assertEqual(answers_after["_commit"], "v1.1.0")
        for key in STRUCTURAL_ANSWERS:
            self.assertEqual(answers_after[key], answers_before[key])
        self.assertEqual(sha256(project / "backend/.env"), env_digest, "backend/.env jamais modifié par Copier")

        # G. Idempotence après une mise à jour validée
        self.git(project, "add", "-A")
        self.git(project, "commit", "-q", "-m", "chore: mise à jour du modèle")
        head = self.git(project, "rev-parse", "HEAD").stdout
        again = self.update(project)
        self.assertEqual(again.returncode, 0, again.stderr[-2000:])
        self.assertEqual(self.git(project, "status", "--porcelain", "--untracked-files=all").stdout, "")
        self.assertEqual(self.git(project, "rev-parse", "HEAD").stdout, head)
        self.assertEqual(sha256(project / "backend/.env"), env_digest)



class PostgresqlCodeMergeTests(CodeMergeTests):
    """Mêmes scénarios sur un projet PostgreSQL ; B-G sur une base réelle (suite complète, Docker)."""
    DATA = {"database": "postgresql"}
    EXPECTED = {**DEFAULT_PROJECT, "database": "postgresql"}

    # Isolation Docker vérifiée AVANT écriture et inventaire : utilitaires de test_version_upgrade
    assert_isolated = upgrade.PostgresqlUpgradeTests.assert_isolated
    inventory = staticmethod(upgrade.PostgresqlUpgradeTests.inventory)

    def setUp(self):
        super().setUp()
        if not backend_python_has_psycopg():
            self.skipTest(f"psycopg absent de {BACKEND_PYTHON} : définir GENERATOR_BACKEND_PYTHON")

    @unittest.skipUnless(FULL, "PostgreSQL réel : suite complète uniquement (GENERATOR_FULL=1)")
    def test_b_to_g_same_zone_conflict_resolution_and_preservation(self):
        super().test_b_to_g_same_zone_conflict_resolution_and_preservation()

    def prepare_database(self, project):
        docker = shutil.which("docker")
        if docker is None or subprocess.run([docker, "info"], capture_output=True, timeout=60).returncode != 0:
            self.skipTest("Docker indisponible : PostgreSQL réel NON exécuté")
        name = f"copier-merge-{secrets.token_hex(4)}"
        self.extra_env = {"COMPOSE_PROJECT_NAME": name, "POSTGRES_PORT": str(free_local_port())}
        env = env_without_overrides(**self.extra_env)
        compose = [docker, "compose", "--env-file", "backend/.env"]
        self.assert_isolated(docker, compose, project, env)
        before = self.inventory(docker)
        self.addCleanup(self.stop_database, docker, compose, project, before, name)
        self.run_cmd(compose + ["up", "-d", "--wait"], project)

    def stop_database(self, docker, compose, project, before, name):
        self.run_cmd(compose + ["down", "-v", "--remove-orphans"], project)
        after = self.inventory(docker)
        for kind in ("conteneurs", "volumes"):
            self.assertTrue(before[kind] <= after[kind], f"aucune ressource préexistante ({kind}) supprimée")
            self.assertEqual([r for r in after[kind] if name in r], [], f"ressources ({kind}) jetables supprimées")


if __name__ == "__main__":
    unittest.main()
