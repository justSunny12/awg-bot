"""revert.py — возврат прежней версии по слову сервера: попытка, ожидание свободы службы хоста, итог отказа.

Слово (`words.revert_in`) пишет намерение — запись `reverting` с `busy_at` — и сразу делает попытку: свободна служба
хоста — откат начинается в обработчике слова. Пока `busy_at` стоит, откат **не начат**: `proc` и `applied_at` у записи
нет, судить «установщик не вернул» нечем. Начат — `busy_at` снят, `proc` и `applied_at` поставлены до вызова.

Отказ судится по классу (`kernel.host`), как у ступени: «не начато, временно» (`later`: идёт фиксация, задание, служба
хоста перезапускается) и «есть ли на что вернуться — не узнать» — не итог: долгая задача (`wait`) опрашивает занятость
раз в `BUSY_POLL_S` и повторяет попытку, не дольше `BUSY_WAIT_S` от `busy_at` — перезапуск агента срока не продлевает.
По сроку — `revert_failed`: `busy` с пустым `k` либо `host` с кодом, если на последнем опросе занятость не прочиталась.
«Исход не узнан» (`unsure`) — откат мог пойти: запись остаётся начатой с пометкой `unsure`, судит факт
(`run._settle_same`: установщик пошёл — он заменит процесс, нет — `revert_failed{revert}`). Прочий отказ и «вернуться не
на что» — итог сразу. Пока шлюз ждёт, серверу он не отвечает: у сервера запись `reverting` держит очередь и ход.

Попытку делают и слово, и долгая задача: начинает тот, кто под замком команды снял `busy_at`.
"""
from __future__ import annotations

import threading

from awgbot.agent.gw.upd import ack
from awgbot.agent.gw.upd.ack import Why
from awgbot.agent.gw.upd.ctx import Ctx, log
from awgbot.agent.gw.upd.model import BUSY_POLL_S
from awgbot.agent.gw.upd.plan import refused_code, said
from awgbot.agent.gw.upd.store import Rec
from awgbot.agent.kernel.host import HostRefused, later, unsure
from awgbot.agent.updates.model import BUSY_WAIT_S
from awgbot.proto.errors import ApiError


def waiting(cmd: Rec) -> bool:
    """Откат принят и ещё не начат."""
    return cmd.get("state") == "reverting" and cmd.get("busy_at") is not None


def led(cmd: Rec) -> bool:
    """Откат, который ведёт долгая задача: ждёт свободы либо исход его запуска не узнан."""
    return waiting(cmd) or (cmd.get("state") == "reverting" and bool(cmd.get("unsure")))


def accept(ctx: Ctx, cmd: Rec, to: str) -> Rec:
    """Намерение вернуться на `to` — запись «не начат» (под замком команды); срок ожидания — от этого момента."""
    out: Rec = {**_bare(cmd), "state": "reverting", "revert_to": to, "step": "", "busy_at": ctx.now(), "unsure": False,
                "at": str(ctx.clock.moment())}
    with ctx.store.tx():
        ctx.store.put(out)
    return out


def _bare(cmd: Rec) -> Rec:
    """Запись без отметок хода: ни «не начат», ни «начат»."""
    return {k: v for k, v in cmd.items() if k not in ("busy_at", "proc", "applied_at")}


def _same(cur: Rec, cmd: Rec) -> bool:
    return cur.get("id") == cmd.get("id") and cur.get("state") == "reverting" \
        and cur.get("revert_to") == cmd.get("revert_to")


def end(ctx: Ctx, cmd: Rec, why: Why | None) -> None:
    """Итог отката `cmd` — если запись всё ещё о нём: `None` — вернулся, иначе «не вернулся» с причиной."""
    with ctx.lock:
        cur = ctx.store.cmd()
        if _same(cur, cmd):
            ack.record(ctx, _bare(cur), "reverted" if why is None else "revert_failed", why)


