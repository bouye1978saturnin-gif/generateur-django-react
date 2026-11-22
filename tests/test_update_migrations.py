"""Migrations Django concurrentes lors de `copier update` (lot E2.3).

Le modèle fictif v1.1.0 ajoute le champ `User.telephone` et la migration
`accounts/0002_user_telephone.py`. Avant la mise à jour, l'utilisateur a créé, appliqué et rempli
sa propre migration dans la même application `accounts`. Dépôts et tags fictifs : dossiers
temporaires uniquement.

Scénarios (mode de conflit `inline`, celui de Copier par défaut) :
  A1  noms différents (0002_user_surnom), zones éloignées de models.py : AUCUN conflit Git ;
      seul Django détecte deux migrations terminales (`makemigrations --check`, `migrate --plan`).
  A2  noms différents, même zone de models.py : marqueurs de conflit dans models.py.
  B   même nom (0002_user_telephone), contenu différent : marqueurs dans la migration.
  B2  même nom, même contenu : aucun conflit.
Et un scénario de mise en garde :
  B-rej  même nom avec `--conflict rej` : Copier REMPLACE la migration utilisateur (déjà
      appliquée) par celle du modèle ; la version utilisateur ne survit que dans le .rej et
      `migrate --plan` n'annonce rien. Ne jamais utiliser `--conflict rej` pour une mise à jour.

Constats communs : Copier renvoie 0 dans tous les cas ; `manage.py check` ne détecte pas les
conflits de migrations ; la base locale n'est jamais modifiée par Copier. Aucune fusion n'est
lancée par ces tests.

Procédure de résolution manuelle (documentée, jamais exécutée par les tests) — sur une branche
dédiée, avant tout `migrate` et avant tout commit :
  1. Diagnostiquer :
       git status ; git diff --check            (marqueurs, fichiers en conflit, *.rej)
       python manage.py makemigrations --check --dry-run
       python manage.py migrate --plan
  2. Marqueurs dans models.py (A2) : garder les champs des deux versions, supprimer les marqueurs.
  3. Deux migrations terminales (A1, A2 une fois models.py corrigé) :
       python manage.py makemigrations --merge   puis RELIRE la migration de fusion produite
  4. Même nom (B) : la migration utilisateur est déjà appliquée sous ce nom ; garder SA version
     (bloc « before updating »), retirer celle du modèle, puis créer une nouvelle migration pour le
     changement du modèle : python manage.py makemigrations accounts --name modele_telephone
  5. Si `--conflict rej` a été utilisé par erreur (B-rej) : restaurer la migration utilisateur
     avec `git checkout HEAD -- <migration>`, supprimer les .rej, puis appliquer l'étape 4.
  6. Contrôler : makemigrations --check, migrate --plan, tests ; sauvegarder la base
     (copie de db.sqlite3, ou pg_dump) ; puis migrate et commit.

    python -m unittest discover -s tests -p "test_update_migrations.py" -v
"""

import hashlib
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_generation import (
    BACKEND_PYTHON, COPIER_CLI, DEFAULT_PROJECT, PROJECT_B, REPO_ROOT, backend_python_has_psycopg,
    copier_data_args, edit_text, env_without_overrides, git_env, run_git,
)
from test_update import files_with_conflict_markers

EMAIL_LINE = "    email = models.EmailField(unique=True)\n"
REQUIRED_LINE = '    REQUIRED_FIELDS = ["username"]\n'
TEMPLATE_MIGRATION = "0002_user_telephone"
USER_VALUE = "valeur-utilisateur"
CONFLICT_MESSAGE = "Conflicting migrations detected"
FICTIVE_DATABASE_URL = "postgresql://fictif:fictif@127.0.0.1:1/fictif"  # port 1 : aucune connexion possible


def add_field_migration(field):
    return ("from django.db import migrations, models\n\n\n"
            "class Migration(migrations.Migration):\n"
            '    dependencies = [("accounts", "0001_initial")]\n'
            "    operations = [\n"
            f'        migrations.AddField(model_name="user", name="{field}", '
            "field=models.CharField(blank=True, max_length=20)),\n"
            "    ]\n")


def field_line(field):
    return f"    {field} = models.CharField(max_length=20, blank=True)\n"


