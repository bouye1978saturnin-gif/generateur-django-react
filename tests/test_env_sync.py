"""Nouvelles variables d'environnement après `copier update` : scripts/init_env.py --add-missing (lot E2.5).

Chaque test travaille dans un bac à sable (copie de scripts/ et backend/.env.example d'un projet
réellement généré, SQLite ou PostgreSQL) : le projet généré partagé n'est jamais modifié.
On simule une nouvelle version du modèle en ajoutant des variables à backend/.env.example.

Garanties vérifiées : aucune ligne existante modifiée, déplacée ni supprimée (octet pour octet) ;
variables secrètes générées et jamais affichées ; insertion avant toute ligne qui référence la
variable (interpolation) ; BOM et CRLF conservés ; idempotence ; refus sans écriture (conflit,
encodage, modification concurrente, échec d'écriture) ; aucune copie de sauvegarde.

    python -m unittest discover -s tests -p "test_env_sync.py" -v
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dotenv import dotenv_values

from test_generation import (
    DEFAULT_PROJECT, INIT_ENV, PROJECT_B, TEMPLATE_DIR, active_env_values, assert_not_leaked, env_without_overrides,
    generate, init_env_sandbox, load_init_env_module,
)

# Nouvelle version fictive du modèle : variables ajoutées à backend/.env.example
NEW_VARIABLES = (
    "\n# ── Nouveautés du modèle ──\n"
    "# Hôte du service de messagerie\n"
    "SERVICE_HOTE=localhost\n"
    "# Jeton d'accès au service (secret)\n"
    "SERVICE_JETON_SECRET=remplace-par-un-jeton\n"
    "NOUVELLE_OPTION=valeur-par-defaut\n"
)
NEW_KEYS = ["SERVICE_HOTE", "SERVICE_JETON_SECRET", "NOUVELLE_OPTION"]
# Variables à configurer à la main : jamais écrites, valeur d'exemple jamais recopiée ni affichée
MANUAL_VARIABLES = {
    "STRIPE_SECRET_LIVE": ("sk_live_valeurdexemple0001", "nom sensible"),
    "API_CLIENT": ("votre-identifiant-client", "valeur factice"),
    "CACHE_URL": ("redis://app:motdepassedexemple@cache:6379/0", "mot de passe dans l'URL"),
    "JETON_SERVICE": ("aB3dE5fG7hJ9kL1mN3pQ5rS7", "valeur ressemblant à un secret"),
}
ORDINARY_EXTRA = ("LANGUE_PAR_DEFAUT", "fr-FR")
USER_LINES = (
    "\n# Réglages de l'équipe\n"
    "export EXPORTEE=valeur-exportee\n"
    "URL_SERVICE=http://${SERVICE_HOTE}:9000/api\n"
    "PERSO=valeur-personnelle\n"
)


class EnvSyncChecks:
    DATA = None
    EXPECTED = DEFAULT_PROJECT

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="copier-env-sync-")
        cls.project = Path(cls._tmp.name) / cls.EXPECTED["project_name"]
        generate(cls.project, cls.DATA)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    @property
    def is_postgresql(self):
        return self.EXPECTED["database"] == "postgresql"

    # ── Outils ───────────────────────────────────────────────────────────────

    def sandbox(self, user_lines=USER_LINES):
        """Projet initialisé (.env créé par init_env.py, puis personnalisé), modèle avec nouvelles variables."""
        tmp = tempfile.TemporaryDirectory(prefix="copier-env-sync-")
        self.addCleanup(tmp.cleanup)
        root = init_env_sandbox(self.project, Path(tmp.name) / "projet")
        self.assertEqual(self.run_init(root)[0], 0)
        env = root / "backend" / ".env"
        env.write_bytes(env.read_bytes() + user_lines.encode("utf-8"))
        example = root / "backend" / ".env.example"
        example.write_bytes(example.read_bytes() + NEW_VARIABLES.encode("utf-8"))
        return root

    def run_init(self, root, *args, env=None):
        result = subprocess.run([sys.executable, INIT_ENV, *args], cwd=root, env=env or env_without_overrides(),
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        return result.returncode, result.stdout + result.stderr

    def env_path(self, root):
        return root / "backend" / ".env"

    def backend_files(self, root):
        return sorted(p.name for p in (root / "backend").iterdir())

    def assert_no_value_printed(self, root, output):
        for name, value in active_env_values(self.env_path(root)).items():
            if len(value) >= 8 and "${" not in value:
                with self.subTest(variable=name):
                    self.assertFalse(value in output, f"la valeur de {name} ne doit jamais être affichée")

    def assert_original_lines_kept(self, before, after):
        """Retirer les lignes ajoutées redonne exactement l'original : aucune ligne modifiée ni déplacée."""
        original = before.splitlines(keepends=True)
        result = after.splitlines(keepends=True)
        position = 0
        for line in result:
            if position < len(original) and line == original[position]:
                position += 1
        self.assertEqual(position, len(original), "toutes les lignes d'origine, identiques et dans le même ordre")
        self.assertGreater(len(result), len(original), "des lignes ont été ajoutées")

    # ── Signalement par défaut ───────────────────────────────────────────────

    def test_default_mode_reports_missing_keys_without_writing(self):
        root = self.sandbox()
        env = self.env_path(root)
        before, mtime = env.read_bytes(), env.stat().st_mtime_ns
        code, output = self.run_init(root)
        self.assertEqual(code, 0, output)
        self.assertIn(f"Variables du modèle absentes de backend/.env : {', '.join(NEW_KEYS)}.", output)
        self.assertIn("python scripts/init_env.py --add-missing", output)
        self.assertIn("absentes de l'exemple (conservées, à vérifier) : EXPORTEE, URL_SERVICE, PERSO", output)
        self.assertEqual(env.read_bytes(), before)
        self.assertEqual(env.stat().st_mtime_ns, mtime, "aucune écriture sans --add-missing")
        self.assert_no_value_printed(root, output)

    # ── Ajout des variables manquantes ───────────────────────────────────────

    def test_add_missing_keeps_every_existing_line(self):
        root = self.sandbox()
        env = self.env_path(root)
        before = env.read_text(encoding="utf-8")
        values_before = active_env_values(env)
        code, output = self.run_init(root, "--add-missing")
        self.assertEqual(code, 0, output)
        self.assertIn(f"variables ajoutées : {', '.join(NEW_KEYS)}.", output)
        self.assertIn("Valeurs générées (non affichées) : SERVICE_JETON_SECRET.", output)
        after = env.read_text(encoding="utf-8")
        self.assert_original_lines_kept(before, after)
        values = active_env_values(env)
        for name in ("SECRET_KEY", "DEBUG", "PERSO", "URL_SERVICE") + (("POSTGRES_PASSWORD",) if self.is_postgresql else ()):
            self.assertTrue(values[name] == values_before[name], f"{name} inchangée")
        self.assertEqual(values["NOUVELLE_OPTION"], "valeur-par-defaut")
        self.assertEqual(values["SERVICE_HOTE"], "localhost")
        for key in NEW_KEYS + ["EXPORTEE"]:
            self.assertEqual(sum(1 for line in after.splitlines() if line.split("=", 1)[0].split()[-1:] == [key]), 1,
                             f"{key} définie une seule fois")
        self.assertIn("# Hôte du service de messagerie\nSERVICE_HOTE=localhost", after, "commentaire de l'exemple repris")
        self.assertEqual(self.backend_files(root), [".env", ".env.example"], "ni sauvegarde ni fichier temporaire")
        self.assert_no_value_printed(root, output)

    def test_new_secret_is_generated_never_copied_or_printed(self):
        secrets_seen = []
        for _ in range(2):
            root = self.sandbox()
            code, output = self.run_init(root, "--add-missing")
            self.assertEqual(code, 0, output)
            secret = active_env_values(self.env_path(root))["SERVICE_JETON_SECRET"]
            self.assertNotEqual(secret, "remplace-par-un-jeton")
            self.assertRegex(secret, r"^[A-Za-z0-9]{32}$")
            assert_not_leaked(self, secret, output)
            secrets_seen.append(secret)
        self.assertFalse(secrets_seen[0] == secrets_seen[1], "valeur différente à chaque projet")

    def test_referenced_key_is_inserted_before_its_first_use(self):
        """Interpolation : SERVICE_HOTE est utilisée par URL_SERVICE (ligne existante) ; elle doit précéder."""
        root = self.sandbox()
        self.assertEqual(dotenv_values(self.env_path(root))["URL_SERVICE"], "http://:9000/api", "avant : valeur vide")
        self.assertEqual(self.run_init(root, "--add-missing")[0], 0)
        lines = self.env_path(root).read_text(encoding="utf-8").splitlines()
        self.assertLess(lines.index("SERVICE_HOTE=localhost"), lines.index("URL_SERVICE=http://${SERVICE_HOTE}:9000/api"))
        self.assertEqual(dotenv_values(self.env_path(root))["URL_SERVICE"], "http://localhost:9000/api")

    def test_second_run_writes_nothing(self):
        root = self.sandbox()
        self.assertEqual(self.run_init(root, "--add-missing")[0], 0)
        env = self.env_path(root)
        before, mtime = env.read_bytes(), env.stat().st_mtime_ns
        code, output = self.run_init(root, "--add-missing")
        self.assertEqual(code, 0, output)
        self.assertIn("Aucune variable à ajouter", output)
        self.assertEqual(env.read_bytes(), before)
        self.assertEqual(env.stat().st_mtime_ns, mtime, "idempotence : aucune réécriture")

    def test_windows_bom_and_crlf_are_preserved(self):
        root = self.sandbox()
        env, example = self.env_path(root), root / "backend" / ".env.example"
        text = env.read_text(encoding="utf-8")
        env.write_bytes(b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode("utf-8"))
        example.write_bytes(b"\xef\xbb\xbf" + example.read_text(encoding="utf-8").replace("\n", "\r\n").encode("utf-8"))
        before = env.read_bytes()
        code, output = self.run_init(root, "--add-missing")
        self.assertEqual(code, 0, output)
        after = env.read_bytes()
        self.assertTrue(after.startswith(b"\xef\xbb\xbf"), "BOM conservé")
        self.assertEqual(after.replace(b"\r\n", b"").count(b"\n"), 0, "fins de ligne CRLF partout")
        self.assert_original_lines_kept(before[3:].decode("utf-8"), after[3:].decode("utf-8"))
        self.assertEqual(active_env_values_crlf(env)["NOUVELLE_OPTION"], "valeur-par-defaut")

    @unittest.skipUnless(os.name == "posix", "droits POSIX : non applicable sous Windows (ACL du profil)")
    def test_posix_permissions_are_preserved(self):
        root = self.sandbox()
        self.assertEqual(self.run_init(root, "--add-missing")[0], 0)
        self.assertEqual(self.env_path(root).stat().st_mode & 0o777, 0o600)

    # ── Variables à configurer à la main (politique de classification) ───────

    def test_mixed_safe_and_manual_variables(self):
        """Cas mixte : variables sûres ajoutées en une écriture ; variables sensibles ou factices signalées."""
        root = self.sandbox()
        example = root / "backend" / ".env.example"
        extra = "".join(f"{key}={value}\n" for key, (value, _) in MANUAL_VARIABLES.items())
        example.write_bytes(example.read_bytes() + (extra + "=".join(ORDINARY_EXTRA) + "\n").encode("utf-8"))
        env = self.env_path(root)
        before = env.read_text(encoding="utf-8")

        code, report = self.run_init(root)  # signalement seul : aucune écriture
        self.assertEqual(code, 0, report)
        self.assertIn("Dont à configurer à la main (valeur d'exemple jamais recopiée) :", report)
        self.assertEqual(env.read_text(encoding="utf-8"), before)

        code, output = self.run_init(root, "--add-missing")
        self.assertEqual(code, 0, "B1 : code 0 quand les ajouts sûrs ont réussi")
        expected_added = NEW_KEYS + [ORDINARY_EXTRA[0]]
        self.assertIn(f"variables ajoutées : {', '.join(expected_added)}.", output)
        listing = ", ".join(f"{key} ({reason})" for key, (_, reason) in MANUAL_VARIABLES.items())
        self.assertIn(f"Variables à configurer manuellement dans backend/.env (valeur d'exemple non recopiée) : "
                      f"{listing}.", output)
        self.assertNotIn("--add-missing", output.split("Variables à configurer manuellement")[1],
                         "pas de consigne redondante après --add-missing")
        after = env.read_text(encoding="utf-8")
        self.assert_original_lines_kept(before, after)
        values = active_env_values(env)
        self.assertEqual(values[ORDINARY_EXTRA[0]], ORDINARY_EXTRA[1], "variable ordinaire recopiée")
        for key, (value, _) in MANUAL_VARIABLES.items():
            with self.subTest(variable=key):
                self.assertNotIn(key, values, "A1 : variable manuelle jamais écrite")
                self.assertNotIn(value, after, "valeur d'exemple jamais recopiée")
                self.assertNotIn(value, output + report, "valeur d'exemple jamais affichée")
        self.assert_no_value_printed(root, output)

        # Idempotence : rien de plus à écrire, même signalement
        raw, mtime = env.read_bytes(), env.stat().st_mtime_ns
        code, again = self.run_init(root, "--add-missing")
        self.assertEqual(code, 0, again)
        self.assertEqual((env.read_bytes(), env.stat().st_mtime_ns), (raw, mtime), "aucune réécriture")
        self.assertIn(listing, again)
        self.assertNotIn("Aucune variable à ajouter", again, "les variables manuelles restent à configurer")

        # B1 : check_update continue de signaler la configuration incomplète (noms seulement)
        check_update = load_init_env_module(root / "scripts" / "check_update.py")
        diagnostic = check_update.Report()
        check_update.check_env(diagnostic)
        warnings = [item for item in diagnostic.items if item[0] == check_update.WARNING]
        self.assertEqual(len(warnings), 1)
        self.assertEqual(sorted(warnings[0][2]), sorted(MANUAL_VARIABLES))
        self.assertEqual(diagnostic.exit_code(), 1)

    # ── Refus sans écriture ──────────────────────────────────────────────────

    def test_refusals_write_nothing(self):
        cases = {
            "marqueurs de conflit dans l'exemple": lambda root: (root / "backend/.env.example").write_bytes(
                (root / "backend/.env.example").read_bytes() + b"<<<<<<< before updating\nX=1\n=======\nX=2\n>>>>>>> last update\n"),
            "exemple absent": lambda root: (root / "backend/.env.example").unlink(),
            ".env non UTF-8": lambda root: self.env_path(root).write_bytes(
                self.env_path(root).read_bytes() + b"VALEUR_LATIN1=\xe9t\xe9\n"),
        }
        for label, damage in cases.items():
            with self.subTest(cas=label):
                root = self.sandbox()
                damage(root)
                before = self.env_path(root).read_bytes()
                code, output = self.run_init(root, "--add-missing")
                self.assertEqual(code, 1, output)
                self.assertIn("Erreur :", output)
                self.assertNotIn("Traceback", output)
                self.assertEqual(self.env_path(root).read_bytes(), before, "backend/.env intact")
                self.assertNotIn(".tmp", " ".join(self.backend_files(root)))

    def test_write_failure_and_concurrent_change_leave_original_intact(self):
        root = self.sandbox()
        module = load_init_env_module(root / INIT_ENV)
        env = self.env_path(root)
        example_lines = module.read_lines(module.EXAMPLE)
        before = env.read_bytes()

        # Fichier verrouillé (éditeur ouvert sous Windows) : os.replace échoue
        with mock.patch.object(module.os, "replace", side_effect=PermissionError(13, "Permission denied")):
            with self.assertRaises(PermissionError):
                module.add_missing(example_lines)
        self.assertEqual(env.read_bytes(), before)
        self.assertEqual(self.backend_files(root), [".env", ".env.example"], "fichier temporaire supprimé")

        # Modification concurrente entre la lecture et le remplacement : refus, contenu concurrent gardé
        concurrent = before + b"AJOUT_CONCURRENT=1\n"
        real_fsync = module.os.fsync

        def fsync_then_concurrent_edit(fd):
            real_fsync(fd)
            env.write_bytes(concurrent)

        with mock.patch.object(module.os, "fsync", side_effect=fsync_then_concurrent_edit):
            with self.assertRaises(module.InitError):
                module.add_missing(example_lines)
        self.assertEqual(env.read_bytes(), concurrent, "la modification concurrente n'est pas écrasée")
        self.assertEqual(self.backend_files(root), [".env", ".env.example"])

        # Par la ligne de commande : message d'erreur sans trace ni valeur
        with mock.patch.object(module.os, "replace", side_effect=PermissionError(13, "Permission denied")), \
                mock.patch("sys.stderr") as stderr, mock.patch("sys.argv", [INIT_ENV, "--add-missing"]):
            self.assertEqual(module.main(), 1)
        message = "".join(call.args[0] for call in stderr.write.call_args_list)
        self.assertIn("écriture de backend/.env impossible", message)

    @unittest.skipUnless(os.name == "nt" and shutil.which("powershell"), "Windows PowerShell 5.1 : Windows uniquement")
    def test_runs_from_windows_powershell(self):
        root = self.sandbox()
        python = sys.executable.replace("'", "''")
        command = (f"& '{python}' scripts/init_env.py --add-missing; if ($LASTEXITCODE -ne 0) {{ exit $LASTEXITCODE }}; "
                   f"& '{python}' scripts/init_env.py --add-missing; exit $LASTEXITCODE")
        result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", command], cwd=root,
                                env=env_without_overrides(), capture_output=True, timeout=180)
        output = result.stdout.decode("utf-8", "replace") + result.stderr.decode("utf-8", "replace")
        self.assertEqual(result.returncode, 0, output)
        self.assertNotIn("Traceback", output)
        self.assertEqual(active_env_values(self.env_path(root))["NOUVELLE_OPTION"], "valeur-par-defaut")
        self.assert_no_value_printed(root, output)


