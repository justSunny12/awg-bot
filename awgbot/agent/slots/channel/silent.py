"""silent.py — сервер сам о шлюзе, который молчит: шаг такта живости `slots.liveness` (каждый четвёртый такт, около
двух минут; рукопожатия читаются одним чтением на такт вместе с прочими шагами).

Сказать о молчащем шлюзе может только сервер: пока линка нет, шлюзу говорить некому. Два вида молчания по фактам,
которые уже лежат у сервера (без запросов к шлюзу):
- `link` — рукопожатия линка слота нет дольше `LINK_S`;
- `agent` — линк жив, а живой сессии канала нет дольше `AGENT_S` (агент шлюза стоит или не может войти).

Раз на эпизод: отметка «сказано» (`gwlink_silent_N`, вариант и момент) пишется той же транзакцией, что событие, и
переживает перезапуск — второй раз о том же эпизоде сервер не говорит. Отбой (`evt_gateway_heard`) — только после
сказанной тревоги: живая сессия и рукопожатие не старше `LINK_S`. Вид молчания внутри эпизода не меняется.

Не судится: слот в сопряжении (новое устройство или замена — заявка в стадиях до фиксации ключей) и слот чужой
линии (сессии у него нет намеренно); отметка такого слота снимается без слов вместе с ждущей тревогой; смена
устройства слота кодом снимает отметку и нить там же (`_slot.device_gone`). Рукопожатие не узнать (`peers.show` отказал не
словом «интерфейса нет») — такт слот пропускает; интерфейса линка в ядре нет — то же, что «рукопожатия нет».
РФ-доступ на суждение не влияет.

Рукопожатие, которое ядро помнит, судится по его возрасту. «Рукопожатия нет» (ядро его не знает: интерфейс только
поднят — после старта, смены ключей линка, переподнятия — или его нет) — от первого такта суждения, на котором
его не было у этого линка (память процесса; рукопожатие появилось — отсчёт снят): только что поднятый линк
не молчит, пока шлюз не успел постучаться. «Сессии нет» — не раньше первого такта процесса: живых сессий нет,
пока шлюзы не войдут заново.

Звук — настройка сервера «простой со звуком» (`app.monitoring.service_failure_alert_loud`, владелец `peers`):
выключена — варианты `_calm` (та же тревога по тихим часам); не прочиталась — со звуком.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Final, Mapping

from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.channel import facts, record
from awgbot.agent.slots.channel.session import Sess
from awgbot.agent.slots.store import SlotRow
from awgbot.proto import events as ev

log = logging.getLogger("awgbot.agent.slots")

LINK_S: Final = 300                     # с — рукопожатия нет дольше: шлюз молчит (`link`)
AGENT_S: Final = 600                    # с — линк жив, сессии нет дольше: агент шлюза молчит (`agent`)
LOUD_KEY: Final = "app.monitoring.service_failure_alert_loud"
KEY: Final = "gwlink_silent"


def _loud(ctx: Ctx) -> bool:
    try:
        held = ctx.settings.values([LOUD_KEY])
        got = next((json.loads(h.value) for h in held if h.key == LOUD_KEY), True)
    except Exception as e:                                # noqa: BLE001 — звук не узнать: со звуком
        if ctx.live.tell_once(f"silent_loud:{e}"):
            log.warning("slots: настройка «простой со звуком» не прочитана — тревога со звуком: %s", e)
        return True
    return got is not False


def _judged(ctx: Ctx, slot: int) -> bool:
    return not _slot.pairing(ctx, slot) and _slot.usable(ctx, slot)


class Watch:
    """Суждение о молчании слотов; память процесса — момент первого такта."""

    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx
        self._from: datetime | None = None
        self._bare: dict[str, datetime] = {}           # линк → с какого такта суждения у него нет рукопожатия

    def tick(self, live: Mapping[int, Sess], shakes: facts.Shakes) -> None:
        c = self._ctx
        now = c.clock.now()
        if self._from is None:
            self._from = now
        loud: bool | None = None
        for row in c.store.rows.all():
            slot = row.id
            told = bool(c.store.state.text(KEY, slot))
            if not _judged(c, slot):
                if told:
                    self._forget(row)
                continue
            known, hs = shakes.of(row.link_if)
            if not known and not shakes.absent(row.link_if):
                continue
            hs_age = facts.age(c, hs)
            if hs_age is None:
                bare_s = (now - self._bare.setdefault(row.link_if, now)).total_seconds()
            else:
                self._bare.pop(row.link_if, None)
                bare_s = 0.0
            link_ok = hs_age is not None and hs_age <= LINK_S
            if told:
                if link_ok and live.get(slot) is not None:
                    self._heard(row)
                continue
            why = self._why(row, now, hs_age, bare_s, link_ok, live.get(slot) is not None)
            if why is not None:
                if loud is None:
                    loud = _loud(c)
                self._say(row, why if loud else f"{why}_calm")

    def _why(self, row: SlotRow, now: datetime, hs_age: float | None, bare_s: float, link_ok: bool,
             alive: bool) -> str | None:
        """`bare_s` — сколько у линка нет рукопожатия по памяти процесса (при `hs_age is None`)."""
        assert self._from is not None
        if not link_ok:
            return "link" if (hs_age is not None or bare_s > LINK_S) else None
        if alive:
            return None
        quiet_from = self._from
        seen = record.seen_at(self._ctx, row.id)
        if seen is not None:
            try:
                quiet_from = max(quiet_from, self._ctx.clock.parse(seen))
            except ValueError:
                pass
        return "agent" if (now - quiet_from).total_seconds() > AGENT_S else None

    def _say(self, row: SlotRow, variant: str) -> None:
        c = self._ctx
        ref = _slot.ref(row.id, _slot.device_name(c, row.device))
        with c.store.tx(immediate=True):
            if c.store.rows.get(row.id) is None or c.store.state.text(KEY, row.id):
                return
            c.store.state.put_json(KEY, {"why": variant, "at": c.clock.moment()}, row.id)
            c.events.emit(ev.evt_gateway_silent, variant, {"slot": ref})
        log.info("slots: шлюз слота %s молчит (%s) — сказано", row.id, variant)

    def _heard(self, row: SlotRow) -> None:
        c = self._ctx
        ref = _slot.ref(row.id, _slot.device_name(c, row.device))
        with c.store.tx(immediate=True):
            if not c.store.state.text(KEY, row.id):
                return
            c.store.state.drop(KEY, row.id)
            c.events.emit(ev.evt_gateway_heard, "", {"slot": ref})
        log.info("slots: шлюз слота %s снова на связи", row.id)

    def _forget(self, row: SlotRow) -> None:
        c = self._ctx
        with c.store.tx(immediate=True):
            c.store.state.drop(KEY, row.id)
            _slot.silent_withdraw(c, row.id)



__all__ = ["AGENT_S", "KEY", "LINK_S", "LOUD_KEY", "Watch"]
