"""sess.py — память части состояния шлюза о живых сессиях и ответы шлюза на доставки.

Сессия: что шлюз назвал своим в приветствии (отпечатки фидов, записей соседей, канона своих списков; выпуск) и что
ушло ему этой сессией — доставка тех же данных идёт один раз за сессию на отпечаток, отметка ставится ДО отправки
(такт и слово шлюза не шлют дважды). Новая сессия начинает с чистого листа; память живёт до перезапуска.

Ответ шлюза на доставку (фиды — `gwlink_lists_N`, записи соседей — `gwlink_peer_svc_N`, канон своих списков —
`gwlink_own_ack_N`) — одной формой `{ok, hash, n, at, why?}`, `why` — причина провода `{c, k, n, d}`.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Final, Literal

from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.model import Delivery, DeliveryState, GwReason
from awgbot.agent.wire.gwchan import link as wlink
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.reasons import ReasonFamily, pack_reason, parse_reason
from awgbot.proto.types import Moment, sys_text

AckKey = Literal["gwlink_lists", "gwlink_peer_svc", "gwlink_own_ack"]


@dataclass
class Sess:
    agent: str
    lists_have: str
    svc_have: str | None                 # `None` — не знаем: записи уйдут, даже пустые
    own_have: str
    lists_sent: str = ""                 # «отпечаток@сверка» последней отправки фидов (или подтверждения)
    svc_sent: str | None = None          # отпечаток ушедших записей соседей; `None` — не слали
    own_sent: str | None = None          # отпечаток ушедшего канона; `None` — не слали


class Memory:
    def __init__(self) -> None:
        self.lock: Final = threading.RLock()
        self._sess: dict[int, Sess] = {}

    def open(self, slot: int, sess: Sess) -> None:
        with self.lock:
            self._sess[int(slot)] = sess

    def close(self, slot: int) -> None:
        with self.lock:
            self._sess.pop(int(slot), None)

    def get(self, slot: int) -> Sess | None:
        with self.lock:
            return self._sess.get(int(slot))

    def slots(self) -> list[int]:
        with self.lock:
            return sorted(self._sess)


def ack_put(ctx: Ctx, name: AckKey, family: ReasonFamily, slot: int, body: dict[str, Json] | object) -> None:
    """Ответ шлюза на доставку — в состояние слота одной формой."""
    src = body if isinstance(body, dict) else {}
    n = src.get("n")
    rec: dict[str, Json] = {"ok": src.get("ok") is True, "hash": wlink.clean_hex(src.get("hash")),
                            "n": n if isinstance(n, int) and not isinstance(n, bool) else 0,
                            "at": str(ctx.clock.moment())}
    if "why" in src:
        rec["why"] = pack_reason(family, parse_reason(family, src.get("why")))
    with ctx.store.tx(immediate=True):
        if ctx.store.rows.get(int(slot)) is not None:
            ctx.store.state.put_json(name, rec, int(slot))


def ack_get(ctx: Ctx, name: AckKey, slot: int) -> dict[str, Json]:
    return ctx.store.state.obj(name, int(slot))


def hello_ack(ctx: Ctx, name: AckKey, family: ReasonFamily, slot: int, digest: str) -> None:
    """Шлюз назвал своим то, что сервер раздал бы: доставка не нужна, и это подтверждение (иначе ответа ждали бы
    вечно). Пишется, только если записанный ответ — о другом отпечатке."""
    if ack_get(ctx, name, slot).get("hash") != digest:
        ack_put(ctx, name, family, slot, {"ok": True, "hash": digest, "n": 0})


def delivery(ctx: Ctx, name: AckKey, family: ReasonFamily, slot: int, digest: str, sent: bool,
             empty_ok: bool = False) -> Delivery:
    """Доставка и ответ шлюза: ответ о нынешнем отпечатке — принята или нет и почему; иначе ушла этой сессией и
    ответа нет — `sent`, не уходила — `none`. `empty_ok` — подтверждённое пустое (снятые записи) — тоже ответ."""
    got = ack_get(ctx, name, slot)
    at = got.get("at")
    when = Moment(at) if isinstance(at, str) and at else None
    if got and got.get("hash") == digest and (digest or empty_ok):
        ok = got.get("ok") is True
        state: DeliveryState = "ok" if ok else "failed"
        return Delivery(state=state, why=None if ok else reason(family, got.get("why")), at=when)
    return Delivery(state="sent" if sent else "none", why=None, at=None)


def reason(family: ReasonFamily, raw: Json) -> GwReason:
    r = parse_reason(family, raw)
    return GwReason(family=family, code=r.c[:24], key=r.k[:64], n=int(r.n), detail=sys_text(r.d))


__all__ = ["AckKey", "Memory", "Sess", "ack_get", "ack_put", "delivery", "hello_ack", "reason"]
