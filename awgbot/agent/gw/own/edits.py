"""queue.py — свои правки серверу: очередь правок под меткой запуска, сверка файлов с базой и очередью, отправка.

Правка (кнопка, файл руками) сверкой становится правкой в очереди и уходит серверу; уже ушедшие в
этой сессии правки на каждом такте не повторяются — это был бы маячок; их повторит подключение или ответ сервера.
Файлов своих списков нет (VPN-транзит выключен или не применился) — сверки нет: отсутствие файла удалением не
считается; нет хотя бы одного из двух — тоже «файлов нет» (по признакам службы хоста, а не по отпечатку: без файла
«напрямую» список помощника читался бы как удаление всех его записей). Канона ещё нет — сверки тоже нет: первый
список уйдёт целиком правками `init` по первому канону.
"""
from __future__ import annotations

import logging

from awgbot.agent.gw.host.model import Env
from awgbot.agent.gw.own import canon
from awgbot.agent.gw.own.ctx import Ctx
from awgbot.agent.gw.own.store import BASE, FILES_PRINT, PENDING, Rec
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.ownlists import MAX_EVENTS
from awgbot.core.lan.model import OwnFiles
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.gw.own")


def pending(ctx: Ctx) -> Rec:
    p = ctx.store.obj(PENDING)
    if not isinstance(p.get("ev"), list):
        p["ev"] = []
    return p


def events_of(p: Rec) -> list[list[object]]:
    raw = p.get("ev")
    return [e for e in raw if isinstance(e, list) and len(e) >= 3] if isinstance(raw, list) else []


def pending_set(ctx: Ctx, p: Rec) -> None:
    """Пустая очередь хранит `run` и `n`: иначе после применения канона следующая правка ушла бы с `n=1`, и
    сервер отбросил бы её как повтор."""
    n = p.get("n")
    ev = events_of(p)
    keep: Rec = {"run": str(p.get("run") or ""), "n": n if isinstance(n, int) else 0, "ev": ev}
    if p.get("sent_at") and ev:
        keep["sent_at"] = p["sent_at"]
    ctx.store.put(PENDING, keep if (ev or keep["run"]) else None)


def add_events(ctx: Ctx, changes: list[tuple[str, str]], init: bool = False) -> None:
    """Дописать правки под меткой запуска. Неотправленные правки прошлого запуска — под новую метку, с единицы."""
    p = pending(ctx)
    run = ctx.run_id()
    if p.get("run") != run:
        old = events_of(p)
        p = {"run": run, "n": len(old),
             "ev": [[i + 1, e[1], e[2], e[3] if len(e) > 3 else False] for i, e in enumerate(old)]}
    ev = events_of(p)
    n = p.get("n")
    count = n if isinstance(n, int) else 0
    for d, kind in changes:
        count += 1
        ev.append([count, d, kind, bool(init)])
    p.update({"n": count, "ev": ev})
    if changes:
        p.pop("sent_at", None)
    pending_set(ctx, p)


def unsent(ctx: Ctx) -> bool:
    p = pending(ctx)
    return bool(events_of(p)) and not p.get("sent_at")


def lan_on(ctx: Ctx) -> bool | None:
    """VPN-транзит включён — живым чтением строк юнита; не прочитаны — `None`."""
    try:
        return bool(ctx.gwhost.env().lan_mode)
    except (HostRefused, ApiError) as e:
        log.warning("свои списки: строки юнита обвязки не прочитаны: %s", e)
        return None


def mode_of(env: Env | None) -> bool | None:
    """VPN-транзит включён — по строкам юнита обхода такта; не прочитаны — `None` («не узнать», а не «выключен»)."""
    if env is None:
        log.warning("свои списки: строки юнита обвязки обходом такта не прочитаны")
        return None
    return bool(env.lan_mode)


