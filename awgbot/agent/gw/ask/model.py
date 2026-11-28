"""model.py — типы договора gw.ask: вопросы человеку на шлюзе («сервер прислал значение, отличное от стоящего»).

Модуль ведёт очередь, порядок и события вопроса; значений, отпечатков и применения не знает — это у владельца
вопроса (`gw.cfg`, `gw.rekey`, `gw.keep`) за портом `Asker` (`gw/ask/api.py`). Значений секретов в вопросе нет.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.wire.gwchan.doc import Print
from awgbot.agent.wire.gwchan.keep import KeepGroup
from awgbot.proto.types import Max, Min, Moment, SysText

# раздел вопроса: ключи линка, аплинк, администратор, почта, копия настроек (после восстановления сервера / с
# прежнего устройства слота / с этой же машины) — в этом порядке очереди
Section = Literal["link", "uplink", "admin", "mail", "keep", "keep_dev", "keep_same"]
ORDER: Final[tuple[Section, ...]] = ("link", "uplink", "admin", "mail", "keep", "keep_dev", "keep_same")
KeyPrint = Annotated[str, Max(16)]               # «ab12 cd34» — `wire.gwchan.prints.key_fp`
Subject = Annotated[str, Min(1), Max(20)]
MailPart = Literal["box", "servers"]


@dataclass(frozen=True)
class Binding:
    """Привязка в вопросе об администраторе: номер аккаунта и короткое имя, как прислал сервер (не доверенное)."""
    subject: Subject
    handle: Annotated[str, Max(32)]


@dataclass(frozen=True)
class LinkQ:
    key_print: KeyPrint
    carries: bool                                # линк сейчас несёт трафик пользователей: переключение его прервёт


@dataclass(frozen=True)
class UplinkQ:
    key_print: KeyPrint
    device: Annotated[str, Max(8)]


@dataclass(frozen=True)
class AdminQ:
    adds: tuple[Binding, ...]
    drops: tuple[Binding, ...]


@dataclass(frozen=True)
class MailQ:
    parts: tuple[MailPart, ...]


@dataclass(frozen=True)
class KeepQ:
    """Копия настроек: с другого ли устройства, имя сервера-источника (данные, не слова), когда снята, какие
    группы отличаются; `backup_at` — от какой резервной копии сервера блок (поле `from` слова `keep_back`: сервер
    восстановлен из копии от этого момента; не назван или не разобран — `None`)."""
    other: bool
    source: Annotated[str, Max(64)]
    at: Moment | None
    groups: tuple[KeepGroup, ...]
    backup_at: Moment | None = None


# поле варианта раздела: копия настроек любого происхождения — одним видом
_VARIANT: Final[dict[Section, str]] ={"link": "link", "uplink": "uplink", "admin": "admin", "mail": "mail",
                                   "keep": "keep", "keep_dev": "keep", "keep_same": "keep"}


@dataclass(frozen=True)
class Question:
    """Висящий вопрос: раздел, отпечаток серверного значения (на него отвечают) и чем отличается — полем раздела
    (`link`, `uplink`, `admin`, `mail` — одноимённым; `keep`, `keep_dev`, `keep_same` — `keep`); прочие поля
    вариантов — `None`."""
    section: Section
    server_print: Print
    link: LinkQ | None = None
    uplink: UplinkQ | None = None
    admin: AdminQ | None = None
    mail: MailQ | None = None
    keep: KeepQ | None = None

    def wire_problem(self) -> str | None:
        """Имя нарушенного инварианта; `None` — заполнено ровно одно поле варианта, и это поле раздела."""
        filled = [name for name in ("link", "uplink", "admin", "mail", "keep") if getattr(self, name) is not None]
        return None if filled == [_VARIANT[self.section]] else "question_variant"


Warn = Literal["", "mail_check"]                 # принято и записано, но проверка после применения не прошла


@dataclass(frozen=True)
class Answered:
    """Ответ принят: раздел, что решено; `warn` — почта сохранена, вход в ящик не вышел (`detail` — текст системы)."""
    section: Section
    accepted: bool
    warn: Warn = ""
    detail: SysText = ""


# как вопрос перестал висеть: ответили (чат или терминал) / сервер отозвал или прислал прежнее / стоящее поправили
# руками / вытеснен вопросом другого вида того же раздела / срок вышел
CloseHow = Literal["answered", "server", "hand", "superseded", "expired"]

# ── отказы `answer` ──────────────────────────────────────────────────────────
STALE: Final = "stale"                           # failed{why}: вопроса нет или он о другом значении — ничего не тронуто
APPLYING: Final = "applying"                     # busy{why}: обвязка занята, вопрос остаётся
# failed{why, detail, back_detail}: принять не удалось
NotApplied = Literal["bound_elsewhere", "admin_not_replaced", "not_written", "uplink_refused", "uplink_reverted",
                     "uplink_revert_failed", "uplink_revert_pending", "keep_not_applied"]

SETTINGS: Final = ()

__all__ = ["APPLYING", "AdminQ", "Answered", "Binding", "CloseHow", "KeepQ", "KeyPrint", "LinkQ", "MailPart",
           "MailQ", "NotApplied", "ORDER", "Question", "SETTINGS", "STALE", "Section", "Subject", "UplinkQ", "Warn"]
