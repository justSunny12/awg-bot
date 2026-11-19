"""ports.py — что подпакет берёт у нижних модулей: узкие протоколы по их договорам (исполняют сами модули) и швы
сборки. Ответы — типами договоров владельцев."""
from __future__ import annotations

import os
from typing import Callable, Mapping, Protocol, Sequence

from awgbot.agent.channels.telegram.model import UiScope
from awgbot.agent.peers.model import IfaceImage
from awgbot.agent.resolver.model import Admin
from awgbot.proto.types import Addr4, Bytes, Fd, IfAddr4, IfName

Mono = Callable[[], float]                    # монотонные часы процесса: сроки отметки, отправки, отступа
Rnd = Callable[[], float]                     # случайность [0, 1): сдвиг планового срока
Lists = Callable[[], Mapping[str, Sequence[str]]]      # кэш общих списков РФ-доступа: вид → строки
Token = Callable[[], str | None]              # токен бота установки для части `conf.bot`


class Peers(Protocol):
    """`peers`: образ интерфейсов сервера для пакета и адреса интерфейса (второй — ответчик кворума)."""

    def package_image(self) -> list[IfaceImage]: ...

    def addrs(self, iface: IfName) -> list[IfAddr4]: ...


class Devices(Protocol):
    def admin_addresses(self) -> list[Addr4]: ...


class Resolver(Protocol):
    def admin(self) -> Admin: ...


class Telegram(Protocol):
    """`channels.telegram`: часть интерфейса бота дескриптором (непрозрачные байты)."""

    def ui_export(self, scope: UiScope) -> Fd: ...


class Health(Protocol):
    def memory(self) -> Bytes | None: ...


def read_fd(fd: Fd, limit: int) -> bytes:
    """Байты дескриптора целиком (не больше `limit`) и закрыть его; длиннее — `ValueError`."""
    chunks: list[bytes] = []
    size = 0
    try:
        while True:
            got = os.read(int(fd), 1 << 16)
            if not got:
                break
            size += len(got)
            if size > limit:
                raise ValueError("part too long")
            chunks.append(got)
    finally:
        os.close(int(fd))
    return b"".join(chunks)


__all__ = ["Devices", "Health", "Lists", "Mono", "Peers", "Resolver", "Rnd", "Telegram", "Token", "read_fd"]
