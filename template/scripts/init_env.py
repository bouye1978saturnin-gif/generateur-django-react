#!/usr/bin/env python
"""Crée backend/.env à partir de backend/.env.example, avec des secrets générés.

À exécuter depuis n'importe quel dossier (Python 3 standard suffit, avant même `pip install`) :

    python scripts/init_env.py

- SECRET_KEY : clé Django aléatoire (module `secrets`).
- POSTGRES_PASSWORD (projets PostgreSQL) : mot de passe aléatoire, repris par DATABASE_URL.
- Toutes les autres lignes de l'exemple sont recopiées telles quelles.

Après `copier update`, si l'exemple contient de nouvelles variables :

    python scripts/init_env.py                  # les signale (noms seulement), n'écrit rien
    python scripts/init_env.py --add-missing    # les ajoute à backend/.env

`--add-missing` n'ajoute que les variables absentes : aucune ligne existante n'est modifiée, déplacée
ni supprimée (vérifié octet pour octet avant écriture). Une variable secrète (SECRET_KEY,
POSTGRES_PASSWORD, ou nom finissant par _SECRET, _PASSWORD, _TOKEN, _KEY) reçoit une valeur aléatoire,
jamais la valeur d'exemple. Une variable au nom sensible (ex. STRIPE_SECRET_LIVE, SENTRY_DSN), dont l'URL
contient un mot de passe littéral, ou dont la valeur d'exemple est factice ou ressemble à un secret
n'est PAS écrite : elle est signalée (nom et raison) pour être configurée à la main (code de sortie 0).
Une variable référencée par une ligne existante (${NOM}) est insérée
avant cette ligne, sinon les nouvelles variables sont ajoutées en fin de fichier. BOM et fins de
ligne (LF/CRLF) du fichier existant sont conservés.

Garanties :
- sans --add-missing, un backend/.env existant n'est jamais modifié ni supprimé ;
- le fichier n'apparaît qu'une fois entièrement écrit (jamais de fichier incomplet, pas de copie
  de sauvegarde) ; un échec laisse l'original intact ;
- aucun secret ni aucune valeur n'est affiché ;
- sous Linux et macOS, le fichier n'est lisible que par son propriétaire (0600).
"""

import argparse
import os
import re
import secrets
import stat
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
SECRET_SUFFIXES = ("_SECRET", "_PASSWORD", "_TOKEN", "_KEY")  # nouvelles variables secrètes du modèle
PASSWORD_ALPHABET = string.ascii_letters + string.digits
KEY_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")
CONFLICT_LINE = re.compile(r"^(<{7}|={7}|>{7})(\s|$)")
BOM = b"\xef\xbb\xbf"
# Classification des nouvelles variables (--add-missing), dans l'ordre :
#   1. SECRET    : nom connu ou suffixe secret -> valeur aléatoire générée ;
#   2. MANUELLE  : nom sensible, mot de passe littéral dans une URL, valeur factice ou ressemblant à un
#                  secret -> rien n'est écrit, la variable est signalée (nom et raison, jamais la valeur) ;
#   3. ORDINAIRE : valeur d'exemple recopiée telle quelle.
# Règles explicites sur la valeur entière ou ses mots (jamais de simple sous-chaîne) : en cas de doute, MANUELLE.
SENSITIVE_SEGMENTS = frozenset({
    "SECRET", "SECRETS", "PASSWORD", "PASSWD", "PWD", "PASS", "PASSPHRASE", "TOKEN", "TOKENS", "KEY", "KEYS",
    "APIKEY", "CREDENTIAL", "CREDENTIALS", "AUTH", "PRIVATE", "SALT", "DSN", "SIGNING", "CERT",
})
PLACEHOLDER_VALUES = frozenset({"changeme", "todo", "fixme", "placeholder", "dummy", "fake", "factice", "secret",
                                "example", "exemple"})
