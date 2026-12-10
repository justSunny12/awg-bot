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
import re
from typing import TYPE_CHECKING, Final, Mapping

from awgbot.agent.gw.channel import filekind
from awgbot.agent.gw.channel._ctx import WATCH_JOB, Ctx, Relayed
from awgbot.agent.gw.channel.model import OFFLINE, RELAY, RELAY_WAIT_S, RelayEnd, RelayWhy
from awgbot.agent.gw.channel.model import Relay as RelayState
from awgbot.agent.wire.gwchan import reasons
from awgbot.agent.wire.gwchan import relay as wire_relay
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Fd, Moment

if TYPE_CHECKING:
    from awgbot.agent.gw.channel.session import Sess

log = logging.getLogger("awgbot.agent.gw.channel")

JOB: Final = "gw.channel.relay"
# ожидание отправки своего срока не имеет (его держат срок записи строки сессии и жизнь сессии); взгляд раз в столько
# — только на случай, если сессия кончилась, не сказав об этом передаче
LOOK_S: Final = 60
# «о чём» отказа сервера идёт в событие кодом: не по форме кода событие не выпустилось бы вовсе, и исход не прозвучал бы
_CODE: Final = re.compile(r"[a-z][a-z0-9_]{0,63}")

# вариант, причина, код сервера, о чём код и число при коде (пусто и ноль — нет)
Verdict = tuple[str, str, str, str, int]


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
        data = self._read(file, name)
        ctx, live = self._ctx, self._ctx.live
        with live.lock:
            self._free()
        # нарезка (base64 до 20 МБ) — только после занятости и связи: второй файл во время передачи не строит
        # частей ради отказа; вне замка, поэтому занятость и связь сверяются снова при захвате
        try:
            bodies = wire_relay.split(data, name)
        except wire_relay.RelayError as e:
            raise _failed("empty" if e.why == "empty" else "big") from None
        at = ctx.clock.moment()
        with live.lock:
            sess = self._free()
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

    def _free(self) -> Sess:
        """Под замком `Live`: передачи нет и сессия открыта (не сопряжения) — она; иначе отказ."""
        live = self._ctx.live
        if live.relay is not None:
            raise _busy()
        sess = live.sess
        if sess is None or sess.joining:
            # сессия сопряжения сервер на связь ещё не пустил: для передачи копии это то же, что связи нет
            raise _offline()
        return sess

    def _read(self, file: Fd, name: str) -> bytes:
        """Файл из дескриптора (он закрывается здесь); не резервная копия сервера — отказ с видом."""
        named = filekind.by_name(name)
        with os.fdopen(file, "rb") as f:
            data = f.read(wire_relay.MAX_BYTES + 1)
        if len(data) > wire_relay.MAX_BYTES:
            raise _failed("big" if named else "foreign")
        if not filekind.by_content(named, data):
            raise _failed("foreign")
        if not data:
            raise _failed("empty")
        return data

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
            self._settle(raw, ("failed", "cut", "", "", 0))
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
                ended = live.relay is w
                if ended:
                    live.relay = None
            if ended:
                self._ctx.timer.wake(WATCH_JOB)           # проба, снятая на передачу, — снова в счёт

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
                return "done", "", "", "", 0
            # причина сервера кодом семейства `rst` (не названа или вне перечня — `unknown`) с её данными: о чём
            # (`k` — причина осмотра у `unreadable`) и число (`n` — секунды до повтора у `rate`)
            why = reasons.parse_reason("rst", res.get("why"))
            log.info("канал линка: сервер отказал в резервной копии: %s %s", why.c, why.k or why.n or "")
            return "failed", "refused", why.c, why.k, why.n
        end: RelayEnd = "no_answer" if went else "cut"
        log.info("канал линка: передача резервной копии серверу — %s", end)
        return "failed", end, "", "", 0

    def _settle(self, raw: str, verdict: Verdict) -> None:
        """Запись снять и событие исхода — одной транзакцией; запись уже не та — ни того, ни другого."""
        variant, reason, code, about, n = verdict
        fields: dict[str, object] = {}
        if reason:
            fields["reason"] = reason
        if code:
            fields["code"] = code
        if about and _CODE.fullmatch(about):
            fields["k"] = about
        if n > 0:
            fields["n"] = n
        store = self._ctx.store
        with store.tx():
            if store.relay_drop(raw):
                self._ctx.events.emit(ev.evt_gateway_copy_relay, variant, fields)


__all__ = ["JOB", "LOOK_S", "Relay", "state_of"]
