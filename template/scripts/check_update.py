#!/usr/bin/env python
"""Diagnostic d'un projet après `copier update` — strictement en lecture seule.

À lancer depuis la racine du projet, environnement virtuel Python activé, AVANT tout commit et
avant tout `migrate` :

    python scripts/check_update.py              # compare à HEAD (dernier commit avant la mise à jour)
    python scripts/check_update.py --ref main   # compare à une autre référence Git

Le code de retour 0 de `copier update` ne prouve PAS l'absence de conflit : ce script vérifie
les fichiers en conflit, les marqueurs, les fichiers .rej, les migrations existantes modifiées ou
supprimées, les réponses structurantes de .copier-answers.yml et les conflits de migrations Django.

Codes de sortie :
    0  aucun problème détecté
    1  avertissements uniquement (vérification à faire, rien de bloquant détecté)
    2  au moins une erreur : intervention manuelle obligatoire avant commit ou migrate
    3  diagnostic impossible (pas de dépôt Git, référence introuvable...)

Garanties : aucun fichier n'est écrit (.env, base, migrations, index Git compris) ; aucune commande
`migrate`, `makemigrations`, `git reset` ou `git checkout` n'est lancée ; Django est interrogé sans
connexion à la base ; aucun contenu de fichier ni secret n'est affiché.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
ANSWERS_FILE = ".copier-answers.yml"
STRUCTURAL_ANSWERS = ("project_name", "package_name", "database")
LOCK_KEY = "structure_lock"  # project_name|package_name|database, enregistré à la génération
SKIPPED_DIRS = {".git", "node_modules", ".venv", "venv", "env", "__pycache__", "dist", "staticfiles"}
MIGRATION_PATH = re.compile(r"(^|/)migrations/[^/]+\.py$")
CONFLICT_START = re.compile(rb"^<{7}(?: |$)", re.MULTILINE)
CONFLICT_END = re.compile(rb"^>{7}(?: |$)", re.MULTILINE)
ENV_KEY = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")
CREDENTIALS = re.compile(r"(\b[a-z][a-z0-9+.-]*://)[^\s/@:]+:[^\s/@]+@", re.IGNORECASE)
MAX_SCANNED_BYTES = 5 * 1024 * 1024

ERROR, WARNING, INFO, OK = "ERREUR", "AVERTISSEMENT", "INFO", "OK"
INCOMPLETE = "DIAGNOSTIC INCOMPLET :"
EXIT_OK, EXIT_WARNING, EXIT_ERROR, EXIT_IMPOSSIBLE = 0, 1, 2, 3

# Interrogation de Django sans base de données : chargeur de migrations sans connexion
# (contrairement à `makemigrations --check`, qui ouvre la base et peut créer db.sqlite3).
DJANGO_PROBE = """
import json
from django.apps import apps
from django.db.migrations.autodetector import MigrationAutodetector
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.questioner import NonInteractiveMigrationQuestioner
from django.db.migrations.state import ProjectState
from django.utils import translation
translation.deactivate_all()  # comme makemigrations (@no_translations) : pas de faux changements de libellés
loader = MigrationLoader(None, ignore_no_migrations=True)
conflicts = {app: sorted(names) for app, names in loader.detect_conflicts().items()}
changes = {}
if not conflicts:
    detector = MigrationAutodetector(loader.project_state(), ProjectState.from_apps(apps),
                                     NonInteractiveMigrationQuestioner(dry_run=True))
    changes = {app: [operation.describe() for migration in migrations for operation in migration.operations]
               for app, migrations in detector.changes(graph=loader.graph).items()}
print("CHECK_UPDATE_JSON " + json.dumps({"conflicts": conflicts, "changes": changes}))
"""


class Impossible(Exception):
    """Le diagnostic ne peut pas être réalisé."""


class Report:
    def __init__(self):
        self.items = []
        self.incomplete = False  # vrai si les migrations Django n'ont pas pu être vérifiées

    def add(self, level, title, details=(), action=None):
        self.items.append((level, title, list(details), action))

    def count(self, level):
        return sum(1 for item in self.items if item[0] == level)

    def exit_code(self):
        if self.count(ERROR):
            return EXIT_ERROR
        return EXIT_WARNING if self.count(WARNING) else EXIT_OK


def sanitize(text):
    """Masque les identifiants d'URL (utilisateur:mot_de_passe@) et limite la longueur."""
    return CREDENTIALS.sub(r"\1***:***@", text.strip())[:300]


