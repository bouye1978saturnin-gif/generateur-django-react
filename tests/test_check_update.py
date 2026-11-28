"""Tests de scripts/check_update.py, diagnostic en lecture seule après `copier update` (lot E2.4-A).

Les scénarios réels des lots E2.2 (personnalisations, conflit inline, paramètres structurants) et
E2.3 (migrations concurrentes A1, A2, B, B2, B-rej) sont rejoués dans des dépôts temporaires, puis
le diagnostic est lancé. Chaque diagnostic vérifie :
  - le code de sortie (0 aucun problème, 1 avertissements, 2 erreurs, 3 diagnostic impossible) ;
  - qu'aucun fichier n'a changé : tous les fichiers du projet (ignorés compris : .env, base,
    dépendances), ainsi que .git/index et .git/HEAD ;
  - qu'aucun secret de backend/.env n'apparaît dans la sortie ;
  - l'absence de trace d'exception.

    python -m unittest discover -s tests -p "test_check_update.py" -v
"""

import hashlib
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from test_generation import (
    ANSWERS_FILE, BACKEND_PYTHON, COPIER_CLI, ENV_OVERRIDES, PROJECT_B, TEMPLATE_DIR, assert_not_leaked,
    copier_data_args,
    env_without_overrides, load_init_env_module,
)
from test_update import UpdateChecks, V11_VIEWS, append_text, tree_digest
from test_update_migrations import EMAIL_LINE, REQUIRED_LINE, TEMPLATE_MIGRATION, MigrationConflictChecks

EXIT_OK, EXIT_WARNING, EXIT_ERROR, EXIT_IMPOSSIBLE = 0, 1, 2, 3
SCRIPT = "scripts/check_update.py"
INCOMPLETE = "DIAGNOSTIC INCOMPLET"
INCOMPLETE_SUMMARY = "DIAGNOSTIC INCOMPLET : les conflits de migrations Django n'ont pas été vérifiés"


def without_inherited_tests(*parents):
    """Réutilise les outils des classes E2.2/E2.3 sans réexécuter leurs tests."""
    def decorate(cls):
        for parent in parents:
            for name in dir(parent):
                if name.startswith("test") and name not in cls.__dict__:
                    setattr(cls, name, None)
        return cls
    return decorate


