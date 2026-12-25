"""
Username and email rules shared by registration and the user-edit routes (no Flask imports).

Login strips the name and the lockout counters hash its folded form (fold_name), so a stored name must be
stripped, free of whitespace and unique without regard to letter case. A new or changed name also may not
hold characters that don't show, or look like another account's name (_shapes). Names from before those
rules keep working: login finds them as they are, and the edit routes check only a name that changes.
"""

from __future__ import annotations

import unicodedata
from typing import Any, Optional, Set

from services.auth_security import fold_name
from services.request_validation import RequestValidationError

MAX_USERNAME = 150
MAX_EMAIL = 254

# The account that keeps deleted players' chat rows (services/user_account_delete.py).
ARCHIVE_USERNAME = "ic_history_archive"
ARCHIVE_EMAIL = "ic-history-archive@system.invalid"

USERNAME_ERROR = "Username must be 3-150 characters without spaces or invisible characters"
EMAIL_ERROR = "Please enter a valid email address"

# Characters that show nothing (or a blank) although their category is a letter, mark or symbol: the
# grapheme joiner, Hangul and Khmer fillers, Mongolian and other variation selectors, the blank braille
# pattern, the null notehead.
_BLANK = {0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x180B, 0x180C, 0x180D, 0x180F, 0x2800, 0x3164, 0xFFA0,
          0x1D159, *range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0)}

# Greek and Cyrillic letters (and a few Latin ones) drawn like a plain Latin letter. Upper and lower case
# apart: Greek "Η" looks like H, "η" like n.
_LATIN_TWIN = str.maketrans(
    "ΑΒΕΖΗΙΚΜΝΟΡΤΥΧϹͿ" "αβγεηικνορτυχωϲϳ"
    "АВЕКМНОРСТУХЅІЈԚԜԌҺԀӀ" "авгекмнопрстухѕіјһԁԛԝӏ" "ıɑɡ",
    "abezhikmnoptyxcj" "abyenikvoptuxwcj"
    "abekmhopctyxsijqwghdl" "abrekmhonpctyxsijhdqwl" "iag",
)
_LATIN_TWIN.update(str.maketrans("ҮүѴѵЬ", "yyvvb"))
# Cyrillic letters drawn like Greek ones that no Latin letter resembles
_LATIN_TWIN.update(str.maketrans("ГПФф", "ΓΠΦΦ"))


class AccountFieldError(RequestValidationError):
    """A username or email that breaks the rules; ``code`` goes into the JSON answer."""

    def __init__(self, public_message: str, code: str):
        super().__init__(public_message)
        self.code = code


def is_reserved_username(username: Any) -> bool:
    return isinstance(username, str) and username.strip().lower() == ARCHIVE_USERNAME


def is_reserved_email(email: Any) -> bool:
    return isinstance(email, str) and email.strip().lower() == ARCHIVE_EMAIL


def is_archive_account(username: Any, email: Any) -> bool:
    """The archive account itself (a player who only holds its name can still be renamed)."""
    return is_reserved_username(username) and is_reserved_email(email)


def _hidden(char: str) -> bool:
    """A character nobody can see: control, format, surrogate, unassigned (all "C…"), or a blank."""
    return unicodedata.category(char)[0] == "C" or ord(char) in _BLANK


def _shapes(name: str) -> Set[str]:
    """What the name looks like as written, in capitals and in small letters: two names that share one
    can be taken for each other. Only for comparing; never stored, and not what login or lockouts use."""
    visible = "".join(c for c in (name or "").strip() if not _hidden(c))
    out = set()
    for form in (visible, visible.upper(), visible.lower()):
        # The table first (NFKD would make the lunate sigma "ϲ" a plain one), and again for the letters
        # that come out of full-width, styled or accented characters.
        form = unicodedata.normalize("NFKD", form.translate(_LATIN_TWIN)).translate(_LATIN_TWIN)
        out.add(form.lower().replace("ς", "σ"))
    return out


def clean_username(value: Any) -> str:
    """The stripped username, or AccountFieldError (USERNAME_INVALID)."""
    name = value.strip() if isinstance(value, str) else ""
    if (
        len(name) < 3
        or len(name) > MAX_USERNAME
        or any(c.isspace() or _hidden(c) for c in name)
        or is_reserved_username(name)
    ):
        raise AccountFieldError(USERNAME_ERROR, "USERNAME_INVALID")
    return name


def clean_email(value: Any) -> str:
    """The stripped email, or AccountFieldError (EMAIL_INVALID)."""
    email = value.strip() if isinstance(value, str) else ""
    if (
        not email
        or len(email) > MAX_EMAIL
        or "@" not in email
        or any(c.isspace() or _hidden(c) for c in email)
        or is_reserved_email(email)
    ):
        raise AccountFieldError(EMAIL_ERROR, "EMAIL_INVALID")
    return email


def taken_by_another(cursor, column: str, value: str, own_id: Optional[int] = None) -> bool:
    """True when another account holds this email, or this username or a look-alike, in any letter case."""
    if column not in ("username", "email"):
        raise ValueError(column)
    # Compared here and not with SQL LOWER(), which lowercases some letters differently from the
    # lockout key (Greek final sigma, or anything but ASCII under the C locale).
    wanted = fold_name(value)
    shapes = _shapes(value) if column == "username" else set()
    cursor.execute(f"SELECT id, {column} FROM users")
    return any(
        row["id"] != own_id
        and (fold_name(row[column]) == wanted or bool(shapes) and not shapes.isdisjoint(_shapes(row[column])))
        for row in cursor.fetchall()
    )
