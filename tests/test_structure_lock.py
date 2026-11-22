"""Protection des paramètres structurants pendant `copier update` / `copier recopy` (lot E2.4-B).

Mécanisme testé (copier.yml) :
  - structure_lock (question `ask: false`) : « projet|package|base » enregistré à la génération ;
  - repli `_external_data` : anciennes réponses du projet, lues seulement si le verrou est absent et
    que Copier écrit dans un projet existant (anciens projets v0.4.0 / v0.5.0) ;
  - valeur par défaut UNSET quand une valeur d'origine devrait exister : jamais de choix silencieux.

Le dépôt de modèle est un CLONE temporaire du dépôt réel (vrais tags v0.4.0 et v0.5.0), auquel
on ajoute l'état actuel sous les tags fictifs v0.99.0 puis v0.99.1 — dans le clone uniquement.
Tout refus est vérifié par l'empreinte complète du projet (fichiers ignorés, .git/index, .git/HEAD).

    python -m unittest discover -s tests -p "test_structure_lock.py" -v
"""

import hashlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

from test_generation import (
    ANSWERS_FILE, COPIER_CLI, DEFAULT_PROJECT, PROJECT_B, REPO_ROOT, env_without_overrides, git_env, run_git,
)
from test_update import tree_digest

CURRENT = "v0.99.0"   # état actuel du générateur (tag fictif, clone uniquement)
NEXT = "v0.99.1"      # version suivante fictive, sans changement structurel
OLD_RELEASES = ("v0.4.0", "v0.5.0")  # projets générés sans protection
STRUCTURAL = ("project_name", "package_name", "database")


def build_release_template(test, destination):
    """Clone du dépôt réel + état actuel (tags fictifs v0.99.0 et v0.99.1 dans le clone seulement)."""
    env = git_env("false")
    run_git(test, ["clone", "-q", str(REPO_ROOT), str(destination)], REPO_ROOT.parent, env)
    for tag in OLD_RELEASES:
        run_git(test, ["rev-parse", "--verify", f"{tag}^{{commit}}"], destination, env)
    listing = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                             cwd=REPO_ROOT, capture_output=True, check=True).stdout.decode("utf-8")
    for relative in filter(None, listing.split("\0")):
        source = REPO_ROOT / relative
        if source.is_file():
            (destination / relative).parent.mkdir(parents=True, exist_ok=True)
            (destination / relative).write_bytes(source.read_bytes())
    run_git(test, ["add", "-A"], destination, env)
    run_git(test, ["commit", "-q", "--allow-empty", "-m", "état actuel"], destination, env)
    run_git(test, ["tag", "-a", CURRENT, "-m", "fictif"], destination, env)
    (destination / "template" / "NOTE_VERSION.txt").write_text("v0.99.1\n", encoding="utf-8", newline="\n")
    run_git(test, ["add", "-A"], destination, env)
    run_git(test, ["commit", "-q", "-m", "version suivante"], destination, env)
    run_git(test, ["tag", "-a", NEXT, "-m", "fictif"], destination, env)
    return destination


def other_value(key, expected):
    return {"project_name": "autre-nom", "package_name": "autre_nom",
            "database": "sqlite" if expected["database"] == "postgresql" else "postgresql"}[key]