def local(ctx: Ctx, files: OwnFiles | None = None) -> dict[str, str] | None:
    """Свои списки на хосте `{домен: вид}`; `None` — нет хотя бы одного из двух файлов, VPN-транзит выключен или
    помощник не ответил."""
    return local_on(ctx, lan_on(ctx), files)


def local_on(ctx: Ctx, on: bool | None, files: OwnFiles | None = None) -> dict[str, str] | None:
    """`local` при известном режиме VPN-транзита (`None` — не узнать: как выключен, файлов не читаем)."""
    if not on:
        return None
    try:
        got = files if files is not None else ctx.host.files()
        if not (got.vpn and got.ru):
            return None
        return dict(canon.local_of(ctx.host.items()))
    except HostRefused as e:
        log.warning("свои списки: файлы не прочитаны: %s", e)
        return None


def reconcile(ctx: Ctx) -> bool:
    """Сверка файлов с базой ⊕ очередью; нашлась правка мимо канона — правкой в очередь. Ответ — нашлись ли новые
    правки (решает сверка файлов, а не слова помощника)."""
    return reconcile_on(ctx, lan_on(ctx))


def reconcile_on(ctx: Ctx, on: bool | None) -> bool:
    """`reconcile` при известном режиме VPN-транзита (`None` — не узнать: не сверяем)."""
    if not on:
        return False
    try:
        got = ctx.host.files()
    except HostRefused as e:
        log.warning("свои списки: отпечаток файлов не прочитан: %s", e)
        return False
    fp = str(got.digest)
    if fp == ctx.store.text(FILES_PRINT):
        return False
    files = local_on(ctx, on, got)
    if files is None:
        return False
    with ctx.store.tx():
        ctx.store.put_text(FILES_PRINT, fp)
        base = ctx.store.obj(BASE)
        if not base:
            return False
        expected = canon.apply_events(canon.items_of(base.get("items")), events_of(pending(ctx)))
        changes = canon.diff(files, expected)
        if changes:
            add_events(ctx, changes)
    if changes:
        log.info("свои списки: правок мимо канона — %s, уходят серверу", len(changes))
    return bool(changes)


def outgoing(ctx: Ctx) -> tuple[str, list[list[object]]]:
    """(метка, правки) для отправки; момент первой отправки запоминается — по нему «сервер не отвечает»."""
    p = pending(ctx)
    if not events_of(p):
        return "", []
    if p.get("run") != ctx.run_id():
        add_events(ctx, [])                       # перенумеровать под текущую метку
        p = pending(ctx)
    if not p.get("sent_at"):
        p["sent_at"] = str(ctx.clock.moment())
        pending_set(ctx, p)
    return str(p.get("run") or ""), events_of(p)


def push(ctx: Ctx) -> bool:
    """Свои правки серверу пачками по `MAX_EVENTS`; пусто или сессии нет — ничего. Ответ — ушло ли что-нибудь."""
    with ctx.store.tx():
        run, events = outgoing(ctx)
    if not events:
        return False
    sent = False
    for i in range(0, len(events), MAX_EVENTS):
        rows: list[Json] = [[x if isinstance(x, (str, int, bool)) else str(x) for x in e]
                            for e in events[i:i + MAX_EVENTS]]
        try:
            if not ctx.channel.send("own_ev", {"run": run, "ev": rows}):
                return sent
        except ApiError as e:
            log.warning("свои списки: правки серверу не ушли: %s", e)
            return sent
        sent = True
    return sent


def ask(ctx: Ctx) -> bool:
    """Попросить канон снова: `own_ev` без правок сбрасывает у сервера «уже слал в этой сессии»."""
    run = str(pending(ctx).get("run") or "") or "-"
    try:
        return bool(ctx.channel.send("own_ev", {"run": run, "ev": []}))
    except ApiError as e:
        log.warning("свои списки: просьба о каноне не ушла: %s", e)
        return False


__all__ = ["add_events", "ask", "events_of", "lan_on", "local", "local_on", "mode_of", "outgoing", "pending",
           "pending_set", "push", "reconcile", "reconcile_on", "unsent"]