class DiagnosticMixin:

    def snapshot(self, project):
        """Empreinte de tous les fichiers (ignorés compris) et des fichiers d'état Git."""
        digest = tree_digest(project)
        for name in ("index", "HEAD"):
            path = project / ".git" / name
            digest[f".git/{name}"] = hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None
        return digest

    def secrets(self, project):
        env_file = project / "backend" / ".env"
        if not env_file.is_file():
            return []
        values = dict(line.split("=", 1) for line in env_file.read_text(encoding="utf-8").splitlines()
                      if "=" in line and not line.startswith("#"))
        return [values[name] for name in ("SECRET_KEY", "POSTGRES_PASSWORD") if name in values]

    def diagnose(self, project, *args, python=None):
        """Lance le diagnostic et vérifie lecture seule, absence de secret et de trace d'exception."""
        env = {k: v for k, v in self.env.items() if k not in ENV_OVERRIDES and k != "PYTHONDONTWRITEBYTECODE"}
        before = self.snapshot(project)
        result = subprocess.run([sys.executable, SCRIPT, "--python", python or BACKEND_PYTHON, *args], cwd=project,
                                env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=600)
        output = result.stdout + result.stderr
        after = self.snapshot(project)
        changed = sorted(path for path in before.keys() | after.keys() if before.get(path) != after.get(path))
        self.assertEqual(changed, [], "le diagnostic ne doit modifier aucun fichier")
        self.assertNotIn("Traceback", output)
        for secret in self.secrets(project):
            assert_not_leaked(self, secret, output)
        return result.returncode, output

    def init_env(self, project, *args):
        result = subprocess.run([sys.executable, "scripts/init_env.py", *args], cwd=project,
                                env=env_without_overrides(), capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout + result.stderr


# ── Scénarios E2.2 : projet sain, mise à jour normale, conflit, paramètres structurants ──

@without_inherited_tests(UpdateChecks)
class UpdateDiagnosticChecks(DiagnosticMixin, UpdateChecks):

    def test_clean_project_without_database_is_ok_and_creates_nothing(self):
        project = self.new_project("sain")
        self.init_env(project)
        code, output = self.diagnose(project)
        self.assertEqual(code, EXIT_OK, output)
        for expected in ("[OK] Aucun fichier en conflit", "[OK] Aucun marqueur de conflit", "[OK] Aucun fichier .rej",
                         "[OK] Aucune migration existante modifiée", "[OK] Paramètres structurants inchangés",
                         "v1.0.0 (inchangée)", "[OK] Aucun conflit de migrations Django", "(code 0)"):
            self.assertIn(expected, output)
        self.assertNotIn(INCOMPLETE, output, "diagnostic Django complet")
        self.assertFalse((project / "backend" / "db.sqlite3").exists(), "aucune base ne doit être créée")
        self.assertFalse(list(project.rglob("__pycache__")), "aucun fichier .pyc ne doit être écrit")

    def test_normal_update_is_ok(self):
        """Mise à jour normale (E2.2) ; la v1.1.0 ajoute NOUVELLE_OPTION à l'exemple (E2.5)."""
        project = self.new_project("normale")
        self.customize(project)
        self.create_local_files(project)
        env_before = (project / "backend" / ".env").read_text(encoding="utf-8").splitlines()
        self.update(project)
        code, output = self.diagnose(project)
        self.assertEqual(code, EXIT_WARNING, output)
        self.assertIn("v1.0.0 -> v1.1.0", output)
        self.assertIn("[INFO] Nouvelles migrations à relire avant `migrate`", output)
        self.assertIn("backend/accounts/migrations/0002_v110.py", output)
        self.assertNotIn(INCOMPLETE, output, "diagnostic Django complet")
        self.assertIn("[AVERTISSEMENT] Variables de backend/.env.example absentes de backend/.env", output)
        self.assertIn("    - NOUVELLE_OPTION", output)
        self.assertIn("python scripts/init_env.py --add-missing", output)

        # E2.5 : ajout des variables manquantes, valeurs existantes intactes, puis diagnostic vert
        added = self.init_env(project, "--add-missing")
        self.assertIn("variables ajoutées : NOUVELLE_OPTION", added)
        env_after = (project / "backend" / ".env").read_text(encoding="utf-8").splitlines()
        position = 0  # les lignes d'origine forment une sous-séquence du résultat : rien de modifié ni déplacé
        for line in env_after:
            if position < len(env_before) and line == env_before[position]:
                position += 1
        self.assertEqual(position, len(env_before), "toutes les lignes existantes conservées, dans le même ordre")
        self.assertIn("NOUVELLE_OPTION=valeur-par-defaut", env_after)
        for secret in self.secrets(project):
            assert_not_leaked(self, secret, added)
        code, output = self.diagnose(project)
        self.assertEqual(code, EXIT_OK, output)
        self.assertIn("[OK] backend/.env contient toutes les variables de l'exemple", output)

    def test_inline_conflict_is_an_error(self):
        project = self.new_project("conflit")
        self.init_env(project)
        append_text(project / "backend/core/views.py", "\n# Modification utilisateur en fin de fichier\n")
        self.git(project, "commit", "-q", "-am", "feat: vue personnalisée")
        self.update(project)
        code, output = self.diagnose(project)
        self.assertEqual(code, EXIT_ERROR, output)
        self.assertIn("[ERREUR] Fichiers en conflit dans l'index Git", output)
        self.assertIn("[ERREUR] Marqueurs de conflit dans des fichiers", output)
        self.assertRegex(output, r"backend/core/views\.py \(ligne \d+\)")
        self.assertNotIn(V11_VIEWS, output, "le contenu des fichiers n'est jamais affiché")
        self.assertIn("(code 2)", output)

    # ── Paramètres structurants et verrou structure_lock (E2.4-B) ────────────

    @property
    def other_database(self):
        return "sqlite" if self.EXPECTED["database"] == "postgresql" else "postgresql"

    @property
    def lock(self):
        return f"{self.EXPECTED['project_name']}|{self.pkg}|{self.EXPECTED['database']}"

    def edit_answers(self, project, old, new, commit=False):
        path = project / ANSWERS_FILE
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")
        if commit:
            self.git(project, "commit", "-q", "-am", "modification manuelle des réponses")

    def test_structural_answers_change_is_an_error(self):
        """`-d` est désormais refusé par Copier ; une modification manuelle reste détectée après coup."""
        project = self.new_project("structure")
        self.init_env(project)
        refused = self.copier(project, "update", "--skip-answered", "--defaults",
                              "-d", f"database={self.other_database}", "-d", "package_name=autre_nom")
        self.assertNotEqual(refused.returncode, 0, "Copier doit refuser avant écriture (E2.4-B)")
        self.assertEqual(self.git(project, "status", "--porcelain").stdout, "")
        self.edit_answers(project, f"database: {self.EXPECTED['database']}", f"database: {self.other_database}")
        self.edit_answers(project, f"package_name: {self.pkg}", "package_name: autre_nom")
        code, output = self.diagnose(project)
        self.assertEqual(code, EXIT_ERROR, output)
        self.assertIn("[ERREUR] Paramètres structurants modifiés ou absents", output)
        self.assertIn(f"database : {self.EXPECTED['database']} -> {self.other_database}", output)
        self.assertIn(f"package_name : {self.pkg} -> autre_nom", output)
        self.assertIn("[ERREUR] Verrou structure_lock incohérent avec les réponses", output)

    def test_structure_lock_situations(self):
        """Ancien projet sans verrou, verrou créé, supprimé, incohérent, illisible, modifié (contournement)."""
        # 1. Ancien projet (verrou absent de la référence et de la copie de travail) : information
        old = self.new_project("sans-verrou")
        self.init_env(old)
        self.edit_answers(old, f"structure_lock: {self.lock}\n", "", commit=True)
        code, output = self.diagnose(old)
        self.assertEqual(code, EXIT_OK, output)
        self.assertIn("[INFO] Projet sans verrou structure_lock (généré avant cette protection)", output)

        # 2. Première mise à jour de cet ancien projet : verrou créé avec les valeurs d'origine
        self.update(old)
        self.assertIn(f"structure_lock: {self.lock}", (old / ANSWERS_FILE).read_text(encoding="utf-8"))
        self.init_env(old, "--add-missing")  # nouvelle variable de la v1.1.0 (E2.5)
        code, output = self.diagnose(old)
        self.assertEqual(code, EXIT_OK, output)
        self.assertIn("[INFO] Verrou structure_lock créé par cette mise à jour", output)

        project = self.new_project("verrou")
        self.init_env(project)
        code, output = self.diagnose(project)
        self.assertEqual(code, EXIT_OK, output)
        self.assertIn(f"[OK] Verrou structure_lock cohérent ({self.lock})", output)

        # 3. Verrou supprimé de la copie de travail
        self.edit_answers(project, f"structure_lock: {self.lock}\n", "")
        code, output = self.diagnose(project)
        self.assertEqual(code, EXIT_ERROR, output)
        self.assertIn("[ERREUR] Verrou structure_lock supprimé de .copier-answers.yml", output)
        self.git(project, "checkout", "--", ANSWERS_FILE)

        # 4. Verrou illisible
        self.edit_answers(project, f"structure_lock: {self.lock}", "structure_lock: illisible")
        code, output = self.diagnose(project)
        self.assertEqual(code, EXIT_ERROR, output)
        self.assertIn("[ERREUR] Verrou structure_lock illisible", output)
        self.assertIn("[ERREUR] Verrou structure_lock modifié depuis HEAD", output)
        self.git(project, "checkout", "--", ANSWERS_FILE)

        # 5. Verrou incohérent, même déjà validé dans Git (référence = état actuel)
        self.edit_answers(project, f"database: {self.EXPECTED['database']}", f"database: {self.other_database}",
                          commit=True)
        code, output = self.diagnose(project)
        self.assertEqual(code, EXIT_ERROR, output)
        self.assertIn("[ERREUR] Verrou structure_lock incohérent avec les réponses", output)
        self.assertNotIn("modifié depuis", output)

        # 6. Contournement délibéré : Copier l'accepte, le diagnostic le signale
        bypass = self.new_project("contournement")
        self.init_env(bypass)
        new_lock = f"{self.EXPECTED['project_name']}|{self.pkg}|{self.other_database}"
        result = self.copier(bypass, "update", "--skip-answered", "--defaults",
                             "-d", f"structure_lock={new_lock}", "-d", f"database={self.other_database}")
        self.assertEqual(result.returncode, 0, "contournement délibéré : accepté par Copier (limite documentée)")
        code, output = self.diagnose(bypass)
        self.assertEqual(code, EXIT_ERROR, output)
        self.assertIn("[ERREUR] Verrou structure_lock modifié depuis HEAD (contournement de la protection)", output)
        self.assertIn(f"{self.lock} -> {new_lock}", output)
        self.assertIn("[ERREUR] Paramètres structurants modifiés ou absents", output)

    def test_diagnostic_impossible_without_git_or_reference(self):
        project = self.new_project("reference")
        code, output = self.diagnose(project, "--ref", "reference-inexistante")
        self.assertEqual(code, EXIT_IMPOSSIBLE, output)
        self.assertIn("référence Git introuvable", output)
        no_git = self.root / "sans-git"
        result = subprocess.run(COPIER_CLI + ["copy", "--defaults", "--quiet", "--vcs-ref", "v1.0.0",
                                              *copier_data_args(self.DATA), str(self.template_repo), str(no_git)],
                                env=self.env, capture_output=True, text=True, encoding="utf-8", timeout=600)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        code, output = self.diagnose(no_git)
        self.assertEqual(code, EXIT_IMPOSSIBLE, output)
        self.assertIn("pas dans un dépôt Git", output)

    def test_unusable_interpreter_or_skip_is_a_warning(self):
        """Interpréteur inutilisable, Django introuvable, --skip-django : diagnostic INCOMPLET signalé (code 1)."""
        project = self.new_project("interpreteur")
        self.init_env(project)
        no_django = self.root / "venv-sans-django"
        venv = subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(no_django)],
                              capture_output=True, text=True, timeout=300)
        self.assertEqual(venv.returncode, 0, venv.stderr)
        no_django_python = no_django / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        cases = {
            "interpréteur inutilisable": ((), str(self.root / "python-inexistant.exe")),
            "Django introuvable": ((), str(no_django_python)),
            "--skip-django": (("--skip-django",), None),
        }
        for label, (args, python) in cases.items():
            with self.subTest(cas=label):
                code, output = self.diagnose(project, *args, python=python)
                self.assertEqual(code, EXIT_WARNING, output)
                self.assertIn(f"[AVERTISSEMENT] {INCOMPLETE} : migrations Django non vérifiées ({label})", output)
                self.assertIn(INCOMPLETE_SUMMARY, output)

    def test_untracked_rej_file_is_an_error(self):
        project = self.new_project("rej")
        self.init_env(project)
        (project / "frontend/src/App.jsx.rej").write_text("@@ -1 +1 @@\n", encoding="utf-8")
        code, output = self.diagnose(project)
        self.assertEqual(code, EXIT_ERROR, output)
        self.assertIn("[ERREUR] Fichiers .rej", output)
        self.assertIn("frontend/src/App.jsx.rej", output)


