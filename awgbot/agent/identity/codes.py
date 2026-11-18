"""codes.py — выпуск и хэш кодов.

Код выходит отсюда только вызывающему, который покажет его человеку один раз; в базу идёт его
sha256. Разбор предъявленного — до базы (`model.purpose_of`): текст не по форме отвергается, не
став запросом.
"""
from __future__ import annotations

import hashlib
import secrets

from awgbot.agent.identity.model import CODE_ALPHABET, CODE_BODY, PREFIX, Purpose


def digest(text: str) -> str:
    """sha256 hex строки — так код лежит в базе."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def new_code(purpose: Purpose) -> str:
    """Буква назначения и тело из `CODE_ALPHABET`: назначение видно по коду до базы."""
    return PREFIX[purpose] + "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_BODY))
