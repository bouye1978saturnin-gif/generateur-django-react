"""Tests de mise à jour des projets générés avec `copier update` (lot E2.2).

Chaque classe crée, dans un dossier temporaire, un dépôt Git jetable du générateur (instantané de
l'arbre de travail) avec deux versions fictives : v1.0.0 puis v1.1.0. Les tags n'existent que dans
ce dépôt temporaire, jamais dans le dépôt réel.

Scénario utilisateur reproduit pour SQLite et PostgreSQL :
  génération en v1.0.0 → git init + premier commit → personnalisations (React, Django,
  configuration) validées → fichiers locaux ignorés (.env, db.sqlite3, dépendances, builds)
  → `copier update --skip-answered --defaults` vers v1.1.0.

Un code de retour 0 de Copier ne prouve pas l'absence de conflit : chaque test contrôle aussi
les marqueurs de conflit, les fichiers .rej, `git diff --check` et la liste exacte des fichiers
modifiés. Aucune fusion de migrations n'est effectuée automatiquement.

    python -m unittest discover -s tests -p "test_update.py" -v
"""

import hashlib
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

from test_generation import (
    ANSWERS_FILE, BACKEND_PYTHON, COPIER_CLI, DEFAULT_PROJECT, PROJECT_B, REPO_ROOT, copier_data_args,
    edit_text, env_without_overrides, git_env, run_git, text_files_with_crlf,
)

STRUCTURAL_ANSWERS = ("project_name", "package_name", "database")

# ── Version fictive v1.1.0 du modèle ─────────────────────────────────────────
V11_README = "Nouveauté de la version 1.1.0 du modèle."
V11_ENV_VARIABLE = "NOUVELLE_OPTION"
V11_VIEWS = "# Ajout de la version 1.1.0 du modèle (Django)"
V11_APP = "// Ajout de la version 1.1.0 du modèle (React)"
V11_NEW_FILES = ("frontend/src/components/ui/Footer.jsx", "backend/accounts/migrations/0002_v110.py")
V11_MIGRATION = '''from django.db import migrations


class Migration(migrations.Migration):
    """Migration du modèle v1.1.0 (sans effet sur le schéma)."""

    dependencies = [("accounts", "0001_initial")]
    operations = [migrations.RunPython(migrations.RunPython.noop, migrations.RunPython.noop)]
'''

# Fichiers modifiés par la mise à jour sans personnalisation concurrente
EXPECTED_UPDATED = sorted([ANSWERS_FILE, "README.md", "backend/.env.example", "backend/core/views.py",
                           "frontend/src/App.jsx", *V11_NEW_FILES])

CONFLICT_MARKER = re.compile(rb"^(<{7}|>{7})( |$)", re.MULTILINE)


def append_text(path, text):
    path.write_bytes(path.read_bytes() + text.encode("utf-8"))


def build_two_version_template(test, destination):
    """Dépôt jetable du générateur : v1.0.0 = arbre de travail actuel, v1.1.0 = changements typiques."""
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
    run_git(test, ["tag", "-a", "v1.0.0", "-m", "v1.0.0 (fictif)"], destination, env)

    t = destination / "template"
    edit_text(t / "README.md.jinja", "## Installation", f"## Nouveautés\n\n{V11_README}\n\n## Installation")
    edit_text(t / "backend/.env.example.jinja", "DEBUG=True\n",
              f"DEBUG=True\n# Ajout de la version 1.1.0\n{V11_ENV_VARIABLE}=valeur-par-defaut\n")
    append_text(t / "backend/core/views.py", f"\n{V11_VIEWS}\n")
    append_text(t / "frontend/src/App.jsx", f"\n{V11_APP}\n")
    (t / "frontend/src/components/ui/Footer.jsx").write_text(
        "export default function Footer() {\n  return <footer>v1.1.0</footer>\n}\n", encoding="utf-8", newline="\n")
    (t / "backend/accounts/migrations/0002_v110.py").write_text(V11_MIGRATION, encoding="utf-8", newline="\n")
    run_git(test, ["add", "-A"], destination, env)
    run_git(test, ["commit", "-q", "-m", "modèle v1.1.0"], destination, env)
    run_git(test, ["tag", "-a", "v1.1.0", "-m", "v1.1.0 (fictif)"], destination, env)
    return destination


