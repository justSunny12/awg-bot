"""idwire.py — описатель идентичности на проводе между хостами.

Описатель называет человека его привязками у поставщика: перечень записей
`{"p": "telegram", "s": "<номер>", "h": "<короткое имя>"}`. Номер — то, по чему
привязку сверяют; короткое имя — подсказка для показа, от другой стороны оно
не доверенное и в отпечаток не входит. Между хостами называются только
привязки Telegram: терминал и ключи API — местные.

Один формат у канала шлюза и у пары серверов. Разбор строгий: лишнее поле,
не тот тип, повтор номера, перечень длиннее предела — отказ целиком.
"""
from __future__ import annotations

import hashlib
import re
from typing import Final

PROVIDER: Final = "telegram"
MAX: Final = 4                                           # привязок в описателе — не больше
PRINT_LEN: Final = 16
_SUBJECT: Final = re.compile(r"[1-9][0-9]{0,19}\Z")      # номер аккаунта Telegram
_HANDLE: Final = re.compile(r"[A-Za-z0-9_]{1,32}\Z")     # короткое имя без «@»
_KEYS: Final = frozenset({"p", "s", "h"})


class IdWireError(ValueError):
    """Описатель не принят; причина — кодовым словом: `not_list`, `too_many`,
    `not_dict`, `extra_key`, `provider`, `subject`, `handle`, `duplicate`."""


def check_descriptor(raw: object) -> list[dict[str, str]]:
    """Описатель с провода — в проверенный перечень записей `{"p", "s"[, "h"]}` в
    том же порядке (первая — основная). Пустой перечень — описатель без привязок."""
    if not isinstance(raw, list):
        raise IdWireError("not_list")
    if len(raw) > MAX:
        raise IdWireError("too_many")
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise IdWireError("not_dict")
        if not set(item) <= _KEYS:
            raise IdWireError("extra_key")
        if item.get("p") != PROVIDER:
            raise IdWireError("provider")
        subject = item.get("s")
        if not isinstance(subject, str) or _SUBJECT.match(subject) is None:
            raise IdWireError("subject")
        if subject in seen:
            raise IdWireError("duplicate")
        seen.add(subject)
        entry = {"p": PROVIDER, "s": subject}
        if "h" in item:
            handle = item["h"]
            if not isinstance(handle, str) or _HANDLE.match(handle) is None:
                raise IdWireError("handle")
            entry["h"] = handle
        out.append(entry)
    return out


def account(subject: object) -> int | None:
    """Номер аккаунта Telegram из строки привязки или актора; не по форме номера — `None`."""
    s = str(subject or "")
    return int(s) if _SUBJECT.match(s) else None


def subjects(descriptor: list[dict[str, str]]) -> list[str]:
    """Номера привязок описателя — по порядку."""
    return [entry["s"] for entry in descriptor]


def descriptor_print(descriptor: list[dict[str, str]]) -> str:
    """Отпечаток описателя — над номерами, не над именами и не над порядком:
    имя от другой стороны не доверенное, а сверяется состав привязок."""
    text = "".join(f"{entry['p']}:{entry['s']}\n" for entry in sorted(descriptor, key=lambda e: e["s"]))
    return hashlib.sha256(f"awgbot idwire 1\n{text}".encode()).hexdigest()[:PRINT_LEN]