def build_migration_template(test, destination):
    """Dépôt jetable du générateur : v1.0.0 (arbre de travail), v1.1.0 (+ User.telephone et sa migration)."""
    listing = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                             cwd=REPO_ROOT, capture_output=True, check=True).stdout.decode("utf-8")
    for relative in filter(None, listing.split("\0")):
        source = REPO_ROOT / relative
        if source.is_file():
            (destination / relative).parent.mkdir(parents=True, exist_ok=True)
            (destination / relative).write_bytes(source.read_bytes())
    env = git_env("false")
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "modèle v1.0.0"],
                 ["tag", "-a", "v1.0.0", "-m", "v1.0.0 (fictif)"]):
        run_git(test, args, destination, env)
    accounts = destination / "template/backend/accounts"
    edit_text(accounts / "models.py", EMAIL_LINE, EMAIL_LINE + field_line("telephone"))
    (accounts / f"migrations/{TEMPLATE_MIGRATION}.py").write_text(
        add_field_migration("telephone"), encoding="utf-8", newline="\n")
    for args in (["add", "-A"], ["commit", "-q", "-m", "modèle v1.1.0"],
                 ["tag", "-a", "v1.1.0", "-m", "v1.1.0 (fictif)"]):
        run_git(test, args, destination, env)
    return destination


