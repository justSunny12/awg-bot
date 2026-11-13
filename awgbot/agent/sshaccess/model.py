"""model.py — типы договора модуля sshaccess (роль сервера)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.proto.types import Max, Port

OwnerKind = Literal["", "omv", "generator"]              # кто владеет конфигом sshd: никто / OMV / иная программа


@dataclass(frozen=True)
class PortFact:
    """Порт входа: `conf` — в настройках (его держит фильтр); `listening` — на
    каком слушает sshd (`None` — не запущен); `drift` — они разошлись; `known`
    — порты прочитаны (нет — служба хоста не ответила: это не «sshd не запущен»)."""
    conf: Port
    listening: Port | None
    ports: list[Port]
    drift: bool
    known: bool


@dataclass(frozen=True)
class SshdOwner:
    """Кто владеет конфигом sshd. `where` — где человеку менять порт; `port` —
    порт по мнению владельца (`None` — не узнать); `detail` — найденная строка."""
    kind: OwnerKind
    where: Annotated[str, Max(200)]
    port: Port | None
    detail: Annotated[str, Max(300)]
    files: list[Annotated[str, Max(4096)]]


What = Literal[
    "port_followed",         # порт сменил владелец конфига — фильтр переведён на новый порт
    "port_locked",           # sshd слушает другой порт, владельца нет — вход закрыт
    "open_to_all",           # имена списка входа не резолвятся, адресов нет — вход открыт всем
]


@dataclass(frozen=True)
class SshNote:
    """Что сказать администратору по такту."""
    what: What
    conf: Port | None = None
    listening: Port | None = None
    owner: OwnerKind = ""
    names: tuple[Annotated[str, Max(253)], ...] = ()


# причины отказов `failed{why}`
FOREIGN_OWNER: Final = "foreign_owner"                   # конфигом sshd владеет другая программа (`data`: kind, where, listening)
SAME: Final = "same"                                     # этот порт уже выбран (`data.port`)
BUSY: Final = "busy"                                     # порт занят (`data.by` — кем, `data.port`)
SSHD: Final = "sshd"                                     # sshd новый порт не принял: настройка возвращена