PLACEHOLDER_PREFIXES = (("remplace", "par"), ("remplacer", "par"), ("replace", "me"), ("replace", "with"),
                        ("change", "me"))
PLACEHOLDER_SUFFIXES = (("a", "changer"), ("à", "changer"), ("to", "change"), ("change", "me"))
TOKEN_PREFIXES = ("sk_live_", "sk_test_", "pk_live_", "rk_live_", "ghp_", "gho_", "ghs_", "github_pat_",
                  "xoxb-", "xoxp-", "glpat-")
URL_USERINFO = re.compile(r"^[a-z][a-z0-9+.-]*://([^/@\s]*)@", re.IGNORECASE)
RESERVED_EXAMPLE_HOST = re.compile(
    r"^[a-z][a-z0-9+.-]*://(?:[^/@\s]*@)?(?:[a-z0-9-]+\.)*example\.(?:com|org|net)(?::|/|$)", re.IGNORECASE)
# Interpolation simple ${NOM} seulement : ${NOM:-valeur} contient une valeur littérale (prudence)
INTERPOLATION = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}")
MANUAL_REASONS = {"name": "nom sensible", "url": "mot de passe dans l'URL", "placeholder": "valeur factice",
                  "token": "valeur ressemblant à un secret"}
ADDED_MARK = "# Ajouté par scripts/init_env.py --add-missing (variable du modèle)"
ADDED_BLOCK = "# ── Ajouté par scripts/init_env.py --add-missing (nouvelles variables du modèle) ──"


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


def is_secret(name):
    return name in SECRET_NAMES or name.endswith(SECRET_SUFFIXES)


def line_value(line):
    """Valeur d'une ligne NOM=valeur : guillemets retirés ; commentaire « # » final ignoré si non citée."""
    value = line.split("=", 1)[1].strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value.split(" #", 1)[0].strip()


def words(value):
    return [word for word in re.split(r"[^0-9a-zà-öø-ÿ]+", value.lower()) if word]


def is_placeholder(value):
    """Valeur manifestement factice, selon des règles explicites (jamais une simple sous-chaîne)."""
    text = value.strip().lower()
    tokens = words(text)
    if text in PLACEHOLDER_VALUES:
        return True
    if len(text) >= 3 and (set(text) <= {"x"} or set(text) <= {"*"}):
        return True
    if text.startswith("<") and text.endswith(">"):
        return True
    if any(tuple(tokens[:len(prefix)]) == prefix for prefix in PLACEHOLDER_PREFIXES):
        return True
    if any(len(tokens) > len(suffix) - 1 and tuple(tokens[-len(suffix):]) == suffix for suffix in PLACEHOLDER_SUFFIXES):
        return True
    if len(tokens) >= 2 and tokens[0] in ("votre", "your"):
        return True
    return bool(RESERVED_EXAMPLE_HOST.match(text))


def has_literal_url_password(value):
    """URL avec un mot de passe LITTÉRAL (au moins un caractère hors interpolation ${...})."""
    match = URL_USERINFO.match(value)
    if not match:
        return False
    _, separator, password = INTERPOLATION.sub("\0", match.group(1)).partition(":")
    return bool(separator and password.replace("\0", ""))


def looks_like_token(value):
    if value.startswith(TOKEN_PREFIXES) or re.fullmatch(r"AKIA[0-9A-Z]{16}", value):
        return True
    return (len(value) >= 20 and re.fullmatch(r"[A-Za-z0-9+/=_-]+", value) is not None
            and any(c.islower() for c in value) and any(c.isupper() for c in value)
            and any(c.isdigit() for c in value))


def classify(name, value):
    """('secret', None), ('manual', raison) ou ('ordinary', None) — politique déterministe et prudente."""
    if is_secret(name):
        return "secret", None
    if any(segment in SENSITIVE_SEGMENTS for segment in name.upper().split("_")):
        return "manual", MANUAL_REASONS["name"]
    if has_literal_url_password(value):
        return "manual", MANUAL_REASONS["url"]
    if is_placeholder(value):
        return "manual", MANUAL_REASONS["placeholder"]
    if looks_like_token(value):
        return "manual", MANUAL_REASONS["token"]
    return "ordinary", None


