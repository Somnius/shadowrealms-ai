"""
Username and email rules shared by registration and the user-edit routes (no Flask imports).

Login strips the name and the lockout counters hash its folded form (fold_name), so a stored name must be
stripped, free of whitespace and unique without regard to letter case.
"""

from __future__ import annotations

from typing import Any, Optional

from services.auth_security import fold_name
from services.request_validation import RequestValidationError

MAX_USERNAME = 150
MAX_EMAIL = 254

# The account that keeps deleted players' chat rows (services/user_account_delete.py).
ARCHIVE_USERNAME = "ic_history_archive"
ARCHIVE_EMAIL = "ic-history-archive@system.invalid"

USERNAME_ERROR = "Username must be 3-150 characters without spaces"
EMAIL_ERROR = "Please enter a valid email address"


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


def clean_username(value: Any) -> str:
    """The stripped username, or AccountFieldError (USERNAME_INVALID)."""
    name = value.strip() if isinstance(value, str) else ""
    if (
        len(name) < 3
        or len(name) > MAX_USERNAME
        or any(c.isspace() for c in name)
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
        or any(c.isspace() for c in email)
        or is_reserved_email(email)
    ):
        raise AccountFieldError(EMAIL_ERROR, "EMAIL_INVALID")
    return email


def taken_by_another(cursor, column: str, value: str, own_id: Optional[int] = None) -> bool:
    """True when another account holds this username or email in any letter case."""
    if column not in ("username", "email"):
        raise ValueError(column)
    # Compared here and not with SQL LOWER(), which lowercases some letters differently from the
    # lockout key (Greek final sigma, or anything but ASCII under the C locale).
    wanted = fold_name(value)
    cursor.execute(f"SELECT id, {column} FROM users")
    return any(row["id"] != own_id and fold_name(row[column]) == wanted for row in cursor.fetchall())