def git(*args, check=True):
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"}  # aucune écriture de l'index
    try:
        result = subprocess.run(["git", *args], cwd=ROOT, env=env, capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as error:
        raise Impossible(f"git indisponible ({type(error).__name__})") from None
    if check and result.returncode != 0:
        raise Impossible(f"git {args[0]} a échoué : {sanitize(result.stderr.decode('utf-8', 'replace'))}")
    return result


def git_paths(*args):
    output = git(*args, "-z").stdout.decode("utf-8", "replace")
    return [path for path in output.split("\0") if path]


def unmerged_paths():
    """Fichiers en conflit dans l'index. Plomberie `ls-files -u` : contrairement à `git diff`, ne réécrit
    jamais .git/index (git diff le rafraîchit juste après copier update, même avec GIT_OPTIONAL_LOCKS=0)."""
    return {entry.split("\t", 1)[1] for entry in git_paths("ls-files", "-u") if "\t" in entry}


def parse_answers(text):
    """Lecture minimale de .copier-answers.yml (clé: valeur sur une ligne), sans dépendance."""
    answers = {}
    for line in text.splitlines():
        match = re.match(r"^([A-Za-z_][\w-]*):\s*(.*?)\s*$", line)
        if match:
            value = match.group(2)
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
            answers[match.group(1)] = value
    return answers


# ── Contrôles ────────────────────────────────────────────────────────────────

def check_unmerged(report):
    unmerged = sorted(unmerged_paths())
    if unmerged:
        report.add(ERROR, "Fichiers en conflit dans l'index Git", unmerged,
                   "Résoudre chaque conflit (garder les deux versions utiles), puis `git add <fichier>`.")
    else:
        report.add(OK, "Aucun fichier en conflit dans l'index Git")


def check_conflict_markers(report):
    found = []
    for relative in sorted(set(git_paths("ls-files", "--cached", "--others", "--exclude-standard"))):
        path = ROOT / relative
        try:
            if not path.is_file() or path.stat().st_size > MAX_SCANNED_BYTES:
                continue
            data = path.read_bytes()
        except OSError:
            continue
        if b"\0" in data:
            continue  # fichier binaire
        starts = [data.count(b"\n", 0, m.start()) + 1 for m in CONFLICT_START.finditer(data)]
        if starts or CONFLICT_END.search(data):
            lines = ", ".join(map(str, starts[:5])) or "?"
            found.append(f"{relative} (ligne{'s' if len(starts) > 1 else ''} {lines})")
    if found:
        report.add(ERROR, "Marqueurs de conflit dans des fichiers", found,
                   "Supprimer les lignes <<<<<<< / ======= / >>>>>>> en gardant le bon contenu.")
    else:
        report.add(OK, "Aucun marqueur de conflit")


def check_rej_files(report):
    found = []
    for directory, subdirs, files in os.walk(ROOT):
        subdirs[:] = [d for d in subdirs if d not in SKIPPED_DIRS]
        found += [Path(directory, name).relative_to(ROOT).as_posix() for name in files if name.endswith(".rej")]
    if found:
        report.add(ERROR, "Fichiers .rej (modifications du modèle non appliquées)", sorted(found),
                   "Appliquer à la main le contenu utile de chaque .rej au fichier voisin, puis supprimer le .rej.")
    else:
        report.add(OK, "Aucun fichier .rej")


def check_migrations(report, ref):
    # Plomberie en lecture seule : migrations de la référence (ls-tree) comparées au contenu actuel
    # (hash-object SANS -w : calcule l'empreinte, n'écrit rien).
    changed = []
    unmerged = unmerged_paths()
    in_ref = {}
    for entry in git_paths("ls-tree", "-r", ref):
        info, path = entry.split("\t", 1)
        if MIGRATION_PATH.search(path):
            in_ref[path] = info.split()[2]
    present = [path for path in sorted(in_ref) if path not in unmerged and (ROOT / path).is_file()]
    hashes = git("hash-object", "--", *present).stdout.decode().split() if present else []
    current = dict(zip(present, hashes))
    for path in sorted(in_ref):
        if path in unmerged:
            changed.append(f"{path} (en conflit)")
        elif not (ROOT / path).is_file():
            changed.append(f"{path} (supprimée ou renommée)")
        elif current.get(path) != in_ref[path]:
            changed.append(f"{path} (modifiée)")
    if changed:
        report.add(ERROR, f"Migrations existantes (présentes dans {ref}) modifiées ou supprimées", changed,
                   "Une migration déjà appliquée ne doit pas changer. Restaurer la version de l'utilisateur "
                   f"(`git show {ref}:<fichier>` pour la consulter), puis créer une NOUVELLE migration "
                   "pour le changement du modèle (`python manage.py makemigrations <app> --name ...`).")
    else:
        report.add(OK, "Aucune migration existante modifiée ou supprimée")
    added = [line[3:] for line in git("status", "--porcelain", "--untracked-files=all").stdout
             .decode("utf-8", "replace").splitlines() if line[:2] in ("??", "A ") and MIGRATION_PATH.search(line[3:])]
    if added:
        report.add(INFO, "Nouvelles migrations à relire avant `migrate`", sorted(added))


def check_answers(report, ref):
    path = ROOT / ANSWERS_FILE
    if not path.is_file():
        report.add(ERROR, f"{ANSWERS_FILE} introuvable", action="Restaurer le fichier depuis Git : il est "
                   "indispensable aux mises à jour.")
        return None
    current = parse_answers(path.read_text(encoding="utf-8", errors="replace"))
    previous_text = git("show", f"{ref}:{ANSWERS_FILE}", check=False)
    previous = parse_answers(previous_text.stdout.decode("utf-8", "replace")) if previous_text.returncode == 0 else None
    problems = [f"{key} absent" for key in STRUCTURAL_ANSWERS if not current.get(key)]
    if previous is None:
        report.add(WARNING, f"{ANSWERS_FILE} absent de {ref} : comparaison impossible",
                   action="Vérifier à la main que project_name, package_name et database n'ont pas changé.")
    else:
        problems += [f"{key} : {previous.get(key, '?')} -> {current.get(key, '?')}"
                     for key in STRUCTURAL_ANSWERS if previous.get(key) != current.get(key)]
        before, after = previous.get("_commit", "?"), current.get("_commit", "?")
        report.add(INFO, "Version du modèle", [f"{before} -> {after}" if before != after else f"{after} (inchangée)"])
    if problems:
        report.add(ERROR, "Paramètres structurants modifiés ou absents", problems,
                   "Ne jamais changer project_name, package_name ni database par `copier update` : annuler "
                   "la mise à jour (fichiers non validés) et la relancer avec `--skip-answered --defaults`.")
    else:
        report.add(OK, "Paramètres structurants inchangés (" + ", ".join(
            f"{key}={current[key]}" for key in STRUCTURAL_ANSWERS) + ")")
    check_lock(report, ref, previous, current)
    package = current.get("package_name")
    if package and not (BACKEND / package / "settings.py").is_file():
        report.add(ERROR, f"Package Django introuvable : backend/{package}/settings.py",
                   action="Le package du projet a été déplacé ou supprimé : restaurer depuis Git.")
    database = current.get("database")
    if database in ("sqlite", "postgresql") and (ROOT / "compose.yaml").is_file() != (database == "postgresql"):
        report.add(WARNING, f"compose.yaml incohérent avec database={database}",
                   action="Vérifier que la mise à jour n'a pas ajouté ou retiré compose.yaml par erreur.")
    return current


def lock_of(answers):
    """Verrou attendu pour ces réponses."""
    return "|".join(answers.get(key, "") for key in STRUCTURAL_ANSWERS)


def check_lock(report, ref, previous, current):
    """Verrou structure_lock : absent (ancien projet), créé, supprimé, incohérent ou modifié."""
    lock = current.get(LOCK_KEY)
    old_lock = previous.get(LOCK_KEY) if previous is not None else None
    restore = f"Restaurer .copier-answers.yml depuis Git (`git show {ref}:{ANSWERS_FILE}`), puis relancer la mise à jour."
    if lock is None:
        if old_lock is not None:
            report.add(ERROR, f"Verrou {LOCK_KEY} supprimé de {ANSWERS_FILE}", [f"{ref} : {old_lock}"], restore)
        else:
            report.add(INFO, f"Projet sans verrou {LOCK_KEY} (généré avant cette protection)",
                       ["Copier compare aux anciennes réponses ; la prochaine mise à jour vers une version "
                        "récente du générateur ajoutera le verrou."])
        return
    problems = 0
    if len(lock.split("|")) != 3:
        problems += 1
        report.add(ERROR, f"Verrou {LOCK_KEY} illisible (attendu : projet|package|base)", [lock], restore)
    elif lock != lock_of(current):
        problems += 1
        report.add(ERROR, f"Verrou {LOCK_KEY} incohérent avec les réponses",
                   [f"verrou : {lock}", f"réponses : {lock_of(current)}"],
                   "Les réponses ou le verrou ont été modifiés à la main. " + restore)
    if old_lock is not None and old_lock != lock:
        problems += 1
        report.add(ERROR, f"Verrou {LOCK_KEY} modifié depuis {ref} (contournement de la protection)",
                   [f"{old_lock} -> {lock}"], restore)
    elif old_lock is None and previous is not None:
        if lock == lock_of(previous):
            report.add(INFO, f"Verrou {LOCK_KEY} créé par cette mise à jour", [lock])
            return
        problems += 1
        report.add(ERROR, f"Verrou {LOCK_KEY} créé avec des valeurs différentes des réponses de {ref}",
                   [f"verrou : {lock}", f"{ref} : {lock_of(previous)}"], restore)
    if not problems:
        report.add(OK, f"Verrou {LOCK_KEY} cohérent ({lock})")


def env_keys(path):
    """Noms des variables actives d'un fichier .env (les valeurs ne sont jamais conservées)."""
    keys = []
    for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        match = ENV_KEY.match(line)
        if match and match.group(1) not in keys:
            keys.append(match.group(1))
    return keys


def check_env(report):
    """Variables des .env.example absentes des .env (noms seulement ; frontend : signalement seul)."""
    for folder in ("backend", "frontend"):
        example, env = ROOT / folder / ".env.example", ROOT / folder / ".env"
        if not example.is_file():
            continue
        if not env.is_file():
            if folder == "backend":
                report.add(INFO, "backend/.env absent", action="Le créer : python scripts/init_env.py")
            continue  # frontend/.env est facultatif
        try:
            expected, present = env_keys(example), env_keys(env)
        except OSError as error:
            report.add(WARNING, f"{folder}/.env illisible ({type(error).__name__})")
            continue
        missing = [key for key in expected if key not in present]
        if missing:
            action = ("Les ajouter sans modifier les valeurs existantes : python scripts/init_env.py --add-missing "
                      "(les variables sensibles ou factices restent à renseigner à la main : voir sa sortie)."
                      if folder == "backend" else "Les ajouter à la main dans frontend/.env (voir frontend/.env.example).")
            report.add(WARNING, f"Variables de {folder}/.env.example absentes de {folder}/.env", missing, action)
        else:
            report.add(OK, f"{folder}/.env contient toutes les variables de l'exemple")


def check_django(report, python):
    if not (BACKEND / "manage.py").is_file():
        report.incomplete = True
        report.add(ERROR, f"{INCOMPLETE} backend/manage.py introuvable, migrations Django non vérifiées",
                   action="Restaurer le fichier depuis Git.")
        return
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}
    try:
        result = subprocess.run([python, "manage.py", "shell", "--no-imports", "-c", DJANGO_PROBE], cwd=BACKEND,
                                env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=300)
    except (OSError, subprocess.SubprocessError) as error:
        report.incomplete = True
        report.add(WARNING, f"{INCOMPLETE} migrations Django non vérifiées (interpréteur inutilisable)",
                   [f"interpréteur inutilisable : {type(error).__name__}"],
                   "Activer l'environnement virtuel du projet (ou utiliser --python) puis relancer.")
        return
    line = next((l for l in result.stdout.splitlines() if l.startswith("CHECK_UPDATE_JSON ")), None)
    if result.returncode != 0 or line is None:
        report.incomplete = True
        errors = [l for l in result.stderr.strip().splitlines() if l.strip()]
        last = sanitize(errors[-1]) if errors else f"code {result.returncode}"
        if "No module named 'django'" in result.stderr:
            report.add(WARNING, f"{INCOMPLETE} migrations Django non vérifiées (Django introuvable)",
                       action="Activer l'environnement virtuel du projet (ou utiliser --python) puis relancer.")
        else:
            report.add(ERROR, f"{INCOMPLETE} Django ne démarre pas, migrations Django non vérifiées", [last],
                       "Corriger d'abord les fichiers en conflit ou la configuration, puis relancer ce diagnostic.")
        return
    data = json.loads(line.split(" ", 1)[1])
    if data["conflicts"]:
        report.add(ERROR, "Conflit de migrations Django (plusieurs migrations terminales)",
                   [f"{app} : {', '.join(names)}" for app, names in sorted(data["conflicts"].items())],
                   "Intervention manuelle : `python manage.py makemigrations --merge`, puis RELIRE la migration "
                   "de fusion. Ne pas lancer `migrate` avant.")
    else:
        report.add(OK, "Aucun conflit de migrations Django")
    if data["changes"]:
        report.add(WARNING, "Modèles différents des migrations (makemigrations produirait des changements)",
                   [f"{app} : {'; '.join(ops)}" for app, ops in sorted(data["changes"].items())],
                   "Vérifier qu'aucune migration n'a été remplacée ; sinon créer la migration manquante "
                   "avec `python manage.py makemigrations`.")


