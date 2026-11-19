"""ports.py — что подпакет берёт у нижних модулей: узкие протоколы по их договорам и швы сборки. Ответы — типами
договоров владельцев. Где операции у владельца ещё нет, это сказано у метода: исполняет названный модуль."""
from __future__ import annotations

import os
from typing import Callable, Mapping, Protocol, Sequence

from awgbot.agent.channels.telegram.model import UiScope
from awgbot.agent.peers.model import IfaceImage
from awgbot.agent.resolver.model import Admin
from awgbot.proto.types import Addr4, Fd, IfAddr4, IfName

Mono = Callable[[], float]                    # монотонные часы процесса: сроки отметки, отправки, отступа
Rnd = Callable[[], float]                     # случайность [0, 1): сдвиг планового срока


class Peers(Protocol):
    """`peers` (`package_image`, `addrs` — есть в его договоре): образ интерфейсов сервера для пакета, основной
    первым, и адреса интерфейса из его конфига — второй из них (ответчик кворума) в образе не виден."""

    def package_image(self) -> list[IfaceImage]: ...

    def addrs(self, iface: IfName) -> list[IfAddr4]: ...


class Devices(Protocol):
    """`devices.admin_addresses` — адреса устройств администратора (резолвер зоны их узнаёт)."""

    def admin_addresses(self) -> list[Addr4]: ...


class Resolver(Protocol):
    """`resolver`: резолвер администратора (`admin` — есть в договоре) и то, чего в договоре нет: вышестоящие DNS
    резолвера пользователей и адрес резолвера двойников окна переезда."""

    def admin(self) -> Admin: ...

    def upstreams(self) -> list[Addr4]:
        """Вышестоящие DNS резолвера пользователей (строки `server=` его файла, не больше восьми) — резолвер зоны
        второго сервера ходит к ним же. Нет файла — пусто. Исполняет `resolver` (операции в договоре нет)."""

    def moving_addr(self) -> Addr4 | None:
        """Адрес резолвера двойников окна переезда (настройка `app.awg.migration_dns`, её пишет `moving_start`);
        `None` — двойникам свой резолвер не назначен. Исполняет `resolver` (операции в договоре нет)."""


class Telegram(Protocol):
    """`channels.telegram.ui_export` — часть интерфейса бота дескриптором (непрозрачные байты)."""

    def ui_export(self, scope: UiScope) -> Fd: ...


class Routing(Protocol):
    """`routing`: кэш общих списков РФ-доступа — гостю, у которого источники списков недоступны."""

    def lists_export(self) -> Mapping[str, Sequence[str]]:
        """Кэш общих списков: вид списка → строки (как лежат в кэше, пустых строк нет). Кэша нет — пусто. Исполняет
        `routing` (операции в договоре нет: кэш — его ключ состояния)."""


class BotToken(Protocol):
    """Токен бота установки — гостю, чтобы он отвечал за основу (секрет: только в часть `conf.bot` под `K`)."""

    def bot_token(self) -> str | None:
        """Токен бота установки; `None` — бот не настроен. Исполняет `channels.telegram` либо служба хоста (файл
        окружения бота агент сам не читает; операции нет ни в одном договоре)."""


class ConfFiles(Protocol):
    """Содержимое файлов настроек для частей `conf.*` и `app_guest`: по нему собирается прежний вид каждого файла
    (`confparts`). Исполняет `settings` (операции в договоре нет: `get` — только названными ключами, `kept` — только
    ключи с признаком `keep`)."""

    def files(self) -> Mapping[str, Mapping[str, object]]:
        """Файл раскладки → ключ «основа.путь» → значение, как лежат в файлах (умолчаний нет)."""

    def broken(self) -> Mapping[str, str]:
        """Файлы раскладки, которые не разобрались: файл → текст системы."""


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


__all__ = ["BotToken", "ConfFiles", "Devices", "Mono", "Peers", "Resolver", "Rnd", "Routing", "Telegram", "read_fd"]
