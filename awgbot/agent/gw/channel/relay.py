"""relay.py — резервная копия сервера AWG из чата бота шлюза: приём действием, доведение тактом `gw.channel.relay`.

На шлюзе ничего не хранится: файл читается из дескриптора в память на время передачи; в базе — только запись
намерения (номер передачи и момент приёма). Порядок проверок приёма: вид файла (чужой, крупнее предела, пустой) —
раньше занятости; занятость — раньше «нет связи». Принятая передача: запись намерения → части в очередь отправки
сессии → побудка такта → ответ состоянием «части уходят», не дожидаясь сервера: копия по медленному линку идёт
дольше любого срока вызова.

Исход говорит один владелец — такт: ждёт «все части ушли» либо «сервер ответил / сессия кончилась»; ушли все — ждёт
ответ `RELAY_WAIT_S` от этого момента, а не от приёма (срок не съедается медленной отправкой). Ответ без отказа —
`done`; с отказом — `refused` с кодом сервера; ответа нет: ушло всё — `no_answer` (сервер мог успеть принять копию и
задать вопрос в чате своего бота — человеку сначала смотреть туда), не всё — `cut` (человек присылает файл снова).
Итог ставит «ответил раньше»: оставшиеся части дальше не идут. Запись снимается одной транзакцией с событием, и лишь
затем снимается занятость: вторая передача не начнётся, пока первая не сказана. Запись без передачи в памяти
(агент перезапущен) — `cut`: части прежнего процесса не дошли или ответ ему уже не придёт.
"""
from __future__ import annotations

import logging
import os
from typing import Final, Mapping

from awgbot.agent.gw.channel import filekind
from awgbot.agent.gw.channel._ctx import Ctx, Relayed
from awgbot.agent.gw.channel.model import OFFLINE, RELAY, RELAY_WAIT_S, RelayEnd, RelayWhy
from awgbot.agent.gw.channel.model import Relay as RelayState
from awgbot.agent.wire.gwchan import reasons
from awgbot.agent.wire.gwchan import relay as wire_relay
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Fd, Moment

log = logging.getLogger("awgbot.agent.gw.channel")

JOB: Final = "gw.channel.relay"
# ожидание отправки своего срока не имеет (его держат срок записи строки сессии и жизнь сессии); взгляд раз в столько
# — только на случай, если сессия кончилась, не сказав об этом передаче
LOOK_S: Final = 60

Verdict = tuple[str, str, str]                     # вариант, причина, код сервера (пусто — нет)


def _failed(why: RelayWhy) -> ApiError:
    return ApiError("failed", {"why": why})


def _busy() -> ApiError:
    return ApiError("busy", {"why": RELAY})


def _offline() -> ApiError:
    return ApiError("unavailable", {"why": OFFLINE})


def state_of(w: Relayed | None) -> RelayState | None:
    if w is None:
        return None
    return RelayState(phase="answer" if w.all_went() else "sending", since=w.since)