def start(ctx: Ctx, cmd: Rec) -> Why | None:
    """Одна попытка начать откат `cmd`. Ответ — почему он не начат и ждёт дальше; `None` — начат, рассужен или его
    ведёт другой."""
    to = str(cmd.get("revert_to") or "")
    try:
        ready = ctx.updates.revert_ready(ack.plain(to))
    except HostRefused as e:
        if later(e.refusal) or unsure(e.refusal):
            log.info("набор: откат на %s — есть ли на что вернуться, не узнать, жду: %s", to, e)
            return _wait_why(e)
        end(ctx, cmd, _host_why(e))
        return None
    except ApiError as e:
        end(ctx, cmd, _host_why(e))
        return None
    if not ready:
        log.warning("набор: откат на %s не начат — вернуться не на что", to)
        end(ctx, cmd, Why("revert"))
        return None
    with ctx.lock:
        cur = ctx.store.cmd()
        if not _same(cur, cmd) or not waiting(cur):
            return None
        since = cur["busy_at"]
        with ctx.store.tx():
            ctx.store.put({**_bare(cur), "proc": ctx.proc, "applied_at": ctx.now(), "unsure": False})
    try:
        ctx.updates.revert(ack.plain(to))
    except HostRefused as e:
        return _refused(ctx, cmd, e, since)
    except ApiError as e:
        end(ctx, cmd, Why("revert") if e.data.get("why") == "no_prev" else _host_why(e))
        return None
    log.info("набор: откат на %s — возвращаю прежнюю версию", to)
    return None


def _refused(ctx: Ctx, cmd: Rec, e: HostRefused, since: object) -> Why | None:
    """Служба хоста отказала откату: не начато, временно — снова ждать в том же сроке (`since`); исход не узнан —
    пометка; иначе — итог."""
    wait, unknown = later(e.refusal), unsure(e.refusal)
    if not wait and not unknown:
        end(ctx, cmd, _host_why(e))
        return None
    with ctx.lock:
        cur = ctx.store.cmd()
        if not _same(cur, cmd):
            return None
        with ctx.store.tx():
            ctx.store.put({**_bare(cur), "busy_at": since} if wait else {**cur, "unsure": True})
    if unknown:
        log.warning("набор: исход отката на %s не узнан — сужу по факту: %s", cmd.get("revert_to"), e)
        return None
    log.info("набор: откат на %s не начат — служба хоста занята, жду: %s", cmd.get("revert_to"), e)
    return _wait_why(e)


def _wait_why(e: HostRefused) -> Why:
    """Причина ожидания — она же итог по сроку: занята — `busy` без цели, не ответила — `host` с кодом."""
    return Why("busy") if e.refusal.code == "busy" else _host_why(e)


def _host_why(e: HostRefused | ApiError) -> Why:
    return Why("host", k=refused_code(e), detail=said(e))


def _occupied(ctx: Ctx) -> Why | None:
    try:
        got = ctx.updates.install()
    except HostRefused as e:
        return _wait_why(e)
    except ApiError as e:
        return _host_why(e)
    return Why("busy") if got.busy or got.jobs else None


def wait(ctx: Ctx, stop: threading.Event) -> None:
    """Вести неначатый откат: свободна служба хоста — попытка (проверка источника — только перед ней: это запуск
    процесса), затем срок, затем пауза. Попытка есть всегда, даже если срок вышел, пока агент не работал."""
    while waiting(cmd := ctx.store.cmd()):
        why = _occupied(ctx) or start(ctx, cmd)
        if why is None:
            continue                                      # начат, рассужен или запись уже о другом
        at = cmd.get("busy_at")
        since = float(at) if isinstance(at, (int, float)) and not isinstance(at, bool) else 0.0
        if ctx.now() - since >= BUSY_WAIT_S:
            log.warning("набор: откат на %s не начат за срок — шлюз занят (%s)", cmd.get("revert_to"), why.code)
            end(ctx, cmd, why)
            continue
        if ctx.wait(stop, BUSY_POLL_S):
            return


__all__ = ["accept", "end", "led", "start", "wait", "waiting"]
