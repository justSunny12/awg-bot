"""codes.py — форма кодов и ключей API: выпуск, хэш, разбор предъявленного.

Код и секрет ключа выходят отсюда только вызывающему, который покажет их
человеку один раз; в базу идёт их sha256. Разбор предъявленного — до базы:
текст не по форме отвергается, не став запросом.
"""
from __future__ import annotations

import base64
import hashlib
import re
import secrets
import string
from typing import Final, Mapping

from awgbot.agent.identity.model import CODE_ALPHABET, CODE_BODY, KEY_PREFIX, KEY_SECRET_BYTES, PREFIX, Purpose

KEY_ID_LEN: Final = 8
KEY_ID_ALPHABET: Final = string.ascii_lowercase + string.digits
SECRET_LEN: Final = len(base64.urlsafe_b64encode(bytes(KEY_SECRET_BYTES)).rstrip(b"="))

_PURPOSES: Final[tuple[Purpose, ...]] = ("profile", "holder", "admin")
_BY_PREFIX: Final[Mapping[str, Purpose]] = {PREFIX[p]: p for p in _PURPOSES}
_BODY: Final = frozenset(CODE_ALPHABET)
_KEY: Final = re.compile(rf"{re.escape(KEY_PREFIX)}_([a-z0-9]{{{KEY_ID_LEN}}})_([A-Za-z0-9_-]{{{SECRET_LEN}}})")


def digest(text: str) -> str:
    """sha256 hex строки — так код и секрет ключа лежат в базе."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def new_code(purpose: Purpose) -> str:
    """Буква назначения и тело из `CODE_ALPHABET`: назначение видно по коду до базы."""
    return PREFIX[purpose] + "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_BODY))


def purpose_of(code: object) -> Purpose | None:
    """Назначение кода по букве; `None` — текст не по форме кода."""
    if not isinstance(code, str) or len(code) != 1 + CODE_BODY:
        return None
    if not _BODY.issuperset(code[1:]):
        return None
    return _BY_PREFIX.get(code[0])


def new_key_id() -> str:
    return "".join(secrets.choice(KEY_ID_ALPHABET) for _ in range(KEY_ID_LEN))


def new_secret() -> str:
    """`KEY_SECRET_BYTES` случайных байт в base64url без «=»."""
    return base64.urlsafe_b64encode(secrets.token_bytes(KEY_SECRET_BYTES)).rstrip(b"=").decode("ascii")


def key_text(kid: str, secret: str) -> str:
    return f"{KEY_PREFIX}_{kid}_{secret}"


def parse_key(text: object) -> tuple[str, str] | None:
    """(id, секрет) ключа `awg_<id>_<секрет>`; `None` — текст не по форме."""
    if not isinstance(text, str):
        return None
    found = _KEY.fullmatch(text)
    return None if found is None else (found.group(1), found.group(2))
