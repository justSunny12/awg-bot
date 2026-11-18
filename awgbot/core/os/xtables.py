"""xtables.py — запуск `iptables` с замком xtables: ждать недолго, «занято» — отказом `busy`.

Замок xtables один на хост: его берёт любой запуск `iptables` (свой, чужого
файервола, docker). `-w` — сколько программа ждёт замка сама; срок обязан быть
меньше срока программы у службы хоста, иначе занятый замок приходил бы снятием по сроку
(`failed{why: timeout}` с пустым хвостом) вместо слов программы. Занятый замок
программа называет своим кодом и строкой про «xtables lock» — здесь это отказ
`busy{why: xtables}`, какие бы коды вызывающий ни принимал: «не исполнено, замок
занят» нельзя принять ни за «правила нет» (код 1 у `-D`), ни за отказ по
существу. Узнаётся только по слову о замке: тот же код 4 бывает и у таблицы не
того вида.
"""
from __future__ import annotations

from typing import Collection, Final, Sequence

from awgbot.core.os.host import Done, Host
from awgbot.proto.errors import ApiError

WAIT: Final = ("-w", "2")                  # с — меньше срока любой программы чтения (класс «чтение» без секунды)
_LOCKED: Final = "xtables lock"


def run(host: Host, args: Sequence[str], *, timeout: float, ok: Collection[int] = (0,)) -> Done:
    """`iptables -w 2 <args>`; замок xtables занят — `busy{why: xtables}`."""
    try:
        done = host.run(["iptables", *WAIT, *args], timeout=timeout, ok=ok)
    except ApiError as e:
        if e.name == "failed" and _LOCKED in str(e.data.get("detail") or ""):
            raise ApiError("busy", {"why": "xtables"}) from None
        raise
    if done.code != 0 and _LOCKED in done.err:        # код принят вызывающим (`ok`), а замок был занят
        raise ApiError("busy", {"why": "xtables"})
    return done