class StructureLockChecks:
    DATA = None
    EXPECTED = DEFAULT_PROJECT

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="copier-lock-test-")
        cls.root = Path(cls._tmp.name)
        cls.template_repo = None

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def setUp(self):
        if type(self).template_repo is None:
            type(self).template_repo = build_release_template(self, self.root / "modele")
        self.env = git_env("false")  # transition des fins de ligne v0.4.0 -> actuel : traitée en E2.7

    # ── Outils ───────────────────────────────────────────────────────────────

    @property
    def lock(self):
        return "|".join(self.EXPECTED[key] for key in STRUCTURAL)

    def data_args(self):
        return [arg for key in STRUCTURAL for arg in ("-d", f"{key}={self.EXPECTED[key]}")]

    def copier(self, cwd, *args):
        return subprocess.run(COPIER_CLI + list(args), cwd=cwd, env=self.env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=600)

    def git(self, project, *args):
        return run_git(self, list(args), project, self.env)

    def answers(self, project):
        return yaml.safe_load((project / ANSWERS_FILE).read_text(encoding="utf-8"))

    def snapshot(self, project):
        digest = tree_digest(project)
        for name in ("index", "HEAD"):
            path = project / ".git" / name
            digest[f".git/{name}"] = hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None
        return digest

    def generate(self, name, ref, *extra):
        project = self.root / name
        result = self.copier(self.root, "copy", "--defaults", "--vcs-ref", ref, *self.data_args(), *extra,
                             str(self.template_repo), str(project))
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        return project, result

    def versioned_project(self, name, ref=CURRENT):
        """Projet généré, versionné, avec fichiers locaux ignorés (.env, base, dépendances)."""
        project, _ = self.generate(name, ref)
        self.git(project, "init", "-q")
        self.git(project, "add", "-A")
        self.git(project, "commit", "-q", "-m", f"chore: génération {ref}")
        if (project / "scripts" / "init_env.py").is_file():
            subprocess.run([sys.executable, "scripts/init_env.py"], cwd=project, env=env_without_overrides(),
                           capture_output=True, check=True)
        for relative, content in {"backend/db.sqlite3": b"SQLite format 3\x00donnees",
                                  "frontend/node_modules/paquet/index.js": b"module.exports = 1\n"}.items():
            (project / relative).parent.mkdir(parents=True, exist_ok=True)
            (project / relative).write_bytes(content)
        self.assertEqual(self.git(project, "status", "--porcelain").stdout, "", "projet propre")
        return project

    def commit_answers(self, project, transform):
        path = project / ANSWERS_FILE
        path.write_text(transform(path.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")
        self.git(project, "commit", "-q", "-am", "modification manuelle des réponses")

    def assert_refused(self, project, *args, command="update", message=None):
        """La commande échoue (code non nul) sans modifier aucun fichier, ignorés et index Git compris."""
        before = self.snapshot(project)
        extra = ["--overwrite"] if command == "recopy" else []
        result = self.copier(project, command, "--skip-answered", "--defaults", *extra, *args)
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, f"{command} {' '.join(args)} aurait dû être refusé")
        after = self.snapshot(project)
        changed = sorted(p for p in before.keys() | after.keys() if before.get(p) != after.get(p))
        self.assertEqual(changed, [], "un refus ne doit modifier aucun fichier")
        if message:
            self.assertIn(message, output)
        return output

    def assert_accepted(self, project, *args, ref=None):
        result = self.copier(project, "update", "--skip-answered", "--defaults",
                             *(["--vcs-ref", ref] if ref else []), *args)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertNotIn("MissingFileWarning", result.stdout + result.stderr)
        return result

    # ── Génération neuve ─────────────────────────────────────────────────────

    def test_fresh_generation_records_lock_without_warning(self):
        project, result = self.generate("neuf", CURRENT)
        self.assertEqual(self.answers(project)["structure_lock"], self.lock)
        self.assertNotIn("MissingFileWarning", result.stdout + result.stderr)

    def test_fresh_generation_with_overwrite_in_empty_directory(self):
        empty = self.root / "vide-overwrite"
        empty.mkdir()
        project, _ = self.generate("vide-overwrite", CURRENT, "--overwrite")
        self.assertEqual(self.answers(project)["structure_lock"], self.lock)

    # ── Projet protégé (généré avec le verrou) ───────────────────────────────

    def test_protected_project_refuses_structural_changes_before_writing(self):
        project = self.versioned_project("protege")
        for key in STRUCTURAL:
            with self.subTest(parametre=key):
                self.assert_refused(project, "-d", f"{key}={other_value(key, self.EXPECTED)}",
                                    message=f"{key} est figé à « {self.EXPECTED[key]} »")
        data_file = self.root / f"data-{self.EXPECTED['database']}.yml"
        data_file.write_text(f"database: {other_value('database', self.EXPECTED)}\n", encoding="utf-8")
        with self.subTest(cas="--data-file"):
            self.assert_refused(project, "--data-file", str(data_file), message="database est figé")
        with self.subTest(cas="recopy"):
            self.assert_refused(project, "-d", f"database={other_value('database', self.EXPECTED)}",
                                command="recopy", message="database est figé")

    def test_same_values_and_normal_update_are_accepted(self):
        project = self.versioned_project("normal")
        self.assert_accepted(project, *self.data_args(), ref=CURRENT)
        self.assertEqual(self.git(project, "status", "--porcelain").stdout, "", "aucun changement")
        self.assert_accepted(project, ref=NEXT)
        self.assertEqual(self.answers(project)["_commit"], NEXT)
        self.assertEqual(self.answers(project)["structure_lock"], self.lock)

    # ── Anciens projets (v0.4.0, v0.5.0 : aucun verrou) ──────────────────────

    def test_old_projects_are_protected_from_their_first_update(self):
        for release in OLD_RELEASES:
            with self.subTest(version=release):
                project = self.versioned_project(f"ancien-{release}", ref=release)
                self.assertNotIn("structure_lock", self.answers(project))
                for key in STRUCTURAL:
                    self.assert_refused(project, "--vcs-ref", CURRENT, "-d",
                                        f"{key}={other_value(key, self.EXPECTED)}",
                                        message=f"{key} est figé à « {self.EXPECTED[key]} » pour ce projet")
                self.assert_refused(project, "--vcs-ref", CURRENT, "-d",
                                    f"database={other_value('database', self.EXPECTED)}", command="recopy",
                                    message="database est figé")
                self.assert_accepted(project, ref=CURRENT)
                answers = self.answers(project)
                self.assertEqual(answers["structure_lock"], self.lock, "verrou créé avec les valeurs d'origine")
                for key in STRUCTURAL:
                    self.assertEqual(answers[key], self.EXPECTED[key])

    # ── Réponses absentes, incomplètes ou mal formées : jamais de choix silencieux ──

    def test_missing_answers_file_is_refused(self):
        project = self.versioned_project("sans-reponses")
        self.git(project, "rm", "-q", ANSWERS_FILE)
        self.git(project, "commit", "-q", "-m", "suppression des réponses")
        self.assert_refused(project, "--vcs-ref", NEXT)

    def test_incomplete_answers_are_refused(self):
        for release in (CURRENT, OLD_RELEASES[-1]):
            with self.subTest(version=release):
                project = self.versioned_project(f"incomplet-{release}", ref=release)
                self.commit_answers(project, lambda text: "".join(
                    line for line in text.splitlines(keepends=True) if not line.startswith("database:")))
                self.assert_refused(project, "--vcs-ref", NEXT)  # aucune valeur choisie à la place
                self.assert_refused(project, "--vcs-ref", NEXT, "-d",
                                    f"database={other_value('database', self.EXPECTED)}")
                if release != CURRENT:  # sans verrou : valeur d'origine indéterminable
                    self.assert_refused(project, "--vcs-ref", NEXT, "-d", f"database={self.EXPECTED['database']}",
                                        message="Valeur d'origine de database introuvable")

    def test_malformed_answers_and_lock_are_refused(self):
        cases = {
            "YAML invalide": lambda text: text + "project_name: [non fermé\n",
            "verrou illisible": lambda text: text.replace(f"structure_lock: {self.lock}", "structure_lock: illisible"),
            "verrou incohérent": lambda text: text.replace(
                f"structure_lock: {self.lock}",
                f"structure_lock: {self.EXPECTED['project_name']}|{self.EXPECTED['package_name']}|"
                f"{other_value('database', self.EXPECTED)}"),
        }
        for label, transform in cases.items():
            with self.subTest(cas=label):
                project = self.versioned_project(f"mal-forme-{len(label)}-{label[:4]}")
                self.commit_answers(project, transform)
                self.assert_refused(project, "--vcs-ref", NEXT)


class SqliteStructureLockTests(StructureLockChecks, unittest.TestCase):
    """SQLite (valeurs par défaut)."""


class PostgresqlStructureLockTests(StructureLockChecks, unittest.TestCase):
    """PostgreSQL (projet B)."""
    DATA = EXPECTED = PROJECT_B


class CopierConfigurationTests(unittest.TestCase):
    """La protection n'utilise aucune fonctionnalité « unsafe » de Copier (pas de --trust)."""

    def test_protection_settings(self):
        config = yaml.safe_load((REPO_ROOT / "copier.yml").read_text(encoding="utf-8"))
        for unsafe in ("_tasks", "_migrations", "_jinja_extensions"):
            self.assertNotIn(unsafe, config)
        self.assertEqual(config["_external_data"], {"previous": "{{ _copier_conf.answers_file }}"})
        lock = config["structure_lock"]
        self.assertIs(lock["ask"], False, "le verrou n'est jamais demandé")
        self.assertNotIn("when", lock, "when: false empêcherait l'enregistrement du verrou")
        self.assertEqual(lock["default"], "{{ project_name }}|{{ package_name }}|{{ database }}")
        for key in STRUCTURAL:
            with self.subTest(question=key):
                self.assertIn("structure_lock is defined", config[key]["validator"])
                self.assertIn("_external_data.previous", config[key]["validator"])
                self.assertIn("{{ UNSET }}", config[key]["default"])


if __name__ == "__main__":
    unittest.main()
