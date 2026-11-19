"""relay.py — резервная копия сервера AWG из чата бота шлюза: вид файла, части `rst_part`, ожидание `rst_done`.

На шлюзе ничего не хранится: файл читается из дескриптора в память на время передачи и уходит вместе с вызовом.
Передача одна за раз (вторая — `busy{why: relay}`, пока не кончится первая). Порядок проверок — как в 4.2.0: вид
файла (копия шлюза прежних версий, файл конфигурации шлюза, чужой, крупнее предела) — раньше занятости; занятость —
раньше «нет связи». Части уходят по порядку через очередь отправки сессии; сервер ответил раньше (отказ части) —
дальше незачем. Ответ ждётся до `RELAY_WAIT_S`. Сессия кончилась, когда ушло не всё, — «связь оборвалась» (`cut`:
человек присылает файл снова); все части ушли, а ответа нет (сессия кончилась или срок вышел) — `no_answer`: сервер
мог успеть принять копию и задать вопрос в чате своего бота — человеку сначала смотреть туда, как было и прежде.
"""
from __future__ import annotations

import logging
import os
from typing import Final, Mapping

from awgbot.agent.gw.channel import filekind
from awgbot.agent.gw.channel._ctx import Ctx, Relayed
from awgbot.agent.gw.channel.model import RELAY, RELAY_MAX, RELAY_WAIT_S, RelayWhy
from awgbot.agent.wire.gwchan import reasons
from awgbot.agent.wire.gwchan import relay as wire_relay
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Fd

log = logging.getLogger("awgbot.agent.gw.channel")


def _failed(why: RelayWhy, **extra: object) -> ApiError:
    return ApiError("failed", {"why": why, **extra})


class Relay:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx

    def send(self, file: Fd, name: str) -> None:
        data = self._read(file, name)
        live = self._ctx.live
        if not live.relay_busy.acquire(blocking=False):
            raise ApiError("busy", {"why": RELAY})
        try:
            self._send(data, name)
        finally:
            live.relay_busy.release()

    def _read(self, file: Fd, name: str) -> bytes:
        """Файл из дескриптора (он закрывается здесь); не резервная копия сервера — отказ с видом."""
        named = filekind.by_name(name)
        with os.fdopen(file, "rb") as f:
            if named == "gw":
                raise _failed("gw_backup")             # копия шлюза прежних версий: читать незачем
            if filekind.bundle_by_name(name):
                raise _failed("gw_bundle")
            data = f.read(RELAY_MAX + 1)
        if len(data) > RELAY_MAX:
            raise _failed("big" if named else "foreign")
        if filekind.bundle_by_content(data):
            raise _failed("gw_bundle")                  # файл конфигурации шлюза под любым именем
        kind = filekind.by_content(named, data)
        if kind == "gw":
            raise _failed("gw_backup")
        if not kind:
            raise _failed("foreign")
        return data

    def _send(self, data: bytes, name: str) -> None:
        live = self._ctx.live
        sess = live.sess
        if sess is None or sess.joining:
            # сессия сопряжения сервер на связь ещё не пустил: для передачи копии это то же, что связи нет
            raise _failed("offline")
        try:
            bodies = wire_relay.split(data, name)
        except wire_relay.RelayError as e:
            raise _failed("empty" if e.why == "empty" else "big") from None
        tid = str(bodies[0]["id"])
        waiting = Relayed()
        with live.lock:
            live.relays[tid] = waiting
        try:
            if not sess.put_parts("rst_part", bodies, waiting.done, waiting.sent):
                raise _failed("cut")
            self._ctx.wait(waiting.done, RELAY_WAIT_S)
        finally:
            with live.lock:
                live.relays.pop(tid, None)
        res = waiting.result
        if res is None:
            if waiting.sent.is_set():
                log.info("канал линка: резервная копия передана серверу, ответа нет")
                raise _failed("no_answer")
            log.info("канал линка: передача резервной копии серверу оборвалась")
            raise _failed("cut")
        if res.get("ok") is not True:
            # причина сервера кодом семейства `rst`; не названа или вне перечня — `unknown`
            raise _failed("refused", code=reasons.parse_reason("rst", res.get("why")).c)

    def answered(self, body: Mapping[str, Json]) -> None:
        """Слово сервера `rst_done`: ответ передаче с этим `id` (чужой `id` — мимо)."""
        live = self._ctx.live
        with live.lock:
            waiting = live.relays.get(str(body.get("id") or ""))
        if waiting is not None and not waiting.done.is_set():
            waiting.result = dict(body)
            waiting.done.set()

    def cut(self) -> None:
        """Сессия кончилась — ждать ответа не от кого."""
        live = self._ctx.live
        with live.lock:
            pending = [w for w in live.relays.values() if not w.done.is_set()]
        for waiting in pending:
            waiting.done.set()


__all__ = ["Relay"]