def manual_keys(blocks, keys):
    """[(nom, raison)] des variables à configurer à la main parmi `keys`."""
    result = []
    for key in keys:
        kind, reason = classify(key, line_value(blocks[key][1]))
        if kind == "manual":
            result.append((key, reason))
    return result


def describe_manual(manual):
    return ", ".join(f"{key} ({reason})" for key, reason in manual)


def defined_keys(lines):
    """Noms des variables définies par des lignes actives, dans l'ordre, sans doublon."""
    keys = []
    for line in lines:
        match = KEY_LINE.match(line)
        if match and match.group(1) not in keys:
            keys.append(match.group(1))
    return keys


def check_no_conflict(lines, label):
    if any(CONFLICT_LINE.match(line) for line in lines):
        raise InitError(f"{label} contient des marqueurs de conflit (<<<<<<< ======= >>>>>>>) : "
                        "les résoudre d'abord ; aucun fichier n'a été modifié.")


def example_blocks(example_lines):
    """{variable : (commentaires qui la précèdent, ligne)} pour chaque variable active de l'exemple."""
    blocks = {}
    for index, line in enumerate(example_lines):
        match = KEY_LINE.match(line)
        if not match or match.group(1) in blocks:
            continue
        comments, previous = [], index - 1
        while previous >= 0 and example_lines[previous].strip().startswith("#"):
            comments.insert(0, example_lines[previous].rstrip())
            previous -= 1
        blocks[match.group(1)] = (comments, line.rstrip())
    return blocks


def add_missing(example_lines):
    """Ajoute à backend/.env les variables sûres qui y manquent ; renvoie (ajoutées, générées, manuelles).

    Les variables MANUELLES (voir classify) ne sont jamais écrites : seuls leur nom et la raison sont rendus.
    """
    original = TARGET.read_bytes()
    has_bom = original.startswith(BOM)
    try:
        text = original[len(BOM) if has_bom else 0:].decode("utf-8")
    except UnicodeDecodeError:
        raise InitError("backend/.env n'est pas encodé en UTF-8 : aucun changement.") from None
    lines = text.splitlines(keepends=True)
    check_no_conflict([line.rstrip("\r\n") for line in lines], "backend/.env")
    newline = "\r\n" if "\r\n" in text else "\n"
    present = set(defined_keys(line.rstrip("\r\n") for line in lines))
    blocks = example_blocks(example_lines)
    absent = [key for key in blocks if key not in present]
    manual = manual_keys(blocks, absent)
    missing = [key for key in absent if key not in dict(manual)]
    if not missing:
        return [], [], manual

    generated = []

    def block(key):
        comments, line = blocks[key]
        if is_secret(key):
            line = f"{key}={generate_value(key)}"
            generated.append(key)
        return comments + [line]

    # Une variable référencée par une ligne existante (${NOM}) doit être définie AVANT elle :
    # python-dotenv et Docker Compose n'interpolent qu'avec les lignes précédentes.
    before, appended = {}, []
    for key in missing:
        reference = re.compile(r"\$\{" + re.escape(key) + r"[}:?+-]")
        index = next((i for i, line in enumerate(lines)
                      if reference.search(line) and not line.lstrip().startswith("#")), None)
        if index is None:
            appended.append(key)
        else:
            before.setdefault(index, []).append(key)

    pieces = []  # (texte, inséré ?)
    for index, line in enumerate(lines):
        for key in before.get(index, []):
            pieces += [(text_line + newline, True) for text_line in [ADDED_MARK] + block(key)]
        pieces.append((line, False))
    if appended:
        if lines and not lines[-1].endswith(("\n", "\r")):
            pieces.append((newline, True))
        pieces.append((newline + ADDED_BLOCK + newline, True))
        for key in appended:
            pieces += [(text_line + newline, True) for text_line in block(key)]

    # Contrôle avant écriture : retirer les lignes insérées redonne exactement le fichier d'origine
    if "".join(piece for piece, inserted in pieces if not inserted) != text:
        raise InitError("vérification interne échouée : aucun changement.")
    content = (BOM if has_bom else b"") + "".join(piece for piece, _ in pieces).encode("utf-8")
    replace_existing(TARGET, original, content)
    return missing, generated, manual


