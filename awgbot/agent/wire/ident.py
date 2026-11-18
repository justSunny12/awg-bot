"""ident.py — описатель идентичности между хостами: кто администратор, привязками поставщика.

Описатель — перечень записей `{"p": поставщик, "s": номер аккаунта, "h": короткое имя?}`, первая —
основная. Едет разделом `admin` документа шлюзу и в теле `join_ok` (`wire/gwchan`), в словах пары серверов
(`wire/pair`, область резерва). Разбор строгий: лишнее поле, не тот тип, не та форма — отказ целиком,
кодом. Номера аккаунта из привязки здесь не выводят: его отдаёт `identity` полем привязки
(`Binding.subject`); прежняя функция `account` в провод не входит.
"""
from __future__ import annotations

import hashlib
import re
from typing import Final, Literal

PROVIDER: Final = "telegram"             # единственный поставщик описателя; литерала `"telegram"` вне этого места в проводе нет
MAX: Final = 4                           # привязок в описателе — не больше
PRINT_LEN: Final = 16
SUBJECT_MAX: Final = 20                  # знаков номера аккаунта
HANDLE_MAX: Final = 32                   # знаков короткого имени без «@»
_SUBJECT: Final = re.compile(r"[1-9][0-9]{0,19}\Z")
_HANDLE: Final = re.compile(r"[A-Za-z0-9_]{1,32}\Z")
_KEYS: Final = frozenset({"p", "s", "h"})

IdWhy = Literal["not_list", "too_many", "not_dict", "extra_key", "provider", "subject", "handle", "duplicate"]

Entry = dict[str, str]                   # {"p", "s"[, "h"]}


class IdWireError(ValueError):
    """Описатель не принят: `why` — код."""

    def __init__(self, why: IdWhy) -> None:
        super().__init__(why)
        self.why: IdWhy = why


def check_descriptor(raw: object) -> list[Entry]:
    """Описатель с провода — в проверенный перечень в том же порядке (первая — основная); пустой — без
    привязок. Номер — `[1-9][0-9]{0,19}`, имя — `[A-Za-z0-9_]{1,32}`, номера не повторяются."""
    if not isinstance(raw, list):
        raise IdWireError("not_list")
    if len(raw) > MAX:
        raise IdWireError("too_many")
    out: list[Entry] = []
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


def subjects(descriptor: list[Entry]) -> list[str]:
    """Номера привязок по порядку."""
    return [entry["s"] for entry in descriptor]


def descriptor_print(descriptor: list[Entry]) -> str:
    """Отпечаток описателя — над номерами, не над именами и не над порядком (имя от другой стороны не
    доверенное, сверяется состав): sha256 от «awgbot idwire 1» и строк «p:s» по номеру, `PRINT_LEN` знаков."""
    text = "".join(f"{entry['p']}:{entry['s']}\n" for entry in sorted(descriptor, key=lambda e: e["s"]))
    return hashlib.sha256(f"awgbot idwire 1\n{text}".encode()).hexdigest()[:PRINT_LEN]
