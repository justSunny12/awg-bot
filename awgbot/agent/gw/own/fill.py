"""fill.py — долгая задача `gw.own.fill`: адреса новых доменов «в туннель» — в набор после подтверждения канона
(`lan.domain_fill`: вопрос резолверу по каждому домену, до `FILL_S`). По одному заданию за раз: следующее ждёт
предыдущее (у помощника один входной файл). Итог — строкой журнала: события нет, набор дополнит и резолвер, когда
к домену придут.
"""
from __future__ import annotations

import logging
import threading
from typing import Final

from awgbot.agent.gw.own.ctx import Ctx
from awgbot.agent.kernel.host import HostRefused

log = logging.getLogger("awgbot.agent.gw.own")

LOOK_S: Final = 1.0                              # как часто задача замечает остановку процесса, пока ждёт работы


def run(ctx: Ctx, stop: threading.Event) -> None:
    while not stop.is_set():
        with ctx.wake:
            ctx.wake.wait_for(lambda: bool(ctx.fills) or stop.is_set(), timeout=LOOK_S)
            if stop.is_set() or not ctx.fills:
                continue
            domains = ctx.fills.popleft()
        try:
            ran = ctx.host.fill(domains)
        except HostRefused as e:
            log.warning("свои списки: набор не пополнен: %s", e)
            continue
        if ran.end == "ok":
            log.info("свои списки: набор пополнен (%s доменов)", len(domains))
        else:
            log.warning("свои списки: набор не пополнен: %s %s", ran.why or ran.end, ran.text)


__all__ = ["LOOK_S", "run"]
