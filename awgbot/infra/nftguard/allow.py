"""allow.py — часть пакета nftguard (см. __init__): вайтлист SSH для таблицы —
адреса имён с удержанием прежних, наборы без пересечений."""
from __future__ import annotations

import ipaddress
import re

from awgbot.agent.firewall.spec import allow as _spec_allow
from awgbot.infra import nftguard as pkg       # имена пакета — через него: их подменяют тесты

# Адреса имён вайтлиста — строками-комментариями в файле таблицы: файл и есть
# последний применённый набор, он переживает рестарт бота и ребут хоста.
HOST_MARK = "# ssh_allow: "
_HOST_LINE = re.compile(r"^# ssh_allow: ([A-Za-z0-9.-]{1,253}) = (.+)$")


def file_hosts() -> dict[str, list[str]]:
    """Имя → адреса из прежнего файла таблицы (строки HOST_MARK); нет — пусто."""
    out: dict[str, list[str]] = {}
    for line in pkg.read_file().splitlines():
        m = _HOST_LINE.match(line.strip())
        if not m:
            continue
        nets = []
        for tok in m.group(2).split(","):
            try:
                nets.append(str(ipaddress.ip_network(tok.strip(), strict=False)))
            except ValueError:
                continue
        if nets:
            out[m.group(1).lower()] = nets
    return out


def resolve_entries(entries) -> tuple[list[str], list[str], list[str], dict[str, list[str]]]:
    """Вайтлист из conf → (v4, v6, нерезолвящиеся имена, имя → его адреса)."""
    s = _spec_allow.split(entries or [], pkg._resolve)
    return s.v4, s.v6, s.bad, s.hosts


def ssh_allow(entries) -> dict:
    """Наборы вайтлиста для таблицы: {'v4', 'v6', 'bad', 'hosts', 'held'} —
    разбор модуля агента (`agent/firewall/spec/allow`): имя, что не резолвится,
    держит адреса из прежнего файла таблицы, наборы — без пересечений."""
    a = _spec_allow.allowed(entries or [], pkg._resolve, pkg.file_hosts)
    return {"v4": a.v4, "v6": a.v6, "bad": a.bad, "hosts": a.hosts, "held": a.held}
