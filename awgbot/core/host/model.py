"""model.py — типы договора модуля host."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal

from awgbot.core.job.model import Started
from awgbot.core.link.model import Script
from awgbot.proto.types import Max, Port

PROC = 64                                # знаков в имени процесса, который держит порт
WHERE = 160                              # знаков в подсказке «где менять порт»
DETAIL = 240                             # знаков найденной строки шапки
PATH = 256                               # знаков в пути файла конфига
FILES = 8                                # файлов, по которым узнан владелец
DEV = 64                                 # знаков в имени блочного устройства (`/dev/…`)
MODVER = 64                              # знаков в версии и в srcversion модуля ядра
# Потолок задания смены порта, с: худший путь — проверки (sshd -t, sshd -T, is-enabled — по 20),
# перечитка юнитов (20), остановка и перезапуск (по 60), ожидание слушателя (5 и проба 20),
# откат (перечитка 20 и те же две команды по 60) — 365; дольше вызывающий задание не ждёт
PORT_PUT_S = 400
# слова итога задания смены порта, при которых `out` — причина для человека (прочее — сбой самого задания)
PORT_PUT_HOWS = ("read", "listen", "write", "check", "effective", "restart", "silent", "timeout", "program")
# Своя шапка главного файла конфига: о владельце судят по шапке чужого файла — и core сам оставляет
# такую же метку, чтобы другой инструмент (и человек) видел, кто держит порт. Только про порт:
# остальное в файле не трогается и не генерируется.
OUR_HEAD = ("# Port managed by awg-bot (Telegram bot: «🛡 SSH-доступ» → «🅿️ Порт»).\n"
            "# Change the SSH port in the bot, not here: it keeps the host firewall on this port.\n"
            "# Other settings in this file are not touched by awg-bot.\n")
SshdKind = Literal["", "omv", "generator"]   # никто (правит бот), openmediavault, иная программа
Smart = Literal["OK", "FAIL"]                # вердикт SMART: диск здоров, диск сам сообщает об отказе


@dataclass(frozen=True)
class SshdOwner:
    """Кто владеет sshd_config: `kind` пуст — никто, порт правит бот. `where` —
    где менять порт человеку; `port` — порт по мнению владельца (OMV: из его
    базы), `None` — не узнать; `detail` — найденная строка шапки; `files` —
    файлы, по которым владелец узнан."""
    kind: SshdKind
    where: Annotated[str, Max(WHERE)]
    port: Port | None
    detail: Annotated[str, Max(DETAIL)]
    files: Annotated[tuple[Annotated[str, Max(PATH)], ...], Max(FILES)]


@dataclass(frozen=True)
class AwgModule:
    """Модуль ядра amneziawg, каким его видит запущенное ядро на диске. Обе
    строки пусты — модуля нет. `version` у сборок апстрима меняется не с
    каждым тегом — сборки различает только `srcversion` (хеш исходников)."""
    version: Annotated[str, Max(MODVER)]
    srcversion: Annotated[str, Max(MODVER)]


__all__ = ["PROC", "WHERE", "DETAIL", "PATH", "FILES", "DEV", "MODVER", "PORT_PUT_S", "PORT_PUT_HOWS", "OUR_HEAD", "SshdKind",
           "SshdOwner", "Smart", "AwgModule", "Script", "Started"]
