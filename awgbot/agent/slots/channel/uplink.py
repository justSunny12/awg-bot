"""uplink.py — аплинк шлюза молчит, а линк жив: сервер заводит его пир в ядре заново (ход такта `slots.terms`).

Рукопожатие несёт метку времени, и ядро сервера отвергает метку старее виденной. Часы шлюза ушли назад — или спешили,
и их поправили, — и начало рукопожатия отвергается, пока часы не догонят прежнюю метку: столько, на сколько их
перевели. Линк это переживает (рукопожатие на нём начинает и сервер), а на аплинке начинает только шлюз, и с ним стоит
VPN за шлюзом. У пира, заведённого заново, памяти о метке нет, и ближайшая попытка шлюза проходит.

Раз на молчание: у нового пира рукопожатия нет, а без него судить не о чем — пока шлюз не поднимет туннель, пир больше
не трогается. Терять нечего: сессия молчащего дольше `SILENT_S` давно истекла. Причина молчания может быть и другой
(аплинк на шлюзе погашен) — тогда шаг ничего не меняет. Судятся только слоты с живой сессией и свежим линком: шлюз на
месте и до сервера достаёт. Рукопожатие не узнать — слот ждёт следующего взгляда.
"""
from __future__ import annotations

import logging
from typing import Final, Mapping

from awgbot.agent.peers.model import Live
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.channel import facts
from awgbot.agent.slots.channel.session import Sess
from awgbot.proto.types import IfName

log = logging.getLogger("awgbot.agent.slots")

# с — сессия живёт 180 с; начинал её сервер — шлюз начнёт новую лишь со следующим поддержанием связи (до 35 с). Столько
# может молчать и живой аплинк без трафика, дольше — не может
SILENT_S: Final = 240.0
EVERY: Final = 2                        # взгляд — каждый второй такт (около минуты), начиная с первого


class Watch:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx
        self._ticks = 0

    def tick(self, live: Mapping[int, Sess]) -> None:
        self._ticks += 1
        if (self._ticks - 1) % EVERY:
            return
        c = self._ctx
        rows = [r for r in c.store.rows.all() if r.id in live]
        if not rows:
            return
        wires = c.devices.wire()
        shown: dict[IfName, list[Live]] = {}
        for row in rows:
            for w in wires:
                if row.device not in (w.device, w.twin_of):          # в окне переезда у аплинка две записи
                    continue
                if w.iface not in shown:
                    shown[w.iface] = self._show(w.iface)
                at = next((p.handshake for p in shown[w.iface] if p.pub == w.public_key), None)
                age = facts.age(c, c.clock.parse(at)) if at else None
                if age is not None and age > SILENT_S and self._link_fresh(row.link_if) \
                        and c.peers.renew(w.iface, w.public_key):
                    log.warning("slots: аплинк шлюза слота %s молчит %d с при живом линке — его пир в ядре заведён "
                                "заново", row.id, int(age))

    def _show(self, iface: IfName) -> list[Live]:
        try:
            return self._ctx.peers.show(iface)
        except Exception as e:                            # noqa: BLE001 — не узнать: до следующего взгляда
            log.info("slots: рукопожатия %s не прочитаны, аплинки шлюзов не судятся: %s", iface, e)
            return []

    def _link_fresh(self, link_if: str) -> bool:
        at = facts.Shakes(self._ctx).of(link_if)[1]
        age = facts.age(self._ctx, at)
        return age is not None and age <= facts.FRESH_S


__all__ = ["EVERY", "SILENT_S", "Watch"]
