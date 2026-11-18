"""table.py — таблица `inet awg_quo` пространства зондов.

Вход — только ответы (`established,related`), выход — только udp на ответчиков
стоящих зондов и только на порты их линий, пересылки нет. Набор ответчиков и порты
берутся из каталога конфигов роли, а не из памяти: таблицу переписывает каждый
подъём и каждое снятие, и она обязана пускать ровно то, что стоит. Порт ответчика у
линий серверов пары может различаться — у каждого зонда свой файл `<имя>.port`, и
выход пускает все.

Текст таблицы — тот же, что писал прежний скрипт зондов, строка в строку: её же
пишет прежняя версия после возврата на неё.
"""
from __future__ import annotations

import re
from typing import Final

from awgbot.core.os.host import Host
from awgbot.core.zone._res import QUO_TABLE
from awgbot.core.zone.quo import conf
from awgbot.core.zone.quo.steps import Steps

NAME: Final = QUO_TABLE
# в текст таблицы — только адрес/длина: конфиги лежат в каталоге данных
_ADDR: Final = re.compile(r"[0-9]+(\.[0-9]+)+(/[0-9]+)?")
_PORT: Final = re.compile(r"[0-9]+")


def listed(host: Host, folder: str, suffix: str) -> list[str]:
    """Обычные файлы каталога с этим окончанием (без скрытых), по имени."""
    return [f"{folder}/{n}" for n in host.names(folder)
            if n.endswith(suffix) and not n.startswith(".") and host.regular(f"{folder}/{n}")]


def _text(host: Host, path: str) -> str:
    try:
        return host.read(path).decode("utf-8", "replace")
    except OSError:
        return ""


def responders(host: Host, folder: str) -> list[str]:
    """/32 ответчиков всех стоящих конфигов — без повторов, по порядку байт (как `sort -u` локали C)."""
    got = (conf.value(_text(host, p), "AllowedIPs") for p in listed(host, folder, ".conf"))
    return sorted({a for a in got if _ADDR.fullmatch(a)})


def ports(host: Host, folder: str, port: int) -> list[str]:
    """Порты ответчиков: свой (порт этого вызова) и из `<имя>.port` стоящих зондов —
    числами, без повторов, по возрастанию."""
    stream = f"{port}\n" + "".join(_text(host, p) for p in listed(host, folder, ".port"))
    first: dict[int, str] = {}
    for line in conf.lines(stream):
        if _PORT.fullmatch(line):
            first.setdefault(int(line), line)
    return [first[n] for n in sorted(first)]


def render(resp: list[str], port_list: list[str]) -> str:
    elements = f"elements = {{ {', '.join(resp)} }}" if resp else ""
    return (f"table inet {NAME}\n"
            f"delete table inet {NAME}\n"
            f"table inet {NAME} {{\n"
            f"    set resp4 {{ type ipv4_addr; flags interval; {elements} }}\n"
            "    chain input {\n"
            "        type filter hook input priority filter; policy drop;\n"
            '        iifname "lo" accept\n'
            "        ct state established,related accept\n"
            "        ct state invalid drop\n"
            "    }\n"
            "    chain output {\n"
            "        type filter hook output priority filter; policy drop;\n"
            '        oifname "lo" accept\n'
            "        ct state established,related accept\n"
            f"        ip daddr @resp4 udp dport {{ {', '.join(port_list)} }} accept\n"
            "    }\n"
            "    chain forward {\n"
            "        type filter hook forward priority filter; policy drop;\n"
            "    }\n"
            "}\n")


def write(steps: Steps, host: Host, folder: str, port: int) -> None:
    """Таблица в пространство зондов; nft отверг — отказ операции."""
    text = render(responders(host, folder), ports(host, folder, port))
    if steps.nsx("nft", "-f", "-", stdin=text.encode("utf-8")).code != 0:
        steps.die("nft_rejected", f"nft отверг таблицу {steps.ns}")
