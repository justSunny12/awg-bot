"""ident.py — описатель идентичности между хостами: кто администратор, привязками поставщика.

Описатель — перечень записей `{"p": поставщик, "s": номер аккаунта, "h": короткое имя?}`, первая —
основная. Едет разделом `admin` документа шлюзу и в теле `join_ok` (`wire/gwchan`), в словах пары серверов
(`wire/pair`, область резерва). Разбор строгий: лишнее поле, не тот тип, не та форма — отказ целиком,
кодом. Номера аккаунта из привязки здесь не выводят: его отдаёт `identity` полем привязки
(`Binding.subject`); прежняя функция `account` в провод не входит.
"""
from __future__ import annotations

from typing import Final, Literal

PROVIDER: Final = "telegram"             # единственный поставщик описателя; литерала `"telegram"` вне этого места в проводе нет
MAX: Final = 4                           # привязок в описателе — не больше
PRINT_LEN: Final = 16
SUBJECT_MAX: Final = 20                  # знаков номера аккаунта
HANDLE_MAX: Final = 32                   # знаков короткого имени без «@»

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
    ...


def subjects(descriptor: list[Entry]) -> list[str]:
    """Номера привязок по порядку."""
    ...


def descriptor_print(descriptor: list[Entry]) -> str:
    """Отпечаток описателя — над номерами, не над именами и не над порядком (имя от другой стороны не
    доверенное, сверяется состав): sha256 от «awgbot idwire 1» и строк «p:s» по номеру, `PRINT_LEN` знаков."""
    ...
