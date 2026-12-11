"""words.py — слова сервера семейства `upd`: команда обновления, фиксация набора, откат набора.

`upd`: та же команда (сервер повторил после переподключения) — текущий ответ; идёт другая — `refused{busy, k: её
цель}`, своя идёт дальше; новая — запись `checking` и побудка долгой задачи. `upd_commit`: набор зафиксирован —
удержанное прежнее прочь. `upd_revert{id, to}`: номер не своей команды (или команды нет) — новая запись возврата
вслед за сервером (`why=back`, `prev` — установленная); идёт своя команда с другим номером — `revert_failed{busy,
k: её цель}` этим номером, своя идёт дальше; уже на `to` — `reverted`; есть на что вернуться — возврат на месте
(`updates.revert(to)`: источник — удержание, прежнее или снимок не новее `to`, выбирает установщик; итог скажет
новый процесс), повтор той же команды второго не запускает; не на что — `revert_failed{revert}`. Ответ всегда несёт
номер из слова сервера. Версию шлюз сам не меняет: обновление и возврат — только по слову сервера.
"""
from __future__ import annotations

from awgbot.agent.gw.upd import ack
from awgbot.agent.gw.upd.ack import Why
from awgbot.agent.gw.upd.ctx import Ctx, log
from awgbot.agent.gw.upd.plan import refused_code, said
from awgbot.agent.gw.upd.store import Rec
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan.kinds import Body
from awgbot.agent.wire.gwchan.reasons import Reason, pack_reason
from awgbot.common.version import numbers
from awgbot.proto.errors import ApiError

TRIES_MAX = 9


def upd_in(ctx: Ctx, body: Body) -> None:
    rid, target = str(body.get("id") or ""), str(body.get("target") or "")
    if not rid or not numbers(target):
        log.info("набор: команда обновления не разобрана — пропускаю")
        return
    with ctx.lock:
        cur = ctx.store.cmd()
        if cur.get("id") == rid:
            ack.current(ctx, cur)
            return
        if cur.get("state") in ack.ACTIVE:
            # своя команда идёт дальше; новой — отказ
            refused = ack.body(ctx, {}, "refused", rid=rid)
            refused["why"] = pack_reason("upd", Reason("busy", k=ack.tag(cur.get("target"))))
            ack.send(ctx, refused)
            return
        tries = body.get("tries")
        cmd: Rec = {"id": rid, "target": ack.tag(target), "digest": str(body.get("digest") or "")[:64],
               "why": "catchup" if body.get("why") == "catchup" else "fleet", "hold": bool(body.get("hold")),
               "tries": min(max(tries, 0), TRIES_MAX) if isinstance(tries, int) and not isinstance(tries, bool) else 0,
               "prev": ack.tag(ack.installed(ctx)), "step": "", "state": "checking", "at": str(ctx.clock.moment())}
        with ctx.store.tx():
            ctx.store.put(cmd)
    log.info("набор: команда сервера%s — обновиться до %s", _server(ctx), cmd["target"])
    ctx.kick()


def _server(ctx: Ctx) -> str:
    """Версия сервера для строки журнала (условий по ней нет)."""
    try:
        got = ctx.channel.server().version
    except Exception:                                     # noqa: BLE001
        return ""
    return f" {got}" if got else ""


def commit_in(ctx: Ctx, body: Body) -> None:
    with ctx.lock:
        cmd = ctx.store.cmd()
        if not cmd.get("id") or str(body.get("id") or "") != cmd.get("id"):
            return
        with ctx.store.tx():
            ctx.store.put({**cmd, "committed": True})
    try:
        ctx.updates.commit()
    except (HostRefused, ApiError) as e:
        log.warning("набор: удержанное прежнее не снято: %s", e)
        return
    log.info("набор: команда %s зафиксирована — прежняя версия больше не держится", cmd.get("id"))


def revert_in(ctx: Ctx, body: Body) -> None:
    to = ack.tag(body.get("to"))
    rid = str(body.get("id") or "")
    if not rid or not numbers(to):
        log.info("набор: команда возврата не разобрана — пропускаю")
        return
    with ctx.lock:
        cmd = ctx.store.cmd()
        if cmd.get("id") != rid:
            if cmd.get("state") in ack.ACTIVE:
                # своя команда идёт дальше; серверу — «занят» его номером, иначе он ждал бы ответа до срока
                busy = ack.body(ctx, {}, "revert_failed", rid=rid)
                busy["why"] = pack_reason("upd", Reason("busy", k=ack.tag(cmd.get("target"))))
                ack.send(ctx, busy)
                return
            have = ack.tag(ack.installed(ctx))
            cmd = {"id": rid, "target": have, "digest": "", "why": "back", "hold": False, "tries": 0, "prev": have,
                   "step": "", "state": "idle", "at": str(ctx.clock.moment())}
        if cmd.get("state") in ("reverting", "reverted", "revert_failed") and cmd.get("revert_to") == to:
            ack.current(ctx, cmd)                         # повтор той же команды отката — второго не запускать
            return
        own = numbers(ack.installed(ctx))
        if numbers(to) == own:
            ack.record(ctx, cmd, "reverted", say=False, revert_to=to)     # откатывать нечего — сказать нечего
            return
        if own and numbers(to) > own:
            # «назад» вверх — не возврат: источника выше установленного нет, установщика не зовём
            log.warning("набор: откат на %s не начат — установлена версия ниже", to)
            ack.record(ctx, cmd, "revert_failed", Why("revert"), revert_to=to)
            return
        try:
            ready = ctx.updates.revert_ready(ack.plain(to))
        except (HostRefused, ApiError) as e:
            ack.record(ctx, cmd, "revert_failed", _host_why(e), revert_to=to)
            return
        if not ready:
            log.warning("набор: откат на %s не начат — вернуться не на что", to)
            ack.record(ctx, cmd, "revert_failed", Why("revert"), revert_to=to)
            return
        cmd = {**cmd, "state": "reverting", "revert_to": to, "step": "", "proc": ctx.proc, "applied_at": ctx.now(),
               "at": str(ctx.clock.moment())}
        with ctx.store.tx():
            ctx.store.put(cmd)
    log.info("набор: откат на %s — возвращаю прежнюю версию", to)
    try:
        ctx.updates.revert(ack.plain(to))
    except (HostRefused, ApiError) as e:
        no_prev = isinstance(e, ApiError) and e.data.get("why") == "no_prev"
        why = Why("revert") if no_prev else _host_why(e)
        with ctx.lock:
            cur = ctx.store.cmd()
            if cur.get("id") == cmd.get("id") and cur.get("state") == "reverting":
                ack.record(ctx, cur, "revert_failed", why)


def _host_why(e: HostRefused | ApiError) -> Why:
    """Отказ службы хоста возврату: занята установкой или заданием — «занят» (сервер повторит по своему сроку, это не
    итог), иное — `host` с кодом."""
    busy = e.refusal.code == "busy" if isinstance(e, HostRefused) else e.name == "busy"
    if busy:
        return Why("busy", k=refused_code(e))
    return Why("host", k=refused_code(e), detail=said(e))


__all__ = ["commit_in", "revert_in", "upd_in"]