def tree_digest(root):
    """Empreinte de chaque fichier (hors .git) : détecte toute écriture, ignorés compris."""
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file() and ".git" not in p.relative_to(root).parts}


def files_with_conflict_markers(root):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*")
                  if p.is_file() and ".git" not in p.relative_to(root).parts
                  and CONFLICT_MARKER.search(p.read_bytes()))


class UpdateChecks:
    DATA = None
    EXPECTED = DEFAULT_PROJECT

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="copier-update-test-")
        cls.root = Path(cls._tmp.name)
        cls.template_repo = None

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def setUp(self):
        if type(self).template_repo is None:
            type(self).template_repo = build_two_version_template(self, self.root / "modele")
        # Poste Windows typique : core.autocrlf=true (neutralisé par le .gitattributes généré)
        self.env = git_env("true")

    # ── Outils ───────────────────────────────────────────────────────────────

    @property
    def pkg(self):
        return self.EXPECTED["package_name"]

    def git(self, project, *args, check=True):
        return run_git(self, list(args), project, self.env, check=check)

    def copier(self, project, *args):
        return subprocess.run(COPIER_CLI + list(args), cwd=project, env=self.env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=600)

    def update(self, project, *extra):
        return self.copier(project, "update", "--skip-answered", "--defaults", *extra)

    def answers(self, project):
        return yaml.safe_load((project / ANSWERS_FILE).read_text(encoding="utf-8"))

    def new_project(self, name):
        """Projet généré en v1.0.0, versionné par un premier commit."""
        project = self.root / name
        result = subprocess.run(COPIER_CLI + ["copy", "--defaults", "--quiet", "--vcs-ref", "v1.0.0",
                                              *copier_data_args(self.DATA), str(self.template_repo), str(project)],
                                env=self.env, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=600)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.git(project, "init", "-q")
        self.git(project, "add", "-A")
        self.git(project, "commit", "-q", "-m", "chore: génération v1.0.0")
        self.assertEqual(self.answers(project)["_commit"], "v1.0.0")
        return project

    def customize(self, project):
        """Personnalisations réalistes, validées ; renvoie {fichier: texte qui doit survivre}."""
        markers = {
            "frontend/src/App.jsx": "// Personnalisation utilisateur : App.jsx",
            "frontend/vite.config.js": "// Personnalisation utilisateur : vite.config.js",
            f"backend/{self.pkg}/settings.py": "# Personnalisation utilisateur : settings.py",
            "backend/.env.example": "MA_VARIABLE=exemple-utilisateur",
            ".gitignore": "mon-cache-local/",
            "README.md": "## Notes de l'équipe",
        }
        for relative in ("frontend/src/App.jsx", "frontend/vite.config.js"):
            path = project / relative
            path.write_bytes(f"{markers[relative]}\n".encode("utf-8") + path.read_bytes())
        append_text(project / f"backend/{self.pkg}/settings.py", f"\n{markers[f'backend/{self.pkg}/settings.py']}\n")
        append_text(project / "backend/.env.example", f"\n# Variable propre au projet\n{markers['backend/.env.example']}\n")
        append_text(project / ".gitignore", f"\n{markers['.gitignore']}\n")
        append_text(project / "README.md", f"\n{markers['README.md']}\n\nInformations internes.\n")
        edit_text(project / "frontend/package.json", '"dev": "vite",', '"dev": "vite",\n    "ma-tache": "echo perso",')
        markers["frontend/package.json"] = '"ma-tache": "echo perso"'
        new_files = {
            "frontend/src/components/ui/MonComposant.jsx":
                "export default function MonComposant() {\n  return <p>Composant utilisateur</p>\n}\n",
            "backend/core/mon_module.py": "VALEUR_UTILISATEUR = 42\n",
        }
        for relative, content in new_files.items():
            (project / relative).write_text(content, encoding="utf-8", newline="\n")
            markers[relative] = content.splitlines()[0]
        self.git(project, "add", "-A")
        self.git(project, "commit", "-q", "-m", "feat: personnalisations")
        return markers

    def create_local_files(self, project):
        """Fichiers locaux ignorés par Git : .env (init_env.py), base, dépendances, builds."""
        init = subprocess.run([sys.executable, "scripts/init_env.py"], cwd=project, env=env_without_overrides(),
                              capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(init.returncode, 0, init.stderr)
        local = {
            "backend/db.sqlite3": b"SQLite format 3\x00donnees-locales",
            "frontend/node_modules/paquet-local/index.js": b"module.exports = 1\n",
            ".venv/pyvenv.cfg": b"home = local\n",
            "frontend/dist/index.html": b"<html>build</html>\n",
            "backend/staticfiles/app.css": b"body{}\n",
        }
        for relative, content in local.items():
            (project / relative).parent.mkdir(parents=True, exist_ok=True)
            (project / relative).write_bytes(content)
        paths = ["backend/.env", *local]
        ignored = self.git(project, "status", "--porcelain", "--ignored", "--untracked-files=all").stdout
        for relative in paths:
            self.assertIn(f"!! {relative}", ignored, f"{relative} doit être ignoré par Git")
        self.assertEqual(self.git(project, "status", "--porcelain").stdout, "", "dépôt propre avant mise à jour")
        return {relative: hashlib.sha256((project / relative).read_bytes()).hexdigest() for relative in paths}

    def status_paths(self, project):
        return sorted(line[3:] for line in self.git(project, "status", "--porcelain", "--untracked-files=all")
                      .stdout.splitlines())

    def assert_structural_answers_unchanged(self, before, after):
        for key in STRUCTURAL_ANSWERS:
            self.assertEqual(after[key], before[key], f"{key} ne doit pas changer pendant une mise à jour")
            self.assertEqual(after[key], self.EXPECTED[key])

    # ── Tests ────────────────────────────────────────────────────────────────

    def test_update_applies_template_and_preserves_user_work(self):
        project = self.new_project("normal")
        markers = self.customize(project)
        local_hashes = self.create_local_files(project)
        answers_before = self.answers(project)

        result = self.update(project)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])

        # Code 0 insuffisant : aucun conflit, aucun .rej, aucun espace parasite, liste exacte des changements
        self.assertEqual(files_with_conflict_markers(project), [], "marqueurs de conflit inattendus")
        self.assertEqual(sorted(p.name for p in project.rglob("*.rej")), [])
        self.assertEqual(self.git(project, "diff", "--name-only", "--diff-filter=U").stdout, "")
        self.assertEqual(self.git(project, "diff", "--check", check=False).returncode, 0)
        self.assertEqual(self.status_paths(project), EXPECTED_UPDATED)
        self.assertEqual(text_files_with_crlf(project), [])

        # Changements du modèle appliqués
        read = lambda relative: (project / relative).read_text(encoding="utf-8")  # noqa: E731
        self.assertIn(V11_README, read("README.md"))
        self.assertIn(f"{V11_ENV_VARIABLE}=valeur-par-defaut", read("backend/.env.example"))
        self.assertIn(V11_VIEWS, read("backend/core/views.py"))
        self.assertIn(V11_APP, read("frontend/src/App.jsx"))
        for relative in V11_NEW_FILES:
            self.assertTrue((project / relative).is_file(), f"{relative} doit être ajouté")
        numstat = {line.split("\t")[2]: tuple(line.split("\t")[:2])
                   for line in self.git(project, "diff", "--numstat").stdout.splitlines()}
        for relative, (_, deleted) in numstat.items():
            if relative != ANSWERS_FILE:
                self.assertEqual(deleted, "0", f"{relative} : aucune ligne ne doit être supprimée")

        # Personnalisations conservées
        for relative, marker in markers.items():
            self.assertIn(marker, read(relative), f"{relative} : personnalisation perdue")
        json.loads(read("frontend/package.json"))

        # Fichiers ignorés intacts octet pour octet ; le .env n'est jamais complété par Copier
        for relative, digest in local_hashes.items():
            self.assertEqual(hashlib.sha256((project / relative).read_bytes()).hexdigest(), digest,
                             f"{relative} modifié par la mise à jour")
        self.assertNotIn(V11_ENV_VARIABLE, read("backend/.env"),
                         "limite connue : la nouvelle variable n'est pas ajoutée au .env existant")

        # .copier-answers.yml : seule la version change
        answers_after = self.answers(project)
        self.assertEqual(answers_after["_commit"], "v1.1.0")
        self.assert_structural_answers_unchanged(answers_before, answers_after)
        self.assertEqual({k: v for k, v in answers_after.items() if k != "_commit"},
                         {k: v for k, v in answers_before.items() if k != "_commit"})
        answers_diff = self.git(project, "diff", "-U0", "--", ANSWERS_FILE).stdout
        self.assertEqual([l for l in answers_diff.splitlines() if re.match(r"^[-+][^-+]", l)],
                         ["-_commit: v1.0.0", "+_commit: v1.1.0"])

    def test_conflict_is_left_inline_and_detectable(self):
        """Même zone modifiée par l'utilisateur et le modèle : Copier renvoie 0 malgré le conflit."""
        project = self.new_project("conflit")
        append_text(project / "backend/core/views.py", "\n# Modification utilisateur en fin de fichier\n")
        self.git(project, "commit", "-q", "-am", "feat: vue personnalisée")

        result = self.update(project)
        self.assertEqual(result.returncode, 0, "Copier ne signale pas le conflit par son code de retour")
        self.assertEqual(files_with_conflict_markers(project), ["backend/core/views.py"])
        self.assertEqual(self.git(project, "diff", "--name-only", "--diff-filter=U").stdout.split(),
                         ["backend/core/views.py"])
        self.assertNotEqual(self.git(project, "diff", "--check", check=False).returncode, 0,
                            "git diff --check doit signaler les marqueurs")
        views = (project / "backend/core/views.py").read_text(encoding="utf-8")
        self.assertIn("# Modification utilisateur en fin de fichier", views, "version utilisateur conservée")
        self.assertIn(V11_VIEWS, views, "version du modèle proposée")
        self.assertEqual(sorted(p.name for p in project.rglob("*.rej")), [], "mode inline : pas de .rej")
        self.assertIn(V11_README, (project / "README.md").read_text(encoding="utf-8"),
                      "les changements sans conflit sont appliqués")

    def test_dirty_repository_is_refused(self):
        project = self.new_project("sale")
        self.create_local_files(project)
        cases = {
            "fichier suivi modifié": lambda: append_text(project / "README.md", "\nmodif non validée\n"),
            "fichier non suivi": lambda: (project / "brouillon.txt").write_text("x\n", encoding="utf-8"),
            "modification indexée": lambda: (append_text(project / "frontend/src/App.jsx", "// indexé\n"),
                                             self.git(project, "add", "frontend/src/App.jsx")),
        }
        for label, make_dirty in cases.items():
            with self.subTest(cas=label):
                make_dirty()
                before = tree_digest(project)
                result = self.update(project)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Destination repository is dirty", result.stderr + result.stdout)
                self.assertEqual(tree_digest(project), before, "aucun fichier ne doit changer")
                self.assertEqual(self.answers(project)["_commit"], "v1.0.0")
                # Retour à l'état propre, limité aux changements de ce cas
                self.git(project, "reset", "-q", "--", ".")
                self.git(project, "checkout", "--", "README.md", "frontend/src/App.jsx")
                (project / "brouillon.txt").unlink(missing_ok=True)
                self.assertEqual(self.git(project, "status", "--porcelain").stdout, "")

    def test_pretend_changes_nothing(self):
        project = self.new_project("pretend")
        self.customize(project)
        self.create_local_files(project)
        before = tree_digest(project)
        result = self.update(project, "--pretend")
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertEqual(tree_digest(project), before, "--pretend ne doit rien écrire (ignorés compris)")
        self.assertEqual(self.git(project, "status", "--porcelain", "--untracked-files=all").stdout, "")
        self.assertEqual(self.answers(project)["_commit"], "v1.0.0")


