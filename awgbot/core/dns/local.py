"""local.py — вопросы своему резолверу и обзор mDNS в локальной сети.

Оба — чтения без привилегий, но процесс на хосте запускает только core:
агент не исполняет программ. Запрос к резолверу — одной попыткой с коротким
сроком к 127.0.0.1; обзор — `avahi-browse -t`, который сам завершается, когда
сеть отвечает «пока всё».
"""
from __future__ import annotations

import re
from typing import Final

from awgbot.common import timeouts
from awgbot.core.dns.model import ANSWER, ANSWERS, MDNS_OUT
from awgbot.core.os.host import Host, tail
from awgbot.proto.errors import ApiError, invalid

READ_S: Final = timeouts.LOCAL_READ - 1.0
DIG_TIME_S: Final = 3                                 # срок одной попытки у самой программы — меньше READ_S
BROWSE_S: Final = 15.0                                # обзор mDNS: класс операции «применение»
_NAME: Final = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,252}")


class Local:
    def __init__(self, host: Host) -> None:
        self._host: Final = host

    def query(self, name: str, qtype: str, qclass: str) -> tuple[str, ...]:
        if _NAME.fullmatch(name) is None:
            raise invalid("name", "shape")
        done = self._host.run(["dig", "+short", f"+time={DIG_TIME_S}", "+tries=1", "@127.0.0.1", name, qclass, qtype],
                              timeout=READ_S, ok=range(256))
        if done.code != 0:
            raise ApiError("failed", {"cmd": "dig", "code": done.code, "tail": tail(done.err or done.out)})
        lines = [ln.strip()[:ANSWER] for ln in done.out.splitlines() if ln.strip()]
        return tuple(lines[:ANSWERS])

    def ready(self) -> bool:
        try:
            return self._host.run(["avahi-browse", "--version"], timeout=READ_S, ok=range(256)).code == 0
        except ApiError:
            return False

    def browse(self, service: str) -> str:
        done = self._host.run(["avahi-browse", "-rtpk", service], timeout=BROWSE_S)
        out = done.out
        if len(out) > MDNS_OUT:
            out = out[:MDNS_OUT].rsplit("\n", 1)[0]
        return out