# ── Rapport ──────────────────────────────────────────────────────────────────

def print_report(report, ref, ref_label):
    print(f"Diagnostic de mise à jour Copier — {ROOT.name}")
    print(f"Référence : {ref} ({ref_label})")
    print("Rappel : le code de retour 0 de `copier update` ne garantit pas l'absence de conflit.\n")
    for level, title, details, action in report.items:
        print(f"[{level}] {title}")
        for detail in details:
            print(f"    - {detail}")
        if action:
            print(f"    Action : {action}")
    code = report.exit_code()
    verdict = {EXIT_OK: "aucun problème détecté", EXIT_WARNING: "avertissements à vérifier",
               EXIT_ERROR: "intervention manuelle obligatoire avant commit et avant migrate"}[code]
    print(f"\nRésultat : {report.count(ERROR)} erreur(s), {report.count(WARNING)} avertissement(s) — "
          f"{verdict} (code {code}).")
    if report.incomplete:
        print(f"{INCOMPLETE} les conflits de migrations Django n'ont pas été vérifiés ; corriger la cause "
              "signalée puis relancer ce diagnostic.")


def setup_output():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass


def main():
    parser = argparse.ArgumentParser(
        description="Diagnostic en lecture seule d'un projet après `copier update`. Codes de sortie : "
                    "0 aucun problème, 1 avertissements, 2 erreurs (intervention manuelle), 3 diagnostic impossible.")
    parser.add_argument("--ref", default="HEAD", help="référence Git d'avant la mise à jour (défaut : HEAD)")
    parser.add_argument("--python", default=sys.executable,
                        help="interpréteur Python du projet pour interroger Django (défaut : celui-ci)")
    parser.add_argument("--skip-django", action="store_true", help="ne pas interroger Django")
    args = parser.parse_args()
    setup_output()
    report = Report()
    try:
        if git("rev-parse", "--is-inside-work-tree", check=False).returncode != 0:
            raise Impossible("ce dossier n'est pas dans un dépôt Git (copier update l'exige aussi)")
        resolved = git("rev-parse", "--verify", "--quiet", f"{args.ref}^{{commit}}", check=False)
        if resolved.returncode != 0:
            raise Impossible(f"référence Git introuvable : {args.ref}")
        ref_label = resolved.stdout.decode().strip()[:12]
        check_unmerged(report)
        check_conflict_markers(report)
        check_rej_files(report)
        check_migrations(report, args.ref)
        check_answers(report, args.ref)
        check_env(report)
        if args.skip_django:
            report.incomplete = True
            report.add(WARNING, f"{INCOMPLETE} migrations Django non vérifiées (--skip-django)")
        else:
            check_django(report, args.python)
    except Impossible as error:
        print(f"Diagnostic impossible : {error}", file=sys.stderr)
        return EXIT_IMPOSSIBLE
    print_report(report, args.ref, ref_label)
    return report.exit_code()


if __name__ == "__main__":
    sys.exit(main())