class SqliteUpdateDiagnosticTests(UpdateDiagnosticChecks, unittest.TestCase):
    """Projet SQLite (valeurs par défaut)."""


class PostgresqlUpdateDiagnosticTests(UpdateDiagnosticChecks, unittest.TestCase):
    """Projet PostgreSQL (projet B) : Django interrogé sans connexion au serveur."""
    DATA = EXPECTED = PROJECT_B


# ── Scénarios E2.3 : migrations concurrentes ─────────────────────────────────

@without_inherited_tests(MigrationConflictChecks)
class MigrationDiagnosticChecks(DiagnosticMixin, MigrationConflictChecks):

    def test_a1_django_conflict_without_git_conflict_is_an_error(self):
        project = self.user_project("a1", REQUIRED_LINE, "surnom", "0002_user_surnom")
        self.update(project)
        code, output = self.diagnose(project)
        self.assertEqual(code, EXIT_ERROR, output)
        self.assertIn("[OK] Aucun fichier en conflit dans l'index Git", output, "Git ne voit aucun conflit")
        self.assertIn("[OK] Aucun marqueur de conflit", output)
        self.assertIn("[ERREUR] Conflit de migrations Django (plusieurs migrations terminales)", output)
        self.assertIn(f"accounts : 0002_user_surnom, {TEMPLATE_MIGRATION}", output)
        self.assertIn("makemigrations --merge", output)
        self.assertNotIn("migration de fusion créée", output)
        self.assertNotIn(INCOMPLETE, output, "diagnostic Django complet")

    def test_b_same_name_conflict_is_an_error(self):
        project = self.user_project("b", REQUIRED_LINE, "surnom", TEMPLATE_MIGRATION)
        self.update(project)
        code, output = self.diagnose(project)
        self.assertEqual(code, EXIT_ERROR, output)
        migration = f"backend/accounts/migrations/{TEMPLATE_MIGRATION}.py"
        self.assertIn(f"{migration} (en conflit)", output)
        self.assertIn("[ERREUR] Marqueurs de conflit dans des fichiers", output)
        self.assertIn(f"[ERREUR] {INCOMPLETE} : Django ne démarre pas, migrations Django non vérifiées", output)
        self.assertIn(INCOMPLETE_SUMMARY, output)


