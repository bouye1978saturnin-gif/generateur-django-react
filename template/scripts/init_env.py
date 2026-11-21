#!/usr/bin/env python
"""Crée backend/.env à partir de backend/.env.example, avec des secrets générés.

À exécuter depuis n'importe quel dossier (Python 3 standard suffit, avant même `pip install`) :

    python scripts/init_env.py

- SECRET_KEY : clé Django aléatoire (module `secrets`).
- POSTGRES_PASSWORD (projets PostgreSQL) : mot de passe aléatoire, repris par DATABASE_URL.
- Toutes les autres lignes de l'exemple sont recopiées telles quelles.

Garanties :
- un backend/.env existant n'est jamais modifié ni supprimé ;
- le fichier n'apparaît qu'une fois entièrement écrit (jamais de fichier incomplet) ;
- aucun secret n'est affiché ;
- sous Linux et macOS, le fichier n'est lisible que par son propriétaire (0600).
"""

import argparse
import os
import re
import secrets
import string
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
EXAMPLE = BACKEND / ".env.example"
TARGET = BACKEND / ".env"

# Variables générées. Alphabets sans $ # @ : / % ni guillemets : valeurs sûres pour python-dotenv,
# pour l'interpolation de Docker Compose et à l'intérieur de DATABASE_URL (aucun encodage %XX).
REQUIRED = ("SECRET_KEY",)
OPTIONAL = ("POSTGRES_PASSWORD",)  # présent seulement dans les projets PostgreSQL
SECRET_NAMES = REQUIRED + OPTIONAL
PASSWORD_ALPHABET = string.ascii_letters + string.digits


class InitError(Exception):
    """Erreur prévue : message destiné à l'utilisateur, sans secret."""


def generate_value(name):
    if name == "SECRET_KEY":
        return secrets.token_urlsafe(64)  # 86 caractères [A-Za-z0-9_-]
    return "".join(secrets.choice(PASSWORD_ALPHABET) for _ in range(32))


def setup_output():
    """Messages lisibles même dans une console Windows limitée (cp850, cp1252) ou redirigée."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass


def active_lines(lines, name):
    """Indices des lignes actives (non commentées) qui définissent `name`."""
    pattern = re.compile(rf"^\s*(export\s+)?{re.escape(name)}\s*=")
    return [i for i, line in enumerate(lines) if pattern.match(line)]


def value_of(line):
    return line.split("=", 1)[1].strip().strip("\"'")


def read_lines(path):
    try:
        # utf-8-sig : tolère un BOM (Bloc-notes, PowerShell 5.1) ; splitlines : tolère CRLF
        return path.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        raise InitError(f"{path.relative_to(ROOT).as_posix()} introuvable : lancer ce script "
                        "depuis un projet généré complet.") from None
    except UnicodeDecodeError:
        raise InitError(f"{path.relative_to(ROOT).as_posix()} n'est pas encodé en UTF-8.") from None


def render(example_lines):
    """Contenu de backend/.env et noms des variables générées."""
    lines = list(example_lines)
    generated = []
    for name in SECRET_NAMES:
        found = active_lines(lines, name)
        if not found and name in OPTIONAL:
            continue
        if len(found) != 1:
            problem = "absente" if not found else "définie plusieurs fois"
            raise InitError(f"backend/.env.example : la variable {name} est {problem} ; "
                            "corriger l'exemple, aucun fichier n'a été créé.")
        lines[found[0]] = f"{name}={generate_value(name)}"
        generated.append(name)
    return "\n".join(lines) + "\n", generated


def write_new_file(target, content):
    """Écrit `target` seulement s'il n'existe pas, sans jamais laisser de fichier incomplet.

    Le contenu est d'abord écrit et synchronisé dans un fichier temporaire du même dossier, puis
    publié par un lien physique : opération atomique qui échoue si `target` existe déjà
    (même s'il a été créé entre-temps). Le fichier temporaire est toujours supprimé.
    """
    fd, temporary = tempfile.mkstemp(prefix=".env.init-", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temporary, target)
        except FileExistsError:
            return False
        except OSError:
            # Système de fichiers sans liens physiques : création exclusive, puis écriture.
            # En cas d'échec, seul le fichier créé ici (O_EXCL) est supprimé.
            return write_exclusive(target, content)
        return True
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def write_exclusive(target, content):
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    except FileExistsError:
        return False
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        target.unlink()
        raise
    return True


def check_existing(example_lines):
    """backend/.env existe déjà : signaler (sans valeur) les secrets restés à leur valeur d'exemple."""
    lines = read_lines(TARGET)
    print("backend/.env existe déjà : aucun changement (le fichier n'est jamais écrasé).")
    weak = []
    for name in SECRET_NAMES:
        examples = {value_of(example_lines[i]) for i in active_lines(example_lines, name)}
        current = [value_of(lines[i]) for i in active_lines(lines, name)]
        missing = not current and (name in REQUIRED or examples)
        if missing or any(not value or value in examples for value in current):
            weak.append(name)
    if weak:
        print(f"ATTENTION : {', '.join(weak)} absent, vide ou à la valeur d'exemple dans backend/.env. "
              "Remplacer la valeur à la main, ou renommer backend/.env puis relancer ce script.")
    return weak


def warn_if_not_ignored():
    """Si le projet est un dépôt Git, vérifier que backend/.env ne peut pas être versionné."""
    def git(*args):
        try:
            return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, timeout=30).returncode
        except (OSError, subprocess.SubprocessError):
            return None

    if git("rev-parse", "--is-inside-work-tree") != 0:
        return  # pas de dépôt Git (ou git absent) : rien à vérifier
    if git("ls-files", "--error-unmatch", "backend/.env") == 0:
        print("ATTENTION : backend/.env est suivi par Git ! Le retirer : git rm --cached backend/.env")
    elif git("check-ignore", "-q", "backend/.env") == 1:
        print("ATTENTION : backend/.env n'est pas ignoré par Git : ajouter .env au fichier .gitignore.")


def main():
    argparse.ArgumentParser(
        description="Crée backend/.env à partir de backend/.env.example avec des secrets générés "
                    "(jamais affichés). Un backend/.env existant n'est jamais modifié.",
    ).parse_args()
    setup_output()
    try:
        example_lines = read_lines(EXAMPLE)
        if TARGET.exists():
            check_existing(example_lines)
        else:
            content, generated = render(example_lines)
            if not write_new_file(TARGET, content):
                print("backend/.env a été créé entre-temps : aucun changement.")
                return 0
            print(f"backend/.env créé ; valeurs générées (non affichées) : {', '.join(generated)}.")
            if "POSTGRES_PASSWORD" in generated:
                print("PostgreSQL : si un volume Docker de ce projet existe déjà, il garde ses anciens "
                      "identifiants (voir « Diagnostic PostgreSQL » dans le README).")
        warn_if_not_ignored()
    except InitError as error:
        print(f"Erreur : {error}", file=sys.stderr)
        return 1
    except OSError as error:
        # Pas de chemin complet ni de contenu dans le message
        print(f"Erreur : écriture de backend/.env impossible ({error.strerror or type(error).__name__}).",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
