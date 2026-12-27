"""peers.py — записи серверов соседних сетей от сервера → резолвер шлюза; ответ серверу; повтор отложенного.

Записи с сервера — недоверенные: чистка по подсетям соседей из юнита обвязки (запись с адресом вне подсетей соседей,
не по форме или повтор адреса и порта в применение не идёт — остальные применяются), записи — типом службе хоста,
та сверяет форму ещё раз и собирает файл сама. Пустой список — записи снимаются. Помощника нет (обвязка старого
образца) — обвязка перевыставляется (не чаще `REASSERT_GAP_S`), записи откладываются до такта: сервер второй раз за
сессию то же не пришлёт. Строки юнита не прочитаны или служба хоста занята — ничего не трогается, повтор по сроку
поломки ввода-вывода `io` (как у своих списков). VPN-транзит выключен — его выключение стёрло файл записей, и
принятое прежде забывается: иначе после включения сервер счёл бы записи стоящими.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Literal, Sequence

from awgbot.agent.gw.channel.model import Broken, broken_of
from awgbot.agent.gw.host.model import Env
from awgbot.agent.gw.svc.ctx import Ctx, rows, service_rec
from awgbot.agent.gw.svc.store import ERROR, PEER, PENDING
from awgbot.agent.kernel.host import HostRefused, later
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.reasons import Reason, SvcWhy, pack_reason
from awgbot.agent.wire.gwchan.services import MAX_PEER, Service, clean
from awgbot.core.dns.model import SmbService
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, Port

log = logging.getLogger("awgbot.agent.gw.svc")

Why = Literal["off", "write", "host", "form", "no_helper", "unread"]
_WIRE: dict[Why, SvcWhy] = {"off": "off", "write": "write", "host": "host", "form": "form", "no_helper": "host",
                            "unread": "host"}


@dataclass(frozen=True)
class Failure:
    why: Why
    broken: Broken = ""
    detail: str = ""


@dataclass(frozen=True)
class Outcome:
    hash: str
    ok: bool
    n: int
    failure: Failure | None = None


def _smb(items: Sequence[Service]) -> list[SmbService]:
    return [SmbService(name=s.n, host=s.h, addr=Addr4(s.a), port=Port(int(s.p))) for s in items]


def _store(ctx: Ctx, digest: str, items: list[dict[str, object]], failure: Failure | None) -> Outcome:
    with ctx.store.tx():
        if failure is None:
            ctx.store.put(PEER, {"hash": digest, "items": list(items)})
            ctx.store.put(PENDING, None)
            ctx.store.put(ERROR, None)
        elif failure.why != "unread":                     # «не узнать» — не поломка: прежний итог остаётся, повтор
            ctx.store.put(ERROR, {"why": failure.why, "broken": failure.broken, "detail": failure.detail[:300]})
            if failure.why == "off":
                ctx.store.put(PEER, None)
    broken: Broken = "" if failure is None else failure.broken if failure.why == "write" else \
        "io" if failure.why == "unread" else ""
    try:
        ctx.channel.retry_note("peer_svc", broken)
    except ApiError as e:
        log.warning("шлюз: отметка повтора доставки записей не записана: %s", e)
    return Outcome(hash=digest, ok=failure is None, n=len(items), failure=failure)


def _put(ctx: Ctx, items: list[Service], nets: list[str]) -> Failure | None:
    try:
        ran = ctx.host.put(_smb(items), nets)
    except HostRefused as e:
        r = e.refusal
        if r.code == "unavailable" and r.why == "script":
            return Failure("no_helper", "no_helper")
        if r.code == "invalid":
            return Failure("form", "", r.why)
        if r.code == "failed" and r.why == "write":
            return Failure("write", broken_of(r.detail), r.detail)
        if later(r):
            return Failure("unread", "", r.detail or r.why)
        return Failure("host", "", r.detail or r.why)
    if ran.end != "ok":
        if ran.why == "input_write":
            return Failure("write", broken_of(ran.text), ran.text)
        return Failure("host", "", ran.text or str(ran.why or ran.end))
    return None


def apply(ctx: Ctx, digest: str, raw: object, env: Env | None = None) -> Outcome:
    """Записи соседей от сервера. `env` — строки юнита обхода такта (отложенное в такте: своего чтения нет); не
    даны — живое чтение (слово сервера вне такта)."""
    items_in: list[Json] = []
    for r in raw if isinstance(raw, list) else []:
        if isinstance(r, dict) and len(items_in) < MAX_PEER * 4:
            items_in.append({str(k): v for k, v in r.items() if isinstance(v, (str, int))})
    with ctx.lock:
        if env is None:
            try:
                env = ctx.gwhost.env()
            except (HostRefused, ApiError) as e:
                log.warning("шлюз: строки юнита обвязки не прочитаны — записи соседей не тронуты: %s", e)
                return _store(ctx, digest, [], Failure("unread"))
        if not env.lan_mode:
            return _store(ctx, digest, [], Failure("off"))
        peers = [str(n) for n in env.peer_lan_nets]
        items = clean(items_in, peers, MAX_PEER) if peers else []
        if len(items) < len(items_in):
            log.info("шлюз: записей соседей не по форме или вне подсетей соседей — %s, не применены",
                     len(items_in) - len(items))
        recs = [service_rec(s) for s in items]
        nets = [str(n) for n in env.lan_subnets]
        failure = _put(ctx, items, nets)
        if failure is not None and failure.why == "no_helper":
            if recs == rows(ctx.store.obj(PEER).get("items")) and not ctx.store.obj(ERROR):
                return _store(ctx, digest, recs, None)        # стоит то же, менять нечего
            try:
                ctx.gwhost.reassert("peer_services", True)
            except (HostRefused, ApiError) as e:
                log.warning("шлюз: обвязка не перевыставлена: %s", e)
            with ctx.store.tx():
                ctx.store.put(PENDING, {"hash": digest, "items": list(recs)})
            failure = _put(ctx, items, nets)
        if failure is None:
            log.info("шлюз: записи соседей применены (%s)", len(recs))
            return _store(ctx, digest, recs, None)
        return _store(ctx, digest, recs, failure)


def retry(ctx: Ctx, env: Env | None) -> Outcome | None:
    """Отложенное применение (помощника не было): помощник появился — применить то, что прислал сервер; итог —
    серверу тем же отпечатком (он его ждёт). VPN-транзит выключили — отложенное теряет смысл. Тот же отказ не про
    помощника — второй раз не пробуем. `env` — строки юнита обхода такта: режим и подсети — из них."""
    pending = ctx.store.obj(PENDING)
    if env is None:
        return None                                 # не узнать — отложенное не трогаем, следующим тактом
    if not env.lan_mode:
        if pending or ctx.store.obj(PEER):
            with ctx.store.tx():
                ctx.store.put(PENDING, None)
                ctx.store.put(PEER, None)
        return None
    if not pending:
        return None
    got = apply(ctx, str(pending.get("hash") or ""), pending.get("items"), env)
    if got.failure is not None and got.failure.why in ("no_helper", "unread"):
        return None                                 # помощника всё ещё нет или хост занят — ждём, серверу сказано
    if got.failure is not None:
        with ctx.store.tx():
            ctx.store.put(PENDING, None)
    return got


def answer(ctx: Ctx, got: Outcome) -> None:
    ack: dict[str, Json] = {"hash": got.hash, "ok": got.ok, "n": got.n}
    if got.failure is not None:
        f = got.failure
        ack["why"] = pack_reason("svc", Reason(_WIRE[f.why], k=f.broken or (f.why if f.why != _WIRE[f.why] else ""),
                                                d=f.detail))
    try:
        ctx.channel.send("peer_svc_ack", ack)
    except ApiError as e:
        log.warning("шлюз: ответ на записи соседей не ушёл: %s", e)


__all__ = ["Failure", "Outcome", "answer", "apply", "retry"]
