"""model.py — типы договора модуля identity: участники, привязки у поставщиков, коды.

Участник — человек; что он у поставщика, — привязка (поставщик, номер у поставщика). К Telegram не
привязан ни участник, ни правило: иной способ входа — новый поставщик в `Provider` (и во входах
`access.model.Via`), без новых полей и без заготовок под него.

Форма кодов, которые человек предъявляет, — здесь: бот узнаёт код по форме, импортируя этот договор.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.access.model import ParticipantId, StoredRole
from awgbot.proto.types import Hidden, Max, Min, Moment

Provider = Literal["telegram", "cli"]                    # `cli` — терминал хоста (`cli:root`)
# поставщики, через которых участнику можно написать: «основная привязка чата» — первая по
# времени появления среди них
CHAT: Final[frozenset[Provider]] = frozenset({"telegram"})
Role = StoredRole
Purpose = Literal["profile", "holder", "admin"]          # что открывает код
TargetPurpose = Literal["profile", "holder"]             # коды с целью: профиль, устройство
AdminMode = Literal["first", "add", "replace"]
# что принятый код администратора изменил: `same` — аккаунт уже был администратором, привязки те же
AdminChange = Literal["first", "added", "replaced", "same"]

TargetId = Annotated[int, Min(1)]                        # номер профиля или устройства — по назначению кода
Subject = Annotated[str, Min(1), Max(64)]                # кто это у поставщика
Label = Annotated[str, Max(128)]                         # имя у поставщика; пусто — не назвал
Handle = Annotated[str, Max(64)]                         # короткое имя у поставщика (без «@»)
# секрет: ответ выпуска отдаётся один раз (повтор тем же ключом — `failed{shown_once}`), предъявленный код
# не входит в отпечаток повтора
Code = Annotated[str, Min(8), Max(64), Hidden()]
Bindings = Annotated[list["BindingRef"], Max(8)]
Adapter = Annotated[str, Min(1), Max(64)]                # кому аккаунт писал: `telegram:<номер бота>`
StaleLimit = Annotated[int, Min(1), Max(500)]

CODE_BODY: Final = 11                                    # знаков после буквы назначения — как у выданных ссылок
CODE_ALPHABET: Final = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
PREFIX: Final[dict[Purpose, str]] = {"profile": "C", "holder": "F", "admin": "A"}


def purpose_of(code: object) -> Purpose | None:
    """Назначение кода по букве; `None` — текст не по форме кода (буква назначения, затем
    `CODE_BODY` знаков `CODE_ALPHABET`)."""
    if not isinstance(code, str) or len(code) != 1 + CODE_BODY:
        return None
    if not frozenset(CODE_ALPHABET).issuperset(code[1:]):
        return None
    return next((purpose for purpose, letter in PREFIX.items() if letter == code[0]), None)


def admin_shaped(text: object) -> bool:
    """Текст сообщения — код администратора по форме (пробелы по краям не в счёт)."""
    return purpose_of(str(text or "").strip()) == "admin"


ADMIN_FIRST_CODE_S: Final = 86400                        # срок кода «первый»: выданный установщиком можно ввести в течение суток
ADMIN_CODE_S: Final = 600                                # срок кодов «добавить» и «заменить»
ADMIN_MISS_MAX: Final = 5                                # неверных кодов администратора на актора
ADMIN_MISS_WINDOW_S: Final = 600                         # за это окно
TELEGRAM_MAX: Final = 4                                  # привязок Telegram у одного участника
SEEN_REFRESH_S: Final = 86400                            # отметка «написал» без перемен пишется не чаще раза в сутки


@dataclass(frozen=True)
class Binding:
    provider: Provider
    subject: Subject
    label: Label
    handle: Handle
    seen_at: Moment | None                               # когда аккаунт писал в последний раз (и сверено имя)
    seen_by: Adapter | None                              # какому адаптеру он писал; `None` — не писал ни одному
    created_at: Moment


@dataclass(frozen=True)
class BindingRef:
    provider: Provider
    subject: Subject
    label: Label
    handle: Handle


@dataclass(frozen=True)
class Participant:
    id: ParticipantId
    name: Label                                          # подпись, если у профиля имени нет
    roles: list[Role]
    bindings: list[Binding]                              # по порядку появления
    chat: Binding | None                                 # основная привязка чата (`CHAT`); `None` — написать некуда


@dataclass(frozen=True)
class Issued:
    """Выпущенный код — показывается один раз: в базе только хэш."""
    code: Code
    expires_at: Moment | None


@dataclass(frozen=True)
class Claimed:
    """Что открыл предъявленный код. `target` — профиль (`profile`) или устройство (`holder`);
    у `admin` — `None`. `change` — только у `admin`. `dropped` — привязки, снятые кодом «заменить»."""
    purpose: Purpose
    participant: ParticipantId
    fresh: bool
    target: TargetId | None
    change: AdminChange | None
    dropped: list[Binding]


# причины `failed{why}`
Failed = Literal["code_unknown", "code_expired", "target_gone", "bound_elsewhere", "has_access", "admin_exists",
                 "no_admin", "bindings_full", "no_participant"]
CODE_UNKNOWN: Final = "code_unknown"
CODE_EXPIRED: Final = "code_expired"
TARGET_GONE: Final = "target_gone"
BOUND_ELSEWHERE: Final = "bound_elsewhere"               # данные — `Bound`
HAS_ACCESS: Final = "has_access"
ADMIN_EXISTS: Final = "admin_exists"
NO_ADMIN: Final = "no_admin"
BINDINGS_FULL: Final = "bindings_full"                   # данные — `Full`
NO_PARTICIPANT: Final = "no_participant"
# причины `denied{why}`; `owner` — код модуля прав (`seen` чужой привязки от человека)
Denied = Literal["not_telegram", "too_many"]
NOT_TELEGRAM: Final = "not_telegram"
TOO_MANY: Final = "too_many"


@dataclass(frozen=True)
class Bound:
    """Данные отказа `bound_elsewhere`: у кого привязка."""
    participant: ParticipantId


@dataclass(frozen=True)
class Full:
    """Данные отказа `bindings_full`: предел привязок."""
    limit: Annotated[int, Min(1)]


__all__ = ["ADMIN_CODE_S", "ADMIN_FIRST_CODE_S", "ADMIN_MISS_MAX", "ADMIN_MISS_WINDOW_S", "Adapter", "AdminChange", "AdminMode", "Binding",
           "BindingRef", "Bindings", "Bound", "CHAT", "CODE_ALPHABET", "CODE_BODY", "Claimed", "Code", "Denied", "Failed",
           "Full", "Handle", "Issued", "Label", "PREFIX", "Participant", "Provider", "Purpose", "Role", "SEEN_REFRESH_S",
           "StaleLimit", "Subject", "TELEGRAM_MAX", "TargetId", "TargetPurpose", "admin_shaped", "purpose_of"]
