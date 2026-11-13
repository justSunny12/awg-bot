"""model.py — типы договора модуля identity и слова причин отказа.

Участник — тот, кто действует: человек со своими привязками у поставщиков
(`telegram:<id>`, `cli:root`, `apikey:<id>`). Профиль и устройства — не здесь:
участник, у которого есть профиль, — пользователь, профиль вида «гость» —
держатель переданного устройства; здесь хранятся только роли без профиля.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal, Mapping

from awgbot.common import codeform
from awgbot.proto.types import Actor, Max, Min, Moment

Provider = Literal["telegram", "cli", "apikey"]
Role = Literal["admin", "peer_admin"]
Purpose = Literal["profile", "holder", "admin"]          # что открывает код
TargetPurpose = Literal["profile", "holder"]             # коды с целью: профиль, устройство
AdminMode = Literal["first", "add", "replace"]

ParticipantId = Annotated[int, Min(1)]
TargetId = Annotated[int, Min(1)]                        # id профиля или устройства — по назначению кода
Subject = Annotated[str, Min(1), Max(64)]                # кто это у поставщика: id Telegram, `root`, id ключа
Label = Annotated[str, Max(128)]                         # имя у поставщика
Handle = Annotated[str, Max(64)]                         # короткое имя у поставщика (без «@»)
Code = Annotated[str, Min(8), Max(64)]                   # код, как его видит человек
KeyId = Annotated[str, Min(8), Max(8)]                   # id ключа API: 8 знаков [a-z0-9]
KeyText = Annotated[str, Min(16), Max(128)]              # ключ целиком: `awg_<id>_<секрет>`

# форма кода (буква назначения и тело) — общая с ботом: он узнаёт код по форме, не спрашивая агента
CODE_BODY: Final = codeform.CODE_BODY
CODE_ALPHABET: Final = codeform.CODE_ALPHABET
PREFIX: Final[Mapping[str, str]] = codeform.PREFIX
ADMIN_CODE_S: Final = 600                                # код администратора живёт десять минут
# неверных кодов администратора от одного актора за окно — не больше: дальше отказ без сверки кода
ADMIN_MISS_MAX: Final = 5
ADMIN_MISS_WINDOW_S: Final = 600
KEY_PREFIX: Final = "awg"
KEY_SECRET_BYTES: Final = 32
TELEGRAM_MAX: Final = 4                                  # привязок Telegram у одного участника — не больше


@dataclass(frozen=True)
class Binding:
    """Привязка участника у поставщика. `label`, `handle` и `seen_at` — что
    поставщик сказал об имени и когда это сверяли в последний раз."""
    provider: Provider
    subject: Subject
    label: Label
    handle: Handle
    seen_at: Moment | None
    created_at: Moment


@dataclass(frozen=True)
class BindingRef:
    """Привязка, которую называет вызывающий: у кого и как он там зовётся."""
    provider: Provider
    subject: Subject
    label: Label
    handle: Handle


@dataclass(frozen=True)
class Participant:
    id: ParticipantId
    name: Label                                          # подпись, если у профиля имени нет
    roles: list[Role]
    bindings: list[Binding]                              # по порядку появления: первая Telegram — основная


@dataclass(frozen=True)
class Issued:
    """Выпущенный код — показывается один раз: в базе остаётся только его хэш.
    `expires_at` — срок (`None` — до использования или перевыпуска)."""
    code: Code
    expires_at: Moment | None


@dataclass(frozen=True)
class Claimed:
    """Что открыл предъявленный код. `participant` — участник предъявившего (после
    кода он есть всегда), `fresh` — заведён этим вызовом. `target` — профиль
    (`profile`) или устройство (`holder`); у `admin` — `None`. `dropped` —
    привязки, снятые у администратора кодом «заменить» (им сообщают о смене
    доступа); у остальных кодов пусто."""
    purpose: Purpose
    participant: ParticipantId
    fresh: bool
    target: TargetId | None
    dropped: list[Binding]


@dataclass(frozen=True)
class Key:
    """Ключ API без секрета: чей, когда выпущен, когда им пользовались, отозван ли."""
    id: KeyId
    participant: ParticipantId
    created_at: Moment
    last_used_at: Moment | None
    revoked_at: Moment | None


@dataclass(frozen=True)
class KeyIssued:
    """Выпущенный ключ — показывается один раз: в базе остаётся хэш секрета."""
    id: KeyId
    key: KeyText


@dataclass(frozen=True)
class KeyOwner:
    """Чей ключ предъявлен: актор сессии и его участник."""
    actor: Actor
    participant: ParticipantId


# причины отказов (`failed{why}` — предметная причина, `denied{why}` — нельзя этому актору)
CODE_UNKNOWN: Final = "code_unknown"                     # такого кода нет: не выпускался, уже использован, перевыпущен
CODE_EXPIRED: Final = "code_expired"
TARGET_GONE: Final = "target_gone"                       # профиля или устройства, которому выпущен код, больше нет
BOUND_ELSEWHERE: Final = "bound_elsewhere"               # аккаунт уже привязан к другому участнику (`data.participant`)
HAS_ACCESS: Final = "has_access"                         # у предъявившего уже есть свой профиль
ADMIN_EXISTS: Final = "admin_exists"                     # «первый» код, а администратор назначен
NO_ADMIN: Final = "no_admin"                             # «добавить»/«заменить», а администратора нет
BINDINGS_FULL: Final = "bindings_full"                   # привязок Telegram у участника уже `TELEGRAM_MAX`
NOT_TELEGRAM: Final = "not_telegram"                     # код предъявляют только из Telegram
TOO_MANY: Final = "too_many"                             # неверных кодов администратора от актора — предел за окно
KEY_UNKNOWN: Final = "key_unknown"                       # ключа нет, он отозван или секрет не тот — одним словом
NO_PARTICIPANT: Final = "no_participant"
LAST_ADMIN: Final = "last_admin"                         # роль администратора не снимается с единственного
# решения этой базы сейчас пишет второй сервер пары (`data.peer` — его имя): ничего не записано, код жив
AWAY: Final = "reserve_away"