class ClassificationTests(unittest.TestCase):
    """Politique de classification de --add-missing : cas positifs ET négatifs, règle par règle."""

    @classmethod
    def setUpClass(cls):
        cls.module = load_init_env_module(TEMPLATE_DIR / INIT_ENV)

    def check(self, cases, expected):
        for name, value in cases:
            with self.subTest(nom=name, valeur=value):
                self.assertEqual(self.module.classify(name, value), expected)

    def test_secret_rule_is_unchanged(self):
        self.check([("SECRET_KEY", "remplace-par-une-vraie-cle-secrete"), ("POSTGRES_PASSWORD", "x"),
                    ("STRIPE_API_KEY", "a"), ("WEBHOOK_SECRET", "a"), ("GITHUB_TOKEN", "a"),
                    ("SMTP_PASSWORD", "a")], ("secret", None))

    def test_sensitive_names(self):
        self.check([("STRIPE_SECRET_LIVE", "a"), ("API_KEY_ID", "a"), ("SENTRY_DSN", "https://x"),
                    ("SMTP_PASS", "a"), ("OAUTH_PRIVATE_PEM", "a"), ("JWT_SIGNING_ALGO", "HS256"),
                    ("AUTH_URL", "/auth"), ("SERVICE_CREDENTIALS", "a")], ("manual", "nom sensible"))
        # Segment entier uniquement : pas de faux positif sur un mot qui contient un segment sensible
        self.check([("BYPASS_CACHE", "true"), ("KEYBOARD_LAYOUT", "fr"), ("PASSAGE_MODE", "strict"),
                    ("TOKENIZER", "simple"), ("AUTHOR_NAME", "Equipe"), ("MONKEY", "1")], ("ordinary", None))

    def test_urls_with_credentials_and_interpolations(self):
        ordinary = [
            ("DATABASE_URL", "postgresql://${POSTGRES_USER}:${POSTGRES_PASSWORD}@127.0.0.1:${POSTGRES_PORT}/"
                             "${POSTGRES_DB}"),                                    # format actuel du modèle
            ("REPLICA_URL", "postgresql://app:${POSTGRES_PASSWORD}@db:5432/app"),  # utilisateur littéral seul
            ("READER_URL", "postgresql://${DB_USER}@db/app"),                       # sans mot de passe
            ("QUEUE_URL", "amqp://guest@rabbit:5672/"),                             # utilisateur seul
            ("CACHE_URL", "redis://cache:6379/0"),
            ("API_PROXY_TARGET", "http://127.0.0.1:8000"),
        ]
        self.check(ordinary, ("ordinary", None))
        manual = [
            ("REPLICA_URL", "postgresql://app:motdepasse@db/app"),
            ("PROD_DATABASE_URL", "postgresql://utilisateur:mot_de_passe@hote:5432/base"),  # format de production
            ("CACHE_URL", "redis://:motdepasse@cache:6379/0"),
            ("MIXED_URL", "postgresql://app:${PREFIX}suffixe@db/app"),                    # interpolation + littéral
            ("MIXED2_URL", "postgresql://${DB_USER}:motdepasse@db/app"),
            ("FALLBACK_URL", "postgresql://app:${POSTGRES_PASSWORD:-defaut}@db/app"),     # repli littéral
        ]
        self.check(manual, ("manual", "mot de passe dans l'URL"))

    def test_placeholder_values(self):
        placeholders = ["votre-identifiant", "your-client-id", "remplace-par-une-valeur", "Remplacer par l'URL",
                        "dev-local-uniquement-a-changer", "valeur à changer", "changeme", "CHANGE-ME", "replace-me",
                        "todo", "FIXME", "xxx", "XXXXXX", "****", "<identifiant>", "secret", "example", "exemple",
                        "https://api.example.com/v1", "http://example.org"]
        self.check([("OPTION", value) for value in placeholders], ("manual", "valeur factice"))
        legitimate = ["secret-santa", "todo-app", "xxx-large", "https://myexample.fr", "https://example.company.fr",
                      "example-app", "exemple-utilisateur", "localhost", "valeur-par-defaut", "True", "fr-FR",
                      "Europe/Paris", "changer-de-theme", "votre", "", "a-b"]
        self.check([("OPTION", value) for value in legitimate], ("ordinary", None))

    def test_token_like_values(self):
        tokens = ["sk_live_abc123", "ghp_ABCdef123", "AKIAABCDEFGHIJKLMNOP", "aB3dE5fG7hJ9kL1mN3pQ5r"]
        self.check([("OPTION", value) for value in tokens], ("manual", "valeur ressemblant à un secret"))
        ordinary = ["my-app-production-2026-v2", "abcdefghijklmnopqrstuvwxyz0123", "ABCDEFGHIJKLMNOPQRSTU1",
                    "Short1Aa", "2026-11-22T10:00:00Z"]
        self.check([("OPTION", value) for value in ordinary], ("ordinary", None))

    def test_example_value_parsing(self):
        self.assertEqual(self.module.line_value('A="votre-cle"'), "votre-cle")
        self.assertEqual(self.module.line_value("A='x y'"), "x y")
        self.assertEqual(self.module.line_value("A=valeur # commentaire"), "valeur")
        self.assertEqual(self.module.classify("A", self.module.line_value('A="changeme"')), ("manual", "valeur factice"))


def active_env_values_crlf(path):
    return {key: value for key, value in dotenv_values(path).items() if value is not None}


class SqliteEnvSyncTests(EnvSyncChecks, unittest.TestCase):
    """Projet SQLite (valeurs par défaut)."""


class PostgresqlEnvSyncTests(EnvSyncChecks, unittest.TestCase):
    """Projet PostgreSQL (projet B) : POSTGRES_PASSWORD et DATABASE_URL existants jamais modifiés."""
    DATA = EXPECTED = PROJECT_B

    def test_existing_database_settings_are_never_changed(self):
        root = self.sandbox()
        env = self.env_path(root)
        before = dotenv_values(env)
        self.assertEqual(self.run_init(root, "--add-missing")[0], 0)
        after = dotenv_values(env)
        for key in ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_PORT", "DATABASE_URL"):
            self.assertTrue(after[key] == before[key], f"{key} inchangée (interpolation comprise)")


if __name__ == "__main__":
    unittest.main()