class SqliteUpdateTests(UpdateChecks, unittest.TestCase):
    """Projet SQLite (valeurs par défaut)."""

    def test_migrations_after_update_keep_data_without_merge(self):
        """Migration utilisateur (app core) + migration du modèle (app accounts) : `migrate` suffit.

        La base locale n'est pas touchée par Copier ; aucune migration de fusion n'est créée.
        """
        project = self.new_project("migrations")
        (project / "backend/core/models.py").write_text(
            "from django.db import models\n\n\nclass Note(models.Model):\n"
            "    texte = models.CharField(max_length=100)\n", encoding="utf-8", newline="\n")
        (project / "backend/core/migrations/0001_initial.py").write_text(
            "from django.db import migrations, models\n\n\nclass Migration(migrations.Migration):\n"
            "    initial = True\n    dependencies = []\n    operations = [\n"
            "        migrations.CreateModel(name='Note', fields=[\n"
            "            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False,"
            " verbose_name='ID')),\n"
            "            ('texte', models.CharField(max_length=100)),\n        ]),\n    ]\n",
            encoding="utf-8", newline="\n")
        self.git(project, "add", "-A")
        self.git(project, "commit", "-q", "-m", "feat: modèle Note")
        self.assertEqual(subprocess.run([sys.executable, "scripts/init_env.py"], cwd=project,
                                        env=env_without_overrides(), capture_output=True).returncode, 0)

        backend, env = project / "backend", env_without_overrides()

        def manage(*args):
            result = subprocess.run([BACKEND_PYTHON, "manage.py", *args], cwd=backend, env=env,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
            self.assertEqual(result.returncode, 0, f"manage.py {' '.join(args)} : {result.stderr[-2000:]}")
            return result.stdout

        manage("migrate", "--noinput")
        manage("shell", "-c", "from core.models import Note; Note.objects.create(texte='donnée utilisateur')")
        db_digest = hashlib.sha256((backend / "db.sqlite3").read_bytes()).hexdigest()

        result = self.update(project)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertEqual(files_with_conflict_markers(project), [])
        self.assertEqual(hashlib.sha256((backend / "db.sqlite3").read_bytes()).hexdigest(), db_digest,
                         "Copier ne doit pas toucher à la base")
        self.assertTrue((backend / "accounts/migrations/0002_v110.py").is_file())
        self.assertTrue((backend / "core/migrations/0001_initial.py").is_file(), "migration utilisateur conservée")

        plan = manage("migrate", "--plan")
        self.assertIn("accounts.0002_v110", plan)
        manage("migrate", "--noinput")
        manage("makemigrations", "--check", "--dry-run")
        count = manage("shell", "-c", "from core.models import Note; print('NOTES', Note.objects.count())")
        self.assertIn("NOTES 1", count, "données utilisateur conservées")
        merges = [p.name for p in backend.rglob("migrations/*.py") if "merge" in p.name]
        self.assertEqual(merges, [], "aucune migration de fusion créée automatiquement")


class PostgresqlUpdateTests(UpdateChecks, unittest.TestCase):
    """Projet PostgreSQL (projet B) : compose.yaml et réglages PostgreSQL inchangés par la mise à jour."""
    DATA = EXPECTED = PROJECT_B

    def test_postgresql_specific_files_untouched(self):
        project = self.new_project("postgres")
        before = {relative: (project / relative).read_bytes()
                  for relative in ("compose.yaml", f"backend/{self.pkg}/settings.py", "backend/requirements.txt",
                                   "backend/core/tests_postgresql.py")}
        result = self.update(project)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        for relative, content in before.items():
            self.assertEqual((project / relative).read_bytes(), content, f"{relative} ne doit pas changer")
        self.assertEqual(self.answers(project)["database"], "postgresql")


if __name__ == "__main__":
    unittest.main()
