"""opentext.py — открытое конфига интерфейса AWG: текст без ключей и факты заголовка.

Закрытый ключ интерфейса и общие ключи пиров за пределы core не выходят, а всё
остальное в конфиге — открытое: порт, адреса, `Table`, ключи пиров, параметры
протокола (они и так едут в конфиги устройств). Соседу, которому нужны только
они, core отдаёт конфиг без значений ключей: строка остаётся на месте (имя и
`=`), так что номера строк и их порядок — как в файле, и разбор, написанный под
файл, читает этот текст так же.

Факты заголовка разбираются теми же выражениями, какими их прежде читал сборщик
таблицы файервола хоста прямо из файла, — у соседа и у core одно правило.
"""
from __future__ import annotations

import re
from typing import Final

from awgbot.core.iface import conf
from awgbot.core.iface.model import JOIN_STAMP, JOIN_STAMP_LINES, ConfHead
from awgbot.proto.types import IfName

# Имя ключа — как его читает awg-quick и как его пишут руками: с отступом, закомментированное
# (`#PrivateKey = …` — прежний ключ, оставленный при смене), в любом регистре
_SECRET_LINE: Final = re.compile(r"^([ \t]*#?[ \t]*(?:PrivateKey|PresharedKey)[ \t]*=)[^\r\n]*", re.I | re.M)
_LISTEN: Final = re.compile(r"(?m)^\s*ListenPort\s*=\s*(\d+)")
_DIGITS: Final = 18                      # знаков числа порта: длиннее — не порт и не целое провода
_TABLE_OFF: Final = re.compile(r"(?m)^\s*Table\s*=\s*off\b")


def blank(text: str) -> str:
    """Конфиг без значений закрытого и общих ключей: от строки ключа остаются её
    отступ, имя и `=`. Прочее — байт в байт, концы строк тоже."""
    return _SECRET_LINE.sub(r"\1", text)


def head_of(name: IfName, text: str) -> ConfHead:
    """Факты конфига без ключей: порт приёма (первая строка `ListenPort`, число как
    записано — диапазон проверяет тот, кто его ставит), `Table = off`, штамп
    сопряжения в первых строках, значения строк `Address`."""
    listen = _LISTEN.search(text)
    digits = listen.group(1) if listen else ""
    head = text.splitlines()[:JOIN_STAMP_LINES]
    return ConfHead(name=name, port=int(digits) if 0 < len(digits) <= _DIGITS else None,
                    table_off=_TABLE_OFF.search(text) is not None,
                    joining=any(line.startswith(JOIN_STAMP) for line in head),
                    addrs=conf.addr_lines(text))