class Relay:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx

    # ── приём ────────────────────────────────────────────────────────────────
    def send(self, file: Fd, name: str) -> RelayState:
        bodies = self._bodies(file, name)
        ctx, live = self._ctx, self._ctx.live
        at = ctx.clock.moment()
        with live.lock:
            if live.relay is not None:
                raise _busy()
            sess = live.sess
            if sess is None or sess.joining:
                # сессия сопряжения сервер на связь ещё не пустил: для передачи копии это то же, что связи нет
                raise _offline()
            w = Relayed(tid=str(bodies[0]["id"]), since=Moment(at), sess=sess)
            live.relay = w
        try:
            with ctx.store.tx():
                stale, _ = ctx.store.relay()
                if stale:
                    # запись прежней передачи без её памяти: исход ей ещё не сказан — его скажет такт, а до тех
                    # пор передача «есть»
                    raise _busy()
                written = ctx.store.relay_put(w.tid, at)
            if not sess.put_parts("rst_part", bodies, w.done, w.wake):
                with ctx.store.tx():
                    ctx.store.relay_drop(written)
                raise _offline()
        except BaseException:
            with live.lock:
                if live.relay is w:
                    live.relay = None
            raise
        finally:
            # будит в любом исходе: своего расписания у такта нет, а запись без хода стояла бы до перезапуска
            ctx.timer.wake(JOB)
        return RelayState(phase="sending", since=Moment(at))

    def _bodies(self, file: Fd, name: str) -> list[dict[str, Json]]:
        """Файл из дескриптора (он закрывается здесь) — тела частей; не резервная копия сервера — отказ с видом."""
        named = filekind.by_name(name)
        with os.fdopen(file, "rb") as f:
            data = f.read(wire_relay.MAX_BYTES + 1)
        if len(data) > wire_relay.MAX_BYTES:
            raise _failed("big" if named else "foreign")
        if not filekind.by_content(named, data):
            raise _failed("foreign")
        try:
            return wire_relay.split(data, name)
        except wire_relay.RelayError as e:
            raise _failed("empty" if e.why == "empty" else "big") from None

    # ── слова сессии ─────────────────────────────────────────────────────────
    def answered(self, body: Mapping[str, Json]) -> None:
        """Слово сервера `rst_done`: ответ передаче с этим `id` (чужой `id` — мимо)."""
        live = self._ctx.live
        with live.lock:
            w = live.relay
            if w is not None and w.tid == str(body.get("id") or "") and not w.done.is_set():
                w.end(dict(body))

    def cut(self) -> None:
        """Сессия кончилась — ждать ответа не от кого."""
        live = self._ctx.live
        with live.lock:
            if live.relay is not None:
                live.relay.end()

    # ── такт ─────────────────────────────────────────────────────────────────
    def tick(self) -> None:
        """Такт `gw.channel.relay`: довести принятую передачу до одного исхода."""
        ctx, live = self._ctx, self._ctx.live
        raw, rec = ctx.store.relay()
        if not raw:
            return
        with live.lock:
            w = live.relay
        if w is None or w.tid != str(rec.get("id") or ""):
            log.info("канал линка: передача резервной копии прервана перезапуском агента")
            self._settle(raw, ("failed", "cut", ""))
            return
        verdict = self._follow(w)
        if verdict is None:
            return                                        # агент останавливается: запись доведёт следующий старт
        with live.lock:
            w.end()                                       # «ответил раньше»: оставшиеся части дальше не идут
        try:
            self._settle(raw, verdict)
        finally:
            with live.lock:
                if live.relay is w:
                    live.relay = None

    def _follow(self, w: Relayed) -> Verdict | None:
        ctx, live = self._ctx, self._ctx.live
        while not w.wake.is_set():
            if live.stopping:
                return None
            if not w.sess.alive:
                break
            ctx.wait(w.wake, LOOK_S)
        if not w.done.is_set():                           # побудку поставила сессия: все части ушли
            ctx.wait(w.done, RELAY_WAIT_S)
        if live.stopping:
            return None
        with live.lock:
            res, went = w.result, w.all_went()
        if res is not None:
            if res.get("ok") is True:
                log.info("канал линка: сервер принял резервную копию")
                return "done", "", ""
            # причина сервера кодом семейства `rst`; не названа или вне перечня — `unknown`
            code = reasons.parse_reason("rst", res.get("why")).c
            log.info("канал линка: сервер отказал в резервной копии: %s", code)
            return "failed", "refused", code
        end: RelayEnd = "no_answer" if went else "cut"
        log.info("канал линка: передача резервной копии серверу — %s", end)
        return "failed", end, ""

    def _settle(self, raw: str, verdict: Verdict) -> None:
        """Запись снять и событие исхода — одной транзакцией; запись уже не та — ни того, ни другого."""
        variant, reason, code = verdict
        fields: dict[str, object] = {}
        if reason:
            fields["reason"] = reason
        if code:
            fields["code"] = code
        store = self._ctx.store
        with store.tx():
            if store.relay_drop(raw):
                self._ctx.events.emit(ev.evt_gateway_copy_relay, variant, fields)


__all__ = ["JOB", "LOOK_S", "Relay", "state_of"]