class SqliteMigrationDiagnosticTests(MigrationDiagnosticChecks, unittest.TestCase):
    """SQLite : migrations appliquées et données réelles ; la base n'est jamais ouverte en écriture."""

    def test_a2_markers_in_models_are_an_error(self):
        project = self.user_project("a2", EMAIL_LINE, "surnom", "0002_user_surnom")
        self.update(project)
        code, output = self.diagnose(project)
        self.assertEqual(code, EXIT_ERROR, output)
        self.assertIn("backend/accounts/models.py", output)
        self.assertIn(f"[ERREUR] {INCOMPLETE} : Django ne démarre pas, migrations Django non vérifiées", output)
        self.assertIn("SyntaxError", output)
        self.assertIn(INCOMPLETE_SUMMARY, output)

    def test_b2_identical_migration_is_ok(self):
        project = self.user_project("b2", EMAIL_LINE, "telephone", TEMPLATE_MIGRATION)
        self.update(project)
        code, output = self.diagnose(project)
        self.assertEqual(code, EXIT_OK, output)
        self.assertNotIn(INCOMPLETE, output, "diagnostic Django complet")

    def test_b_rej_replaced_migration_is_an_error(self):
        project = self.user_project("b-rej", REQUIRED_LINE, "surnom", TEMPLATE_MIGRATION)
        self.update(project, conflict="rej")
        code, output = self.diagnose(project)
        self.assertEqual(code, EXIT_ERROR, output)
        migration = f"backend/accounts/migrations/{TEMPLATE_MIGRATION}.py"
        self.assertIn("[ERREUR] Fichiers .rej", output)
        self.assertIn(f"{migration}.rej", output)
        self.assertIn("[ERREUR] Migrations existantes (présentes dans HEAD) modifiées ou supprimées", output)
        self.assertIn(f"{migration} (modifiée)", output)
        self.assertIn("[AVERTISSEMENT] Modèles différents des migrations", output)
        self.assertIn("surnom", output)