def replace_existing(target, original, content):
    """Remplace `target` de façon atomique, seulement s'il n'a pas changé depuis sa lecture.

    Fichier temporaire du même dossier, synchronisé, puis os.replace (atomique sous Windows et POSIX).
    En cas d'échec, l'original reste intact et le fichier temporaire est supprimé.
    """
    fd, temporary = tempfile.mkstemp(prefix=".env.init-", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        if os.name != "nt":
            os.chmod(temporary, stat.S_IMODE(target.stat().st_mode))
        if target.read_bytes() != original:
            raise InitError("backend/.env a été modifié pendant l'opération : aucun changement, "
                            "relancer la commande.")
        os.replace(temporary, target)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def check_existing(example_lines, changed=False, report_missing=True):
    """backend/.env existe : signaler (noms seulement) secrets faibles, variables manquantes ou en trop."""
    lines = read_lines(TARGET)
    if not changed:
        print("backend/.env existe déjà : aucun changement (le fichier n'est jamais écrasé).")
    expected, present = defined_keys(example_lines), defined_keys(lines)
    missing = [key for key in expected if key not in present]
    extra = [key for key in present if key not in expected]
    if missing and report_missing:
        print(f"Variables du modèle absentes de backend/.env : {', '.join(missing)}. Les ajouter sans "
              "modifier les valeurs existantes : python scripts/init_env.py --add-missing")
        manual = manual_keys(example_blocks(example_lines), missing)
        if manual:
            print(f"Dont à configurer à la main (valeur d'exemple jamais recopiée) : {describe_manual(manual)}.")
    if extra:
        print(f"Variables de backend/.env absentes de l'exemple (conservées, à vérifier) : {', '.join(extra)}.")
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
    parser = argparse.ArgumentParser(
        description="Crée backend/.env à partir de backend/.env.example avec des secrets générés "
                    "(jamais affichés). Un backend/.env existant n'est jamais modifié, sauf avec "
                    "--add-missing, qui ajoute seulement les variables manquantes.",
    )
    parser.add_argument("--add-missing", action="store_true",
                        help="ajouter à un backend/.env existant les variables de l'exemple qui y manquent "
                             "(aucune valeur existante modifiée)")
    args = parser.parse_args()
    setup_output()
    try:
        example_lines = read_lines(EXAMPLE)
        check_no_conflict(example_lines, "backend/.env.example")
        if TARGET.exists():
            added, generated, manual = add_missing(example_lines) if args.add_missing else ([], [], [])
            if args.add_missing:
                if added:
                    print(f"backend/.env complété ; variables ajoutées : {', '.join(added)}."
                          + (f" Valeurs générées (non affichées) : {', '.join(generated)}." if generated else ""))
                elif not manual:
                    print("Aucune variable à ajouter : backend/.env contient toutes les variables du modèle.")
                if manual:
                    print("Variables à configurer manuellement dans backend/.env (valeur d'exemple non recopiée) : "
                          f"{describe_manual(manual)}.")
            check_existing(example_lines, changed=bool(added), report_missing=not args.add_missing)
            if "POSTGRES_PASSWORD" in generated:
                print("PostgreSQL : si un volume Docker de ce projet existe déjà, il garde ses anciens "
                      "identifiants (voir « Diagnostic PostgreSQL » dans le README).")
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