def sha256_file(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class MigrationConflictChecks:
    DATA = None
    EXPECTED = DEFAULT_PROJECT

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="copier-migration-test-")
        cls.root = Path(cls._tmp.name)
        cls.template_repo = None

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def setUp(self):
        if type(self).template_repo is None:
            type(self).template_repo = build_migration_template(self, self.root / "modele")
        self.env = git_env("true")

    @property
    def is_postgresql(self):
        return self.EXPECTED["database"] == "postgresql"

    # ── Outils ───────────────────────────────────────────────────────────────

    def git(self, project, *args, check=True):
        return run_git(self, list(args), project, self.env, check=check)

    def django_env(self):
        extra = {"DATABASE_URL": FICTIVE_DATABASE_URL} if self.is_postgresql else {}
        return env_without_overrides(**extra)

    def manage(self, project, *args):
        return subprocess.run([BACKEND_PYTHON, "manage.py", *args], cwd=project / "backend", env=self.django_env(),
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)

    def user_project(self, name, anchor, field, migration_name):
        """Projet v1.0.0 + migration utilisateur dans `accounts`, validée ; appliquée et remplie (SQLite)."""
        if self.is_postgresql and not backend_python_has_psycopg():
            self.skipTest(f"psycopg absent de {BACKEND_PYTHON} : définir GENERATOR_BACKEND_PYTHON")
        project = self.root / name
        copy = subprocess.run(COPIER_CLI + ["copy", "--defaults", "--quiet", "--vcs-ref", "v1.0.0",
                                            *copier_data_args(self.DATA), str(self.template_repo), str(project)],
                              env=self.env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=600)
        self.assertEqual(copy.returncode, 0, copy.stderr[-2000:])
        self.git(project, "init", "-q")
        self.git(project, "add", "-A")
        self.git(project, "commit", "-q", "-m", "chore: génération v1.0.0")

        accounts = project / "backend/accounts"
        edit_text(accounts / "models.py", anchor, anchor + field_line(field))
        content = add_field_migration(field)
        (accounts / f"migrations/{migration_name}.py").write_text(content, encoding="utf-8", newline="\n")
        self.git(project, "add", "-A")
        self.git(project, "commit", "-q", "-m", f"feat: champ {field}")
        init = subprocess.run([sys.executable, "scripts/init_env.py"], cwd=project, env=env_without_overrides(),
                              capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(init.returncode, 0, init.stderr)

        self.state = {"migration": accounts / f"migrations/{migration_name}.py",
                      "migration_bytes": content.encode("utf-8"), "field": field}
        if not self.is_postgresql:
            migrate = self.manage(project, "migrate", "--noinput")
            self.assertEqual(migrate.returncode, 0, migrate.stderr[-2000:])
            database = project / "backend/db.sqlite3"
            with sqlite3.connect(database) as db:
                db.execute("INSERT INTO accounts_user (password, is_superuser, username, first_name, last_name, "
                           f"is_staff, is_active, date_joined, email, {field}) VALUES ('', 0, 'u1', '', '', 0, 1, "
                           f"'2026-01-01', 'u1@example.invalid', ?)", (USER_VALUE,))
            db.close()
            self.state["db_hash"] = sha256_file(database)
            self.state["applied"] = self.applied_migrations(project)
        self.assertEqual(self.git(project, "status", "--porcelain").stdout, "")
        return project

    def applied_migrations(self, project):
        with sqlite3.connect(project / "backend/db.sqlite3") as db:
            rows = db.execute("SELECT name FROM django_migrations WHERE app = 'accounts' ORDER BY id").fetchall()
        db.close()
        return [name for (name,) in rows]

    def update(self, project, conflict="inline"):
        result = subprocess.run(COPIER_CLI + ["update", "--skip-answered", "--defaults", "--conflict", conflict],
                                cwd=project, env=self.env, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=600)
        self.assertEqual(result.returncode, 0, "Copier renvoie 0 même en cas de conflit de migrations")
        return result

    def status(self, project):
        return sorted(self.git(project, "status", "--porcelain", "--untracked-files=all").stdout.splitlines())

    def rej_files(self, project):
        return sorted(p.relative_to(project).as_posix() for p in project.rglob("*.rej"))

    def assert_user_data_preserved(self, project):
        """La mise à jour ne touche jamais la base : octets, migrations appliquées et données identiques."""
        if self.is_postgresql:
            return  # aucune base locale ; le serveur PostgreSQL n'est jamais contacté par Copier
        database = project / "backend/db.sqlite3"
        self.assertEqual(sha256_file(database), self.state["db_hash"], "base modifiée par Copier")
        self.assertEqual(self.applied_migrations(project), self.state["applied"])
        with sqlite3.connect(database) as db:
            value = db.execute(f"SELECT {self.state['field']} FROM accounts_user").fetchone()
        db.close()
        self.assertEqual(value, (USER_VALUE,), "donnée utilisateur perdue")

    def assert_no_merge_migration(self, project):
        names = [p.name for p in (project / "backend/accounts/migrations").glob("*.py")]
        self.assertEqual([n for n in names if "merge" in n], [], "aucune fusion automatique")

    def assert_django_detects(self, project, expected_message):
        """`check` ne voit rien ; `makemigrations --check` (et `migrate --plan` en SQLite) échouent."""
        commands = [("makemigrations", "--check", "--dry-run")]
        if not self.is_postgresql:  # migrate --plan exige une base joignable
            commands.append(("migrate", "--plan"))
        for command in commands:
            with self.subTest(commande=" ".join(command)):
                result = self.manage(project, *command)
                self.assertNotEqual(result.returncode, 0, f"{command[0]} doit échouer")
                self.assertIn(expected_message, result.stderr + result.stdout)

    # ── Scénarios ────────────────────────────────────────────────────────────

    def test_a1_different_names_no_git_conflict_detected_by_django(self):
        project = self.user_project("a1", REQUIRED_LINE, "surnom", "0002_user_surnom")
        self.update(project)
        self.assertEqual(self.status(project), [" M .copier-answers.yml", " M backend/accounts/models.py",
                                                f"?? backend/accounts/migrations/{TEMPLATE_MIGRATION}.py"])
        self.assertEqual(files_with_conflict_markers(project), [], "aucun conflit visible par Git")
        self.assertEqual(self.rej_files(project), [])
        self.assertEqual(self.git(project, "diff", "--check", check=False).returncode, 0)
        self.assertEqual(self.state["migration"].read_bytes(), self.state["migration_bytes"],
                         "migration utilisateur intacte")
        models = (project / "backend/accounts/models.py").read_text(encoding="utf-8")
        self.assertIn(field_line("surnom"), models)
        self.assertIn(field_line("telephone"), models)
        check = self.manage(project, "check")
        self.assertEqual(check.returncode, 0, "limite : `check` ne détecte pas les conflits de migrations")
        self.assert_django_detects(project, CONFLICT_MESSAGE)
        detail = self.manage(project, "makemigrations", "--check", "--dry-run").stderr
        self.assertIn("0002_user_surnom", detail, "les deux migrations terminales sont nommées")
        self.assertIn(TEMPLATE_MIGRATION, detail)
        self.assert_user_data_preserved(project)
        self.assert_no_merge_migration(project)

    def test_b_same_name_different_content_inline_markers(self):
        project = self.user_project("b", REQUIRED_LINE, "surnom", TEMPLATE_MIGRATION)
        self.update(project)
        migration = f"backend/accounts/migrations/{TEMPLATE_MIGRATION}.py"
        self.assertIn(migration, files_with_conflict_markers(project))
        self.assertIn(migration, self.git(project, "diff", "--name-only", "--diff-filter=U").stdout.split())
        self.assertEqual(self.rej_files(project), [])
        content = self.state["migration"].read_text(encoding="utf-8")
        self.assertIn('name="surnom"', content, "version utilisateur conservée dans le conflit")
        self.assertIn('name="telephone"', content, "version du modèle proposée dans le conflit")
        self.assertIn("<<<<<<< before updating", content)
        self.assert_django_detects(project, "SyntaxError")
        self.assert_user_data_preserved(project)
        self.assert_no_merge_migration(project)


class SqliteMigrationConflictTests(MigrationConflictChecks, unittest.TestCase):
    """SQLite : migration appliquée et données réelles dans db.sqlite3."""

    def test_a2_different_names_same_zone_markers_in_models(self):
        project = self.user_project("a2", EMAIL_LINE, "surnom", "0002_user_surnom")
        self.update(project)
        self.assertEqual(files_with_conflict_markers(project), ["backend/accounts/models.py"])
        self.assertEqual(self.git(project, "diff", "--name-only", "--diff-filter=U").stdout.split(),
                         ["backend/accounts/models.py"])
        self.assertNotEqual(self.git(project, "diff", "--check", check=False).returncode, 0)
        self.assertEqual(self.rej_files(project), [])
        self.assertEqual(self.state["migration"].read_bytes(), self.state["migration_bytes"])
        self.assertTrue((project / f"backend/accounts/migrations/{TEMPLATE_MIGRATION}.py").is_file())
        self.assertEqual(self.manage(project, "check").returncode, 1, "models.py illisible : SyntaxError")
        self.assert_django_detects(project, "SyntaxError")
        self.assert_user_data_preserved(project)
        self.assert_no_merge_migration(project)

    def test_b2_same_name_same_content_no_conflict(self):
        project = self.user_project("b2", EMAIL_LINE, "telephone", TEMPLATE_MIGRATION)
        self.update(project)
        self.assertEqual(self.status(project), [" M .copier-answers.yml"])
        self.assertEqual(files_with_conflict_markers(project), [])
        self.assertEqual(self.rej_files(project), [])
        self.assertEqual(self.state["migration"].read_bytes(), self.state["migration_bytes"])
        check = self.manage(project, "makemigrations", "--check", "--dry-run")
        self.assertEqual(check.returncode, 0, check.stderr[-2000:])
        plan = self.manage(project, "migrate", "--plan")
        self.assertEqual(plan.returncode, 0, plan.stderr[-2000:])
        self.assertIn("No planned migration operations", plan.stdout)
        self.assert_user_data_preserved(project)

    def test_b_rej_mode_replaces_applied_user_migration(self):
        """MISE EN GARDE : avec --conflict rej, une migration utilisateur déjà appliquée est remplacée.

        Seuls indices : le fichier .rej, la migration existante marquée modifiée par Git et
        `makemigrations --check` ; `migrate --plan` n'annonce RIEN alors que la base diverge.
        """
        project = self.user_project("b-rej", REQUIRED_LINE, "surnom", TEMPLATE_MIGRATION)
        self.update(project, conflict="rej")
        migration = f"backend/accounts/migrations/{TEMPLATE_MIGRATION}.py"
        self.assertEqual(files_with_conflict_markers(project), [], "aucun marqueur en mode rej")
        self.assertIn(f"{migration}.rej", self.rej_files(project))
        self.assertIn('name="surnom"', (project / f"{migration}.rej").read_text(encoding="utf-8"),
                      "la version utilisateur ne survit que dans le .rej")
        content = self.state["migration"].read_text(encoding="utf-8")
        self.assertIn('name="telephone"', content)
        self.assertNotIn('name="surnom"', content, "migration utilisateur remplacée par celle du modèle")
        self.assertIn(f" M {migration}", self.status(project), "Git signale la migration existante modifiée")
        plan = self.manage(project, "migrate", "--plan")
        self.assertEqual(plan.returncode, 0)
        self.assertIn("No planned migration operations", plan.stdout,
                      "Django croit la base à jour : la colonne telephone n'existe pourtant pas")
        drift = self.manage(project, "makemigrations", "--check", "--dry-run")
        self.assertNotEqual(drift.returncode, 0, "seul makemigrations --check révèle l'écart")
        self.assertIn("surnom", drift.stdout)
        with sqlite3.connect(project / "backend/db.sqlite3") as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(accounts_user)")}
        db.close()
        self.assertIn("surnom", columns)
        self.assertNotIn("telephone", columns)
        self.assert_user_data_preserved(project)
        # Restauration manuelle documentée (étape 5) : la version utilisateur est récupérable depuis Git
        original = self.git(project, "show", f"HEAD:{migration}").stdout
        self.assertIn('name="surnom"', original)


class PostgresqlMigrationConflictTests(MigrationConflictChecks, unittest.TestCase):
    """PostgreSQL (projet B) : fichiers et détection Django sans serveur (makemigrations --check)."""
    DATA = EXPECTED = PROJECT_B


if __name__ == "__main__":
    unittest.main()
