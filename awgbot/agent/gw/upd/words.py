"""words.py — слова сервера семейства `upd`: команда обновления, фиксация набора, откат набора.

`upd`: та же команда (сервер повторил после переподключения) — текущий ответ; идёт другая — `refused{busy, k: её
цель}`, своя идёт дальше; новая — запись `checking` и побудка долгой задачи. `upd_commit`: набор зафиксирован —
удержанное прежнее прочь. `upd_revert{to}`: уже на `to` — `reverted`; прежнее в удержании — откат на месте
(`updates.revert`, итог скажет новый процесс), повтор той же команды отката второго не запускает; удержания нет —
`revert_failed{revert}` (понижения командой нет: назад — только снимок 5.x).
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
    with ctx.lock:
        cmd = ctx.store.cmd()
        if not cmd.get("id") or str(body.get("id") or "") != cmd.get("id") or not numbers(to):
            return
        if cmd.get("state") in ("reverting", "reverted", "revert_failed") and cmd.get("revert_to") == to:
            ack.current(ctx, cmd)                         # повтор той же команды отката — второго не запускать
            return
        if numbers(to) == numbers(ack.installed(ctx)):
            ack.record(ctx, cmd, "reverted", say=False, revert_to=to)     # откатывать нечего — сказать нечего
            return
        try:
            ready = ctx.updates.revert_ready()
        except (HostRefused, ApiError) as e:
            ack.record(ctx, cmd, "revert_failed", Why("host", k=refused_code(e), detail=said(e)), revert_to=to)
            return
        if not ready:
            log.warning("набор: откат на %s не начат — прежнее не держится", to)
            ack.record(ctx, cmd, "revert_failed", Why("revert"), revert_to=to)
            return
        cmd = {**cmd, "state": "reverting", "revert_to": to, "step": "", "proc": ctx.proc, "applied_at": ctx.now(),
               "at": str(ctx.clock.moment())}
        with ctx.store.tx():
            ctx.store.put(cmd)
    log.info("набор: откат на %s — возвращаю прежнюю версию", to)
    try:
        ctx.updates.revert()
    except (HostRefused, ApiError) as e:
        no_prev = isinstance(e, ApiError) and e.data.get("why") == "no_prev"
        why = Why("revert") if no_prev else Why("host", k=refused_code(e), detail=said(e))
        with ctx.lock:
            cur = ctx.store.cmd()
            if cur.get("id") == cmd.get("id") and cur.get("state") == "reverting":
                ack.record(ctx, cur, "revert_failed", why)


__all__ = ["commit_in", "revert_in", "upd_in"]
