"""Mise à jour des projets générés avec les VRAIES versions publiées (v0.4.0, v0.5.0 : lot E2.7 ; v0.6.0 : E3.5 ter ;
v0.6.1 : préparation de v0.6.2 ; v0.6.2 : chantier 2.2).

Le dépôt de modèle est un clone temporaire du dépôt réel (vrais tags, empreintes vérifiées : RELEASES) auquel
l'état courant — y compris une version candidate non commitée — est ajouté sous le tag fictif v0.99.0, dans le
clone uniquement (voir test_structure_lock). Ce sont des simulations locales : elles ne remplacent pas la
vérification, après publication, de la mise à jour depuis l'URL GitHub.
core.autocrlf est imposé par variables d'environnement : la configuration Git n'est jamais modifiée.

Situations (audit E2.7) :
  A  projet non personnalisé ;
  B  personnalisations : composant React, réglages Django, README, variable dans .env.example et .env ;
  C  B + application Django métier (modèle, migration, données) et fichier suivi modifié.

Vérifications : le code 0 de Copier ne prouve rien ; les changements réellement apportés sont comparés,
fichier par fichier, par empreinte normalisée (`git hash-object`, sans écriture) à ceux attendus
(différence entre deux générations neuves), et les fichiers ignorés (.env, base, dépendances) octet
pour octet. Aucune réponse de .copier-answers.yml n'est jamais modifiée à la main.

Depuis v0.6.0 (projets déjà verrouillés) : idempotence (seconde mise à jour sans effet) et situation D :
lien ajouté dans Navbar.jsx, zone réécrite par la version courante ⇒ conflit détecté (marqueurs, index,
check_update.py code 2), résolu en reportant le lien dans navigation.js, puis idempotence. Pas de situation D
depuis v0.6.2 : son modèle est identique à la version courante, aucune zone de Navbar.jsx n'est réécrite.

Suite rapide : 32 scénarios (v0.4.0, v0.5.0, v0.6.0, v0.6.1, v0.6.2 × SQLite, PostgreSQL × A, B, C, et D depuis
v0.6.0) et la
source relative (`_src_path: .`, contournement documenté). Suite complète (GENERATOR_FULL=1) : variantes « autre
poste » (clone sous core.autocrlf=true : copie de travail CRLF sans .gitattributes, LF imposé par celui du
modèle depuis v0.6.0 ; attentes déclarées dans CLONE_EOL), PostgreSQL réel isolé (Docker), npm.

    python -m unittest discover -s tests -p "test_version_upgrade.py" -v
"""

import hashlib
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
    ANSWERS_FILE, BACKEND_PYTHON, COPIER_CLI, REPO_ROOT, backend_python_has_psycopg, env_without_overrides,
    free_local_port, git_env, run_git,
)
from test_documentation import command_lines
from test_structure_lock import CURRENT, NEXT as LATEST, OLD_RELEASES, build_release_template

FULL = os.getenv("GENERATOR_FULL") == "1"
POWERSHELL = shutil.which("powershell") if os.name == "nt" else None
# Versions publiées : (objet du tag annoté, commit visé), vérifiés dans le clone avant tout scénario.
# Ajouter ici chaque nouvelle version une fois publiée (jamais avant son tag).
RELEASES = {
    "v0.4.0": ("80d6508bb7eddde2ec0c70fa5fc0e7fa7f9116e4", "e8b8fb88f0ae3d7d957a962ad7b2923bf35c075b"),
    "v0.5.0": ("0cfd317aec40170ab643a133d7463409fd1db883", "a42997ef23b8ee2d043d1350ba213e93878cdfb3"),
    "v0.6.0": ("8ad4b32a05f2b909317e3dad9f052a15a6a08322", "0ce5ed438f11074bcff13368655a9b0a7d0e256f"),
    "v0.6.1": ("cfc57d8e3da446fe368f28dcabd657868ec43bda", "24e87271dc75665e5fe7cff693a91df7e0b6e1b9"),
    "v0.6.2": ("9e1712d91fc5645d42a0c274cb8b87429ef9b237", "8ec3af143646ede6ffc9d17edeb6cbbd0b445445"),
}
SOURCES = tuple(RELEASES)
# Fins de ligne attendues de la copie de travail d'un clone sous core.autocrlf=true (variante « autre poste »),
# à déclarer explicitement pour chaque version de RELEASES (aucune valeur par défaut) :
#   "crlf" : projet généré sans .gitattributes (v0.4.0, v0.5.0), Git convertit la copie de travail en CRLF ;
#   "lf"   : .gitattributes du modèle (`* text=auto eol=lf`, depuis v0.6.0), LF imposé malgré core.autocrlf.
CLONE_EOL = {"v0.4.0": "crlf", "v0.5.0": "crlf", "v0.6.0": "lf", "v0.6.1": "lf", "v0.6.2": "lf"}
CLONE_EOL_FILES = ("README.md", "frontend/src/App.jsx")
JWT_FR = "Aucun compte actif n'a été trouvé avec les identifiants fournis"
NAVBAR = "frontend/src/components/ui/Navbar.jsx"
NAVIGATION = "frontend/src/components/ui/navigation.js"
PROJECT, PACKAGE = "mon-projet", "mon_projet"
CONFLICT = re.compile(rb"^(<{7}|>{7})( |$)", re.MULTILINE)
ENV_WARNING = "[AVERTISSEMENT] Variables de backend/.env.example absentes de backend/.env"
# Contournement documenté pour un projet dont _src_path vaut « . » (lancé depuis le dossier du générateur)
WORKAROUND = "copier update --skip-answered --defaults (Resolve-Path ..\\gestion-stock).Path"
ABSOLUTE_COPY = 'copier copy "$PWD" ..\\gestion-stock'

