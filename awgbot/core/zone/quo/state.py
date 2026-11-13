"""state.py — состояние зондов строками «ключ=значение».

`ns=present|absent`, `ifaces=<через пробел>`, на каждый интерфейс зонда в
пространстве — `hs_<имя>=<секунд с рукопожатия|never>` и
`conf_<имя>=present|absent`. Без пространства — только `ns=absent` и пустой
`ifaces=`. Строки те же, что печатал прежний скрипт зондов, — их разбирает агент.
"""
from __future__ import annotations

import re
from typing import Callable, Final

from awgbot.core.os.host import Host
from awgbot.core.zone.quo.conf import PREFIX
from awgbot.core.zone.quo.steps import Steps

NETNS_DIR: Final = "/run/netns"
_NUMBER: Final = re.compile(r"-?[0-9]+")


def ns_path(ns: str) -> str:
    return f"{NETNS_DIR}/{ns}"


def probe_ifaces(steps: Steps) -> list[str]:
    """Интерфейсы зондов в пространстве — по выводу `ip -o link show` (второе поле
    строки `N: имя: …`), ошибки программы не в счёт."""
    done = steps.nsx("ip", "-o", "link", "show", out=False, err=False)
    names: list[str] = []
    for line in done.out.split("\n"):
        fields = line.split(": ")
        if len(fields) > 1 and fields[1].startswith(PREFIX):
            names.append(fields[1])
    return names


def report(steps: Steps, host: Host, folder: str, wall: Callable[[], float]) -> None:
    if not host.exists(ns_path(steps.ns)):
        steps.say("ns=absent")
        steps.say("ifaces=")
        return
    steps.say("ns=present")
    joined = "".join(f"{n} " for n in probe_ifaces(steps))
    steps.say("ifaces=" + joined.removesuffix(" "))
    for name in joined.split():
        shown = steps.nsx("awg", "show", name, "latest-handshakes", out=False, err=False).out
        fields = shown.split("\n", 1)[0].split()
        seen = fields[1] if len(fields) > 1 else ""
        if seen and seen != "0" and _NUMBER.fullmatch(seen):
            steps.say(f"hs_{name}={int(wall()) - int(seen)}")
        else:
            steps.say(f"hs_{name}=never")
        steps.say(f"conf_{name}=" + ("present" if host.regular(f"{folder}/{name}.conf") else "absent"))
