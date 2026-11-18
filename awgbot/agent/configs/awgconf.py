"""awgconf.py — форма конфига устройства для аплинка шлюза.

Без DNS (иначе resolvconf уведёт DNS всей машины в туннель) и с `Table = off`: маршрутами на шлюзе
управляет политика по метке, а не awg-quick. Правило и маршрут дописывает обвязка шлюза: метка и
таблица известны ей.
"""
from __future__ import annotations

import re
from typing import Final

_DNS: Final = re.compile(r"^\s*DNS\s*=")


def gateway_uplink(conf: str) -> str:
    out = []
    for line in conf.splitlines():
        if _DNS.match(line):
            continue
        out.append(line)
        if line.strip() == "[Interface]":
            out.append("Table = off")
    return "\n".join(out) + ("\n" if conf.endswith("\n") else "")


__all__ = ["gateway_uplink"]