CUSTOMIZATIONS = {  # fichier : (texte, position)
    "frontend/src/App.jsx": ("// PERSONNALISATION-REACT\n", "prepend"),
    f"backend/{PACKAGE}/settings.py": ("\n# PERSONNALISATION-DJANGO\n", "append"),
    "README.md": ("\n## Notes de l'équipe\n\nPERSONNALISATION-DOC\n", "append"),
    "backend/.env.example": ("\n# Variable d'équipe\nVARIABLE_EQUIPE=valeur-equipe\n", "append"),
}
APP_FILES = {
    "backend/catalogue/__init__.py": "",
    "backend/catalogue/migrations/__init__.py": "",
    "backend/catalogue/apps.py": "from django.apps import AppConfig\n\n\nclass CatalogueConfig(AppConfig):\n"
                                 "    default_auto_field = 'django.db.models.BigAutoField'\n    name = 'catalogue'\n",
    "backend/catalogue/models.py": "from django.db import models\n\n\nclass Produit(models.Model):\n"
                                   "    nom = models.CharField(max_length=100)\n",
    "backend/catalogue/migrations/0001_initial.py":
        "from django.db import migrations, models\n\n\nclass Migration(migrations.Migration):\n    initial = True\n"
        "    dependencies = []\n    operations = [migrations.CreateModel(name='Produit', fields=[\n"
        "        ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),\n"
        "        ('nom', models.CharField(max_length=100))])]\n",
}
NODE_MODULES_WITNESS = "frontend/node_modules/paquet-local/index.js"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normalized_files(root):
    """{chemin : contenu avec fins de ligne LF} des fichiers d'un projet fraîchement généré."""
    return {p.relative_to(root).as_posix(): p.read_bytes().replace(b"\r\n", b"\n")
            for p in root.rglob("*") if p.is_file()}


def unused_directory(root, name):
    """Chemin inexistant sous `root` : `name`, sinon `name-2`, `name-3`… (suffixe court, rien n'est supprimé).

    Les tests d'une même classe partagent `root` : sans cela, un second `copier copy` viserait un projet
    déjà généré et Copier demanderait une confirmation interactive (échec sans console).
    """
    candidate, number = root / name, 1
    while candidate.exists():
        number += 1
        candidate = root / f"{name}-{number}"
    return candidate


def edit(path, text, position):
    """Modifie un fichier en respectant ses fins de ligne (LF ou CRLF)."""
    data = path.read_bytes()
    chunk = text.replace("\n", "\r\n" if b"\r\n" in data else "\n").encode("utf-8")
    path.write_bytes(chunk + data if position == "prepend" else data + chunk)