class PostgresqlMigrationDiagnosticTests(MigrationDiagnosticChecks, unittest.TestCase):
    """PostgreSQL (projet B) : détection sans serveur."""
    DATA = EXPECTED = PROJECT_B


# ── Fonctions internes du script ─────────────────────────────────────────────

class CheckUpdateUnitTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.module = load_init_env_module(TEMPLATE_DIR / SCRIPT)

    def test_sanitize_masks_credentials(self):
        message = "connexion impossible : postgresql://utilisateur:MotDePasse123@hote:5432/base"
        cleaned = self.module.sanitize(message)
        self.assertNotIn("MotDePasse123", cleaned)
        self.assertNotIn("utilisateur:", cleaned)
        self.assertIn("postgresql://***:***@hote:5432/base", cleaned)

    def test_parse_answers(self):
        answers = self.module.parse_answers("# commentaire\n_commit: v1.1.0\napp_display_name: 'L''outil'\n"
                                            "database: postgresql\npackage_name: \"mon_projet\"\n")
        self.assertEqual(answers["_commit"], "v1.1.0")
        self.assertEqual(answers["database"], "postgresql")
        self.assertEqual(answers["package_name"], "mon_projet")

    def test_exit_codes(self):
        report = self.module.Report()
        self.assertEqual(report.exit_code(), EXIT_OK)
        report.add(self.module.INFO, "info")
        self.assertEqual(report.exit_code(), EXIT_OK)
        report.add(self.module.WARNING, "avertissement")
        self.assertEqual(report.exit_code(), EXIT_WARNING)
        report.add(self.module.ERROR, "erreur")
        self.assertEqual(report.exit_code(), EXIT_ERROR)
        self.assertEqual(self.module.EXIT_IMPOSSIBLE, EXIT_IMPOSSIBLE)

    def test_script_uses_no_forbidden_command(self):
        """Lecture seule par construction : aucune commande d'écriture n'apparaît dans le script."""
        source = (TEMPLATE_DIR / SCRIPT).read_text(encoding="utf-8")
        code_lines = "\n".join(line for line in source.splitlines() if not line.lstrip().startswith("#"))
        executable = code_lines.split('"""', 2)[2]  # hors docstring du module
        for forbidden in ('"migrate"', "'migrate'", '"--merge"', '"reset"', '"checkout"', '"restore"', '"clean"',
                          '"add"', '"commit"', '"stash"', "write_text", "write_bytes", "unlink", "rmtree",
                          "os.remove", "open("):
            self.assertNotIn(forbidden, executable, f"élément interdit dans check_update.py : {forbidden}")
        self.assertIn('"GIT_OPTIONAL_LOCKS": "0"', source)
        self.assertIn('"PYTHONDONTWRITEBYTECODE": "1"', source)
        self.assertIn("MigrationLoader(None", source, "Django interrogé sans connexion à la base")

    def test_help_documents_exit_codes(self):
        result = subprocess.run([sys.executable, str(TEMPLATE_DIR / SCRIPT), "--help"], env=env_without_overrides(),
                                capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        for expected in ("0 aucun problème", "1 avertissements", "2 erreurs", "3 diagnostic impossible"):
            self.assertIn(expected, result.stdout.replace("\n", " ").replace("  ", " "))


if __name__ == "__main__":
    unittest.main()