class UpgradeChecks:
    """Scénarios de mise à jour d'un projet DATABASE, de la version source vers CURRENT."""

    DATABASE = "sqlite"

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="copier-upgrade-test-")
        cls.root = Path(cls._tmp.name)
        cls.template_repo = None
        cls.expected = {}

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def setUp(self):
        if type(self).template_repo is None:
            repo = build_release_template(self, self.root / "modele")
            for tag, (tag_object, commit) in RELEASES.items():
                self.assertEqual(self.git(repo, "cat-file", "-t", tag).strip(), "tag", f"{tag} : tag annoté attendu")
                self.assertEqual(self.git(repo, "rev-parse", tag).strip(), tag_object, f"{tag} : objet du tag publié")
                self.assertEqual(self.git(repo, "rev-parse", f"{tag}^{{commit}}").strip(), commit, f"{tag} : commit")
            type(self).template_repo = repo

    # ── Outils ───────────────────────────────────────────────────────────────

    @property
    def is_postgresql(self):
        return self.DATABASE == "postgresql"

    def git_env(self):
        return git_env("true")  # poste Windows typique (Git for Windows : core.autocrlf=true)

    def django_env(self, **extra):
        env = env_without_overrides(**extra)
        env.update({k: v for k, v in self.git_env().items() if k.startswith(("GIT_CONFIG_", "GIT_AUTHOR", "GIT_COMMITTER"))})
        return env

    def execute(self, command, cwd, env=None, timeout=900):
        result = subprocess.run(command, cwd=cwd, env=env or self.git_env(), capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=timeout)
        return result.returncode, result.stdout + result.stderr

    def git(self, project, *args):
        return run_git(self, list(args), project, self.git_env()).stdout

    def generate(self, destination, source):
        code, output = self.execute(COPIER_CLI + ["copy", "--defaults", "--quiet", "--vcs-ref", source,
                                              "-d", f"database={self.DATABASE}", str(self.template_repo),
                                              str(destination)], self.root)
        self.assertEqual(code, 0, output[-2000:])

    def expected_changes(self, source):
        """Fichiers dont le contenu diffère entre une génération neuve en `source` et en CURRENT."""
        if source not in self.expected:
            before, after = self.root / f"neuf-{source}", self.root / f"neuf-{CURRENT}-{source}"
            for destination, ref in ((before, source), (after, CURRENT)):
                if not destination.exists():
                    self.generate(destination, ref)
            old, new = normalized_files(before), normalized_files(after)
            self.expected[source] = sorted(p for p in old.keys() | new.keys() if old.get(p) != new.get(p))
            self.assertIn(ANSWERS_FILE, self.expected[source])
        return self.expected[source]

    def classify(self, project):
        """(contenus réellement changés, fichiers changés par les seules fins de ligne) par rapport à HEAD."""
        env = self.git_env()
        head = {}
        for entry in filter(None, self.git(project, "ls-tree", "-r", "-z", "HEAD").split("\0")):
            info, path = entry.split("\t", 1)
            if info.split()[1] == "blob":
                head[path] = info.split()[2]
        listing = self.git(project, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
        present = sorted({p for p in listing.split("\0") if p and (project / p).is_file()})

        def hashes(*options):
            result = subprocess.run(["git", "hash-object", "--stdin-paths", *options], cwd=project, env=env,
                                    input="\n".join(present), capture_output=True, text=True, check=True)
            return dict(zip(present, result.stdout.split()))

        normalized, raw = hashes(), hashes("--no-filters")
        real = {p for p in present if normalized[p] != head.get(p)} | {p for p in head if p not in present}
        eol_only = {p for p in present if p in head and normalized[p] == head[p] and raw[p] != head[p]}
        return sorted(real), sorted(eol_only)

    def assert_clone_line_endings(self, source, project):
        """Copie de travail d'un clone sous core.autocrlf=true : fins de ligne attendues pour `source` (CLONE_EOL)."""
        self.assertIn(source, CLONE_EOL, f"{source} : déclarer dans CLONE_EOL les fins de ligne attendues du clone")
        self.assertEqual(self.git(project, "config", "--show-scope", "--get", "core.autocrlf").split(),
                         ["command", "true"], "core.autocrlf=true imposé par le test et effectif dans le clone")
        if CLONE_EOL[source] == "crlf":
            self.assertFalse((project / ".gitattributes").exists(), f"{source} : projet généré sans .gitattributes")
            self.assertTrue(any(b"\r\n" in (project / p).read_bytes() for p in CLONE_EOL_FILES),
                            "la copie de travail du clone doit être en CRLF")
        elif CLONE_EOL[source] == "lf":
            self.assertTrue((project / ".gitattributes").is_file(), f"{source} : .gitattributes du modèle attendu")
            attributes = self.git(project, "check-attr", "text", "eol", "--", *CLONE_EOL_FILES).splitlines()
            for path in CLONE_EOL_FILES:
                self.assertIn(f"{path}: text: auto", attributes, f"{path} : règle effective text=auto")
                self.assertIn(f"{path}: eol: lf", attributes, f"{path} : règle effective eol=lf")
                self.assertNotIn(b"\r", (project / path).read_bytes(), f"{path} : copie de travail du clone en LF")
        else:
            self.fail(f"{source} : valeur inconnue dans CLONE_EOL ({CLONE_EOL[source]!r})")

    # ── Scénario ─────────────────────────────────────────────────────────────

    def prepare(self, source, situation, clone=False):
        """Projet généré en `source`, versionné, personnalisé selon `situation` ; renvoie son état initial."""
        origin = unused_directory(self.root, f"{source}-{situation}-{'clone' if clone else 'direct'}")
        self.generate(origin, source)
        self.git(origin, "init", "-q")
        self.git(origin, "add", "-A")
        self.git(origin, "commit", "-q", "-m", "chore: génération initiale")
        if (origin / "scripts" / "init_env.py").is_file():  # v0.5.0 : init_env.py
            code, output = self.execute([sys.executable, "scripts/init_env.py"], origin, env_without_overrides())
            self.assertEqual(code, 0, output)
        else:  # v0.4.0 : méthode manuelle documentée à l'époque (copie de l'exemple, puis SECRET_KEY)
            text = (origin / "backend" / ".env.example").read_text(encoding="utf-8")
            text = text.replace("SECRET_KEY=remplace-par-une-vraie-cle-secrete", f"SECRET_KEY={secrets.token_urlsafe(64)}")
            (origin / "backend" / ".env").write_text(text, encoding="utf-8", newline="\n")
        if situation in ("B", "C"):
            for relative, (text, position) in CUSTOMIZATIONS.items():
                edit(origin / relative, text, position)
            with open(origin / "backend" / ".env", "a", encoding="utf-8", newline="\n") as handle:
                handle.write("VARIABLE_LOCALE=valeur-locale\n")
        if situation == "C":
            for relative, content in APP_FILES.items():
                (origin / relative).parent.mkdir(parents=True, exist_ok=True)
                (origin / relative).write_text(content, encoding="utf-8", newline="\n")
            settings = origin / "backend" / PACKAGE / "settings.py"
            text = settings.read_bytes().decode("utf-8")
            newline = "\r\n" if "\r\n" in text else "\n"
            settings.write_bytes(text.replace(f'    "core",{newline}', f'    "core",{newline}    "catalogue",{newline}', 1)
                                 .encode("utf-8"))
            edit(origin / "backend" / "core" / "views.py", "\n# EVOLUTION-METIER\n", "append")
        if situation in ("B", "C"):
            self.git(origin, "add", "-A")
            self.git(origin, "commit", "-q", "-m", "feat: personnalisations")

        project = origin
        if clone:  # autre poste : nouvelle copie de travail (core.autocrlf=true ; fins de ligne : CLONE_EOL)
            project = self.root / f"{origin.name}-poste"
            run_git(self, ["clone", "-q", str(origin), str(project)], self.root, self.git_env())
            shutil.copy2(origin / "backend" / ".env", project / "backend" / ".env")
            self.assert_clone_line_endings(source, project)
        witness = project / NODE_MODULES_WITNESS
        witness.parent.mkdir(parents=True, exist_ok=True)
        witness.write_bytes(b"module.exports = 'dependance locale'\n")
        if not self.is_postgresql:
            code, output = self.execute([BACKEND_PYTHON, "manage.py", "migrate", "--noinput"], project / "backend",
                                    self.django_env())
            self.assertEqual(code, 0, output[-2000:])
            with sqlite3.connect(project / "backend" / "db.sqlite3") as db:
                db.execute("INSERT INTO accounts_user (password, is_superuser, username, first_name, last_name, "
                           "is_staff, is_active, date_joined, email) VALUES ('', 0, 'temoin', '', '', 0, 1, "
                           "'2026-01-01', 'temoin@example.invalid')")
                if situation == "C":
                    db.execute("INSERT INTO catalogue_produit (nom) VALUES ('produit-temoin')")
            db.close()
        self.assertEqual(self.git(project, "status", "--porcelain"), "", "projet propre avant la mise à jour")
        ignored = {p: sha(project / p) for p in ("backend/.env", NODE_MODULES_WITNESS) +
                   (() if self.is_postgresql else ("backend/db.sqlite3",))}
        answers = yaml.safe_load(self.git(project, "show", f"HEAD:{ANSWERS_FILE}"))
        return project, ignored, answers

    def update_and_verify(self, source, situation, project, ignored, answers, clone=False):
        code, output = self.execute(COPIER_CLI + ["update", "--skip-answered", "--defaults", "--vcs-ref", CURRENT], project)
        self.assertEqual(code, 0, output[-2000:])

        # 1. Aucun conflit (le code 0 de Copier ne suffit pas)
        self.assertEqual(self.git(project, "ls-files", "-u"), "", "aucun fichier en conflit")
        markers = [p.relative_to(project).as_posix() for p in project.rglob("*") if p.is_file()
                   and not {".git", "node_modules"} & set(p.relative_to(project).parts) and CONFLICT.search(p.read_bytes())]
        self.assertEqual(markers, [], "aucun marqueur de conflit")
        self.assertEqual(list(project.rglob("*.rej")), [], "aucun fichier .rej")

        # 2. Contenus réellement changés = changements apportés par le modèle, et rien d'autre
        real, eol_only = self.classify(project)
        expected = self.expected_changes(source)
        self.assertEqual(real, expected, "contenus modifiés différents des changements du modèle")
        if not clone:
            self.assertEqual(eol_only, [], "aucune modification due aux seules fins de ligne")

        # 3. Personnalisations, fichiers utilisateur, migrations métier
        read = lambda relative: (project / relative).read_bytes().decode("utf-8")  # noqa: E731
        if situation in ("B", "C"):
            for relative, (text, _) in CUSTOMIZATIONS.items():
                with self.subTest(personnalisation=relative):
                    self.assertIn(text.strip().splitlines()[-1], read(relative))
            self.assertIn("## Mettre à jour un projet généré", read("README.md"), "nouveauté du modèle appliquée")
        if situation == "C":
            for relative, content in APP_FILES.items():
                with self.subTest(fichier_metier=relative):
                    self.assertEqual(read(relative).replace("\r\n", "\n"), content)
            self.assertIn('"catalogue"', read(f"backend/{PACKAGE}/settings.py"))
            self.assertIn("# EVOLUTION-METIER", read("backend/core/views.py"))
        self.assert_current_features(project)

        # 4. Fichiers ignorés intacts (variables d'environnement, base, dépendances)
        for relative, digest in ignored.items():
            with self.subTest(fichier_ignore=relative):
                self.assertEqual(sha(project / relative), digest)

        # 5. Réponses : seule la version change ; le verrou est créé avec les valeurs d'origine
        after = yaml.safe_load(read(ANSWERS_FILE))
        self.assertEqual(after["_commit"], CURRENT)
        self.assertEqual(after["structure_lock"], f"{PROJECT}|{PACKAGE}|{self.DATABASE}")
        if source in OLD_RELEASES:  # projet généré sans verrou : créé par la mise à jour
            self.assertNotIn("structure_lock", answers)
        else:  # v0.6.0 et suivantes : verrou déjà présent, inchangé
            self.assertEqual(answers["structure_lock"], after["structure_lock"])
        self.assertEqual({k: v for k, v in after.items() if k not in ("_commit", "structure_lock")},
                         {k: v for k, v in answers.items() if k not in ("_commit", "structure_lock")})

        # 6. Diagnostic, puis variables d'environnement
        denv = self.django_env()
        code, output = self.execute([BACKEND_PYTHON, "scripts/check_update.py"], project, denv)
        problems = [line for line in output.splitlines() if line.startswith(("[ERREUR]", "[AVERTISSEMENT]"))]
        if situation == "A":
            self.assertEqual((code, problems), (0, []), output[-3000:])
        else:  # la variable ajoutée par l'utilisateur à .env.example manque dans son .env : signalée
            self.assertEqual((code, problems), (1, [ENV_WARNING]), output[-3000:])
            self.assertIn("VARIABLE_EQUIPE", output)
        env_before = read("backend/.env").splitlines()
        code, output = self.execute([sys.executable, "scripts/init_env.py", "--add-missing"], project, env_without_overrides())
        self.assertEqual(code, 0, output)
        env_after = read("backend/.env").splitlines()
        position = 0
        for line in env_after:
            if position < len(env_before) and line == env_before[position]:
                position += 1
        self.assertEqual(position, len(env_before), "toutes les lignes de backend/.env conservées")
        if situation != "A":
            self.assertIn("VARIABLE_EQUIPE=valeur-equipe", env_after)
            self.assertIn("VARIABLE_LOCALE=valeur-locale", env_after)
        code, output = self.execute([BACKEND_PYTHON, "scripts/check_update.py"], project, denv)
        self.assertEqual(code, 0, output[-3000:])

        # 7. Django : configuration, migrations et données
        for command in (["check"], ["makemigrations", "--check", "--dry-run"]):
            code, output = self.execute([BACKEND_PYTHON, "manage.py", *command], project / "backend", denv)
            self.assertEqual(code, 0, f"{command} : {output[-2000:]}")
        if not self.is_postgresql:
            code, output = self.execute([BACKEND_PYTHON, "manage.py", "migrate", "--plan"], project / "backend", denv)
            self.assertEqual(code, 0, output[-2000:])
            self.assertIn("No planned migration operations", output)
            with sqlite3.connect(project / "backend" / "db.sqlite3") as db:
                self.assertEqual(db.execute("SELECT count(*) FROM accounts_user WHERE username = 'temoin'").fetchone()[0], 1)
                if situation == "C":
                    self.assertEqual(db.execute("SELECT nom FROM catalogue_produit").fetchall(), [("produit-temoin",)])
            db.close()
        return real, eol_only

    def assert_current_features(self, project):
        """Nouveautés de la version courante présentes : traduction JWT (P5), navigation responsive (P6),
        profil enregistré champ par champ (C3), bouton désactivé pendant le chargement (C4), fin de session (S1),
        renouvellement périmé ignoré (S2), identité de session par onglet (S3, nouveau fichier sessionIdentity.js) et
        enregistrement unique de session sous verrou entre onglets (S4, nouveaux fichiers multiTab*.js)."""
        read = lambda relative: (project / relative).read_bytes().decode("utf-8")  # noqa: E731
        self.assertIn('    "rest_framework_simplejwt",', read(f"backend/{PACKAGE}/settings.py"))
        self.assertIn("export function navigationLinks", read(NAVIGATION))
        self.assertIn("navigationLinks(isAuthenticated)", read(NAVBAR))
        self.assertIn("instance.save(update_fields=changed)", read("backend/accounts/serializers.py"))
        self.assertIn("{...buttonStateProps({ loading, disabled })}", read("frontend/src/components/ui/Button.jsx"))
        self.assertIn("await revoke(closeSession())", read("frontend/src/features/auth/session.js"))
        self.assertIn("const changed = sessionError(original, record)", read("frontend/src/api/client.js"))
        self.assertIn("export const SESSION_KEY = 'auth_session'", read("frontend/src/api/sessionIdentity.js"))
        self.assertIn("export function watchSessionChanges", read("frontend/src/api/sessionIdentity.js"))
        self.assertIn("watchSessionChanges(window, () => settleSessionChange().finally(() => window.location.reload()))",
                      read("frontend/src/features/auth/AuthContext.jsx"))
        self.assertIn("export function identityViolations", read("frontend/src/api/multiTabHarness.js"))
        probe = ("from django.utils import translation; translation.activate('fr'); "
                 "print('JWT', translation.gettext('No active account found with the given credentials'))")
        code, output = self.execute([BACKEND_PYTHON, "manage.py", "shell", "-c", probe], project / "backend",
                                    self.django_env(PYTHONIOENCODING="utf-8"))
        self.assertEqual(code, 0, output[-2000:])
        self.assertIn(f"JWT {JWT_FR}", output, "message d'erreur JWT traduit")

    def assert_idempotent(self, project):
        """Après commit, une seconde mise à jour vers la même version ne change rien."""
        self.git(project, "add", "-A")
        self.git(project, "commit", "-q", "-m", "chore: mise à jour du modèle")
        head = self.git(project, "rev-parse", "HEAD")
        code, output = self.execute(COPIER_CLI + ["update", "--skip-answered", "--defaults", "--vcs-ref", CURRENT], project)
        self.assertEqual(code, 0, output[-2000:])
        self.assertEqual(self.git(project, "status", "--porcelain"), "", "seconde mise à jour sans effet")
        self.assertEqual(self.git(project, "rev-parse", "HEAD"), head)

    def scenario(self, source, situation):
        project, ignored, answers = self.prepare(source, situation)
        self.update_and_verify(source, situation, project, ignored, answers)
        if source not in OLD_RELEASES:
            self.assert_idempotent(project)

    # ── Suite rapide : 5 versions × 3 situations ─────────────────────────────

    def test_v0_4_0_a_unmodified(self):
        self.scenario("v0.4.0", "A")

    def test_v0_4_0_b_customized(self):
        self.scenario("v0.4.0", "B")

    def test_v0_4_0_c_business(self):
        self.scenario("v0.4.0", "C")

    def test_v0_5_0_a_unmodified(self):
        self.scenario("v0.5.0", "A")

    def test_v0_5_0_b_customized(self):
        self.scenario("v0.5.0", "B")

    def test_v0_5_0_c_business(self):
        self.scenario("v0.5.0", "C")

    def test_v0_6_0_a_unmodified(self):
        self.scenario("v0.6.0", "A")

    def test_v0_6_0_b_customized(self):
        self.scenario("v0.6.0", "B")

    def test_v0_6_0_c_business(self):
        self.scenario("v0.6.0", "C")

    def test_v0_6_1_a_unmodified(self):
        self.scenario("v0.6.1", "A")

    def test_v0_6_1_b_customized(self):
        self.scenario("v0.6.1", "B")

    def test_v0_6_1_c_business(self):
        self.scenario("v0.6.1", "C")

    def test_v0_6_2_a_unmodified(self):
        self.scenario("v0.6.2", "A")

    def test_v0_6_2_b_customized(self):
        self.scenario("v0.6.2", "B")

    def test_v0_6_2_c_business(self):
        self.scenario("v0.6.2", "C")

    def test_v0_6_0_d_navbar_conflict_resolved(self):
        """Lien ajouté dans Navbar.jsx v0.6.0 (zone réécrite) : conflit détecté, résolu, données et .env intacts."""
        source = "v0.6.0"
        project, ignored, answers = self.prepare(source, "C")
        navbar = project / NAVBAR
        text = navbar.read_bytes().decode("utf-8")
        newline = "\r\n" if "\r\n" in text else "\n"
        anchor = f"                Tableau de bord{newline}              </Link>{newline}"
        self.assertEqual(text.count(anchor), 1, "repère du lien « Tableau de bord » (Navbar v0.6.0)")
        link = (f'              <Link to="/catalogue" className="text-sm text-gray-600 hover:text-gray-900">{newline}'
                f"                Catalogue{newline}              </Link>{newline}")
        navbar.write_bytes(text.replace(anchor, anchor + link).encode("utf-8"))
        self.git(project, "commit", "-q", "-am", "feat: lien vers le catalogue")

        code, output = self.execute(COPIER_CLI + ["update", "--skip-answered", "--defaults", "--vcs-ref", CURRENT], project)
        self.assertEqual(code, 0, "Copier ne signale pas le conflit par son code de retour")

        # Détection : marqueurs, index Git et diagnostic, uniquement sur Navbar.jsx
        self.assertEqual(self.git(project, "diff", "--name-only", "--diff-filter=U").split(), [NAVBAR])
        markers = [p.relative_to(project).as_posix() for p in project.rglob("*") if p.is_file()
                   and not {".git", "node_modules"} & set(p.relative_to(project).parts) and CONFLICT.search(p.read_bytes())]
        self.assertEqual(markers, [NAVBAR])
        denv = self.django_env()
        code, output = self.execute([BACKEND_PYTHON, "scripts/check_update.py"], project, denv)
        self.assertEqual(code, 2, f"conflit signalé par le diagnostic\n{output[-3000:]}")
        for relative, digest in ignored.items():
            with self.subTest(fichier_ignore=relative):
                self.assertEqual(sha(project / relative), digest)

        # Résolution adaptée à CE cas : la v0.6.1 déplace les liens dans navigation.js. On garde le Navbar.jsx du
        # modèle et on y reporte le lien de l'utilisateur (garder les deux côtés dupliquerait la navigation).
        self.expected_changes(source)  # génère la version courante neuve de référence
        reference = self.root / f"neuf-{CURRENT}-{source}"
        navbar.write_bytes((reference / NAVBAR).read_bytes())
        navigation = project / NAVIGATION
        nav_text = navigation.read_bytes().decode("utf-8")
        before = "return [{ to: '/dashboard', label: 'Tableau de bord' }]"
        self.assertEqual(nav_text.count(before), 1)
        navigation.write_bytes(nav_text.replace(
            before, "return [{ to: '/dashboard', label: 'Tableau de bord' }, { to: '/catalogue', label: 'Catalogue' }]")
            .encode("utf-8"))
        self.git(project, "add", NAVBAR, NAVIGATION)

        self.assertEqual(self.git(project, "diff", "--name-only", "--diff-filter=U"), "")
        self.assertFalse(CONFLICT.search(navbar.read_bytes()))
        self.assertIn("'/catalogue'", navigation.read_bytes().decode("utf-8"), "personnalisation reportée")
        self.assert_current_features(project)
        read = lambda relative: (project / relative).read_bytes().decode("utf-8")  # noqa: E731
        self.assertIn('"catalogue"', read(f"backend/{PACKAGE}/settings.py"))
        for relative, content in APP_FILES.items():
            with self.subTest(fichier_metier=relative):
                self.assertEqual(read(relative).replace("\r\n", "\n"), content)
        after = yaml.safe_load(read(ANSWERS_FILE))
        self.assertEqual(after["_commit"], CURRENT)
        self.assertEqual({k: v for k, v in after.items() if k != "_commit"},
                         {k: v for k, v in answers.items() if k != "_commit"}, "paramètres structurants inchangés")
        code, output = self.execute([sys.executable, "scripts/init_env.py", "--add-missing"], project, env_without_overrides())
        self.assertEqual(code, 0, output)
        code, output = self.execute([BACKEND_PYTHON, "scripts/check_update.py"], project, denv)
        self.assertEqual(code, 0, output[-3000:])
        for command in (["check"], ["makemigrations", "--check", "--dry-run"]):
            code, output = self.execute([BACKEND_PYTHON, "manage.py", *command], project / "backend", denv)
            self.assertEqual(code, 0, f"{command} : {output[-2000:]}")
        if not self.is_postgresql:
            code, output = self.execute([BACKEND_PYTHON, "manage.py", "migrate", "--plan"], project / "backend", denv)
            self.assertIn("No planned migration operations", output)
            with sqlite3.connect(project / "backend" / "db.sqlite3") as db:
                self.assertEqual(db.execute("SELECT count(*) FROM accounts_user WHERE username = 'temoin'").fetchone()[0], 1)
                self.assertEqual(db.execute("SELECT nom FROM catalogue_produit").fetchall(), [("produit-temoin",)])
            db.close()
        self.assert_idempotent(project)
        self.assertIn("'/catalogue'", navigation.read_bytes().decode("utf-8"), "personnalisation conservée")

    # ── Suite complète : autre poste (clone, core.autocrlf=true ; fins de ligne attendues : CLONE_EOL) ──

    @unittest.skipUnless(FULL, "variantes « autre poste » (CRLF) : suite complète uniquement (GENERATOR_FULL=1)")
    def test_other_workstation_crlf_working_copy(self):
        """Clone en CRLF : modifications apparentes, commit limité aux vrais changements ; clone LF : aucune."""
        for source in SOURCES:
            for situation in ("A", "C"):
                with self.subTest(version=source, situation=situation):
                    project, ignored, answers = self.prepare(source, situation, clone=True)
                    real, eol_only = self.update_and_verify(source, situation, project, ignored, answers, clone=True)
                    status = self.git(project, "status", "--porcelain").splitlines()
                    phantom = [line[3:] for line in status if line[3:] not in real]
                    if CLONE_EOL[source] == "crlf":
                        self.assertTrue(phantom, "git status affiche des modifications apparentes (documenté)")
                        if situation == "C":  # fichiers de l'utilisateur non réécrits par Copier : restent en CRLF
                            self.assertTrue(eol_only, "fichiers de l'utilisateur en CRLF, contenu inchangé (documenté)")
                    else:  # .gitattributes (eol=lf) : aucune modification apparente due aux fins de ligne
                        self.assertEqual(phantom, [], "aucune modification apparente due aux fins de ligne")
                        self.assertEqual(eol_only, [], "aucun fichier modifié par les seules fins de ligne")
                    self.git(project, "add", "-A")
                    staged = sorted(self.git(project, "diff", "--cached", "--name-only").split())
                    self.assertEqual(staged, real, "l'index ne contient que les vrais changements")
                    self.git(project, "commit", "-q", "-m", "chore: mise à jour du modèle")
                    committed = sorted(self.git(project, "diff-tree", "--no-commit-id", "--name-only", "-r",
                                                "HEAD").split())
                    self.assertEqual(committed, real, "le commit n'enregistre que les vrais changements")
                    self.assertEqual(self.git(project, "status", "--porcelain"), "", "copie de travail propre")
                    for line in self.git(project, "ls-files", "--eol").splitlines():
                        if not line.endswith(".png"):
                            self.assertRegex(line, r"^i/(lf|none) ", "index entièrement en LF")
                            if CLONE_EOL[source] == "lf":
                                self.assertRegex(line, r"^i/(lf|none) +w/(lf|none) ", "copie de travail finale en LF")

    @unittest.skipUnless(FULL, "npm : suite complète uniquement (GENERATOR_FULL=1)")
    def test_frontend_after_update(self):
        npm = shutil.which("npm")
        if npm is None:
            self.skipTest("npm introuvable : vérifications React NON exécutées")
        source = SOURCES[0] if self.is_postgresql else SOURCES[1]
        project, ignored, answers = self.prepare(source, "B")
        self.update_and_verify(source, "B", project, ignored, answers)
        for command in (["ci", "--no-audit", "--no-fund"], ["run", "lint"], ["run", "build"], ["test"]):
            code, output = self.execute([npm, *command], project / "frontend")
            self.assertEqual(code, 0, f"npm {' '.join(command)} : {output[-2000:]}")


class SqliteUpgradeTests(UpgradeChecks, unittest.TestCase):
    """Projets SQLite v0.4.0 et v0.5.0 vers la version courante."""
    DATABASE = "sqlite"


class PostgresqlUpgradeTests(UpgradeChecks, unittest.TestCase):
    """Projets PostgreSQL v0.4.0 et v0.5.0 (Django interrogé sans serveur ; base réelle : suite complète)."""
    DATABASE = "postgresql"

    def setUp(self):
        super().setUp()
        if not backend_python_has_psycopg():
            self.skipTest(f"psycopg absent de {BACKEND_PYTHON} : définir GENERATOR_BACKEND_PYTHON")

    @unittest.skipUnless(FULL, "PostgreSQL réel : suite complète uniquement (GENERATOR_FULL=1)")
    def test_real_postgresql_business_data_survive_update(self):
        """Base PostgreSQL réelle dans un projet Compose jetable dont l'isolation est vérifiée AVANT écriture."""
        docker = shutil.which("docker")
        if docker is None or subprocess.run([docker, "info"], capture_output=True, timeout=60).returncode != 0:
            self.skipTest("Docker indisponible : PostgreSQL réel NON exécuté")
        for source in SOURCES:
            with self.subTest(version=source):
                project, ignored, answers = self.prepare(source, "C")
                env = self.django_env(COMPOSE_PROJECT_NAME=f"copier-upgrade-{secrets.token_hex(4)}",
                                      POSTGRES_PORT=str(free_local_port()))
                compose = [docker, "compose", "--env-file", "backend/.env"]
                self.assert_isolated(docker, compose, project, env)
                self.addCleanup(subprocess.run, compose + ["down", "-v", "--remove-orphans"], cwd=project, env=env,
                                capture_output=True, timeout=300)
                before_inventory = self.inventory(docker)
                code, output = self.execute(compose + ["up", "-d", "--wait"], project, env)
                self.assertEqual(code, 0, output[-2000:])
                manage = [BACKEND_PYTHON, "manage.py"]
                for args in (["migrate", "--noinput"],
                             ["shell", "-c", "from accounts.models import User; from catalogue.models import Produit; "
                                             "User.objects.create(email='temoin@example.invalid', username='temoin'); "
                                             "Produit.objects.create(nom='produit-temoin')"]):
                    code, output = self.execute(manage + args, project / "backend", env)
                    self.assertEqual(code, 0, output[-2000:])

                self.update_and_verify(source, "C", project, ignored, answers)

                code, output = self.execute(manage + ["migrate", "--plan"], project / "backend", env)
                self.assertEqual(code, 0, output[-2000:])
                self.assertIn("No planned migration operations", output)
                probe = ("from accounts.models import User; from catalogue.models import Produit; "
                         "print('DONNEES', User.objects.filter(username='temoin').count(), "
                         "list(Produit.objects.values_list('nom', flat=True)))")
                code, output = self.execute(manage + ["shell", "-c", probe], project / "backend", env)
                self.assertEqual(code, 0, output[-2000:])
                self.assertIn("DONNEES 1 ['produit-temoin']", output, "données conservées")

                code, output = self.execute(compose + ["down", "-v", "--remove-orphans"], project, env)
                self.assertEqual(code, 0, output[-2000:])
                after_inventory = self.inventory(docker)
                for kind in ("conteneurs", "volumes"):
                    self.assertTrue(before_inventory[kind] <= after_inventory[kind],
                                    f"aucune ressource préexistante ({kind}) supprimée")
                    leftovers = [r for r in after_inventory[kind] if env["COMPOSE_PROJECT_NAME"] in r]
                    self.assertEqual(leftovers, [], f"ressources ({kind}) du projet jetable supprimées")

    def assert_isolated(self, docker, compose, project, env):
        """Arrête le test AVANT toute écriture Docker si l'isolation n'est pas prouvée."""
        result = subprocess.run(compose + ["config", "--format", "json"], cwd=project, env=env, capture_output=True,
                                text=True, timeout=120)
        self.assertEqual(result.returncode, 0, "docker compose config a échoué")
        config = json.loads(result.stdout)  # contient le mot de passe de test : jamais affiché
        name = env["COMPOSE_PROJECT_NAME"]
        if config.get("name") != name:
            self.fail("isolation non prouvée : nom de projet Compose effectif inattendu ; test arrêté")
        for volume_name, volume in (config.get("volumes") or {}).items():
            if volume.get("external") or not str(volume.get("name", "")).startswith(f"{name}_"):
                self.fail(f"isolation non prouvée : volume {volume_name} externe ou partagé ; test arrêté")
        for service in config["services"].values():
            for mount in service.get("volumes", []):
                if mount.get("type") != "volume":
                    self.fail("isolation non prouvée : montage bind présent ; test arrêté")
        existing = self.inventory(docker)
        if any(name in resource for kind in existing.values() for resource in kind):
            self.fail("isolation non prouvée : des ressources de ce projet existent déjà ; test arrêté")

    @staticmethod
    def inventory(docker):
        def names(*args):
            return set(subprocess.run([docker, *args], capture_output=True, text=True, timeout=60).stdout.split())
        return {"conteneurs": names("ps", "-a", "--format", "{{.Names}}"), "volumes": names("volume", "ls", "-q")}


class UnusedDirectoryTests(unittest.TestCase):
    """Non-régression E2.8 : deux préparations aux mêmes paramètres n'utilisent jamais le même dossier."""

    def test_successive_preparations_use_distinct_new_directories(self):
        with tempfile.TemporaryDirectory(prefix="copier-dir-test-") as tmp:
            root = Path(tmp)
            name = "v0.4.0-B-direct"
            first = unused_directory(root, name)
            self.assertEqual(first, root / name)
            first.mkdir()  # comme copier copy lors de la première préparation
            (first / "temoin.txt").write_text("premier projet", encoding="utf-8")
            second = unused_directory(root, name)
            self.assertEqual(second, root / f"{name}-2")
            self.assertFalse(second.exists())
            second.mkdir()
            self.assertEqual(unused_directory(root, name), root / f"{name}-3")
            # Rien n'est supprimé ni modifié pour résoudre la collision
            self.assertEqual((first / "temoin.txt").read_text(encoding="utf-8"), "premier projet")


class RelativeSourcePathTests(unittest.TestCase):
    """`_src_path` relatif : échec reproduit, contournement DOCUMENTÉ exécuté par PowerShell 5.1."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="copier-src-path-test-")
        cls.root = Path(cls._tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def ps(self, command, cwd, env):
        """Commande documentée exécutée par powershell.exe (copier -> interpréteur des tests)."""
        script = command.replace("copier ", f"& '{sys.executable}' -m copier ", 1) + "; exit $LASTEXITCODE"
        result = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", script], cwd=cwd, env=env,
                                capture_output=True, timeout=900)
        return result.returncode, result.stdout.decode("utf-8", "replace") + result.stderr.decode("utf-8", "replace")

    def snapshot(self, project):
        files = {p.relative_to(project).as_posix(): sha(p) for p in project.rglob("*")
                 if p.is_file() and ".git" not in p.relative_to(project).parts}
        files[".git/index"] = sha(project / ".git" / "index")
        return files

    @unittest.skipUnless(POWERSHELL, "commandes PowerShell 5.1 : Windows uniquement (powershell.exe)")
    def test_dot_source_path_fails_in_project_and_documented_workaround_succeeds(self):
        self.assertIn(WORKAROUND, command_lines((REPO_ROOT / "README.md").read_text(encoding="utf-8")))
        # README généré : même commande, avec le nom du projet (jamais celui d'un autre projet)
        self.assertIn(WORKAROUND.replace("gestion-stock", "{{ project_name }}"),
                      command_lines((REPO_ROOT / "template" / "README.md.jinja").read_text(encoding="utf-8")))
        self.assertIn(ABSOLUTE_COPY, command_lines((REPO_ROOT / "README.md").read_text(encoding="utf-8")))
        env = git_env("true")
        generator = build_release_template(self, self.root / "generateur")

        # Génération documentée (chemin absolu) : _src_path absolu, mise à jour depuis le projet
        code, output = self.ps(ABSOLUTE_COPY.replace("copier copy", "copier copy --defaults --quiet --vcs-ref v0.5.0", 1)
                               .replace("gestion-stock", "projet-absolu"), generator, env)
        self.assertEqual(code, 0, output[-2000:])
        absolute = self.root / "projet-absolu"
        self.assertTrue(Path(yaml.safe_load((absolute / ANSWERS_FILE).read_text(encoding="utf-8"))["_src_path"]).is_absolute())

        # Ancienne méthode « . » : _src_path relatif
        project = self.root / "gestion-stock"
        code, output = self.ps("copier copy --defaults --quiet --vcs-ref v0.5.0 . ..\\gestion-stock", generator, env)
        self.assertEqual(code, 0, output[-2000:])
        for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "chore: génération initiale"]):
            run_git(self, args, project, env)
        answers = yaml.safe_load((project / ANSWERS_FILE).read_text(encoding="utf-8"))
        self.assertEqual(answers["_src_path"], ".")

        # Depuis le projet : échec, aucun fichier modifié
        before = self.snapshot(project)
        code, output = self.ps("copier update --skip-answered --defaults", project, env)
        self.assertNotEqual(code, 0)
        self.assertIn("Unknown revision", output, "message documenté pour « . » (le projet pris pour modèle)")
        self.assertEqual(self.snapshot(project), before, "l'échec ne modifie aucun fichier")

        # Contournement documenté : depuis le dossier du générateur, chemin absolu du projet
        code, output = self.ps(WORKAROUND, generator, env)
        self.assertEqual(code, 0, output[-2000:])
        after = yaml.safe_load((project / ANSWERS_FILE).read_text(encoding="utf-8"))
        self.assertEqual(after["_commit"], LATEST, "sans --vcs-ref : dernière version taguée")
        self.assertEqual(after["_src_path"], ".", "réponses jamais modifiées à la main : _src_path reste « . »")
        self.assertEqual({k: v for k, v in after.items() if k not in ("_commit", "structure_lock")},
                         {k: v for k, v in answers.items() if k != "_commit"})

    def test_other_relative_source_path_workaround(self):
        """_src_path relatif (copie lancée depuis le dossier parent) : mise à jour depuis ce même dossier."""
        env = git_env("true")
        generator = build_release_template(self, self.root / "generateur-relatif")
        project = self.root / "projet-relatif"
        result = subprocess.run(COPIER_CLI + ["copy", "--defaults", "--quiet", "--vcs-ref", "v0.5.0", generator.name,
                                              project.name], cwd=self.root, env=env, capture_output=True, text=True,
                                encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "gen"]):
            run_git(self, args, project, env)
        self.assertEqual(yaml.safe_load((project / ANSWERS_FILE).read_text(encoding="utf-8"))["_src_path"], generator.name)
        # Depuis le projet : échec (message documenté), aucun fichier modifié
        before = RelativeSourcePathTests.snapshot(self, project)
        result = subprocess.run(COPIER_CLI + ["update", "--skip-answered", "--defaults"], cwd=project, env=env,
                                capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Local template must be a directory", result.stdout + result.stderr)
        self.assertEqual(RelativeSourcePathTests.snapshot(self, project), before)
        # Depuis le dossier où `copier copy` avait été lancé, avec le chemin absolu du projet
        result = subprocess.run(COPIER_CLI + ["update", "--skip-answered", "--defaults", str(project.resolve())],
                                cwd=self.root, env=env, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertEqual(yaml.safe_load((project / ANSWERS_FILE).read_text(encoding="utf-8"))["_commit"], LATEST)


if __name__ == "__main__":
    unittest.main()
