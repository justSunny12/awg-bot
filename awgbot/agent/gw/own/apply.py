"""apply.py — канон своих списков от сервера: применение полным списком, отложенное до перевыставления обвязки,
ответ серверу, догрузка адресов новых доменов.

Канон применяется, только когда все свои правки в нём учтены (`upto` покрывает очередь), иначе свои правки уходят
ещё раз и ответа нет: следующий канон придёт с ними. Первая синхронизация или откат сервера (другое поколение,
номер меньше) — весь свой список правками `init`, один раз; список пуст — отправлять нечего, канон применяется
сразу (иначе шлюз после переустановки сервера не применил бы его никогда). Помощник старого образца (полного списка
не умеет) — обвязка перевыставляется, канон откладывается до такта. Юнит обвязки или помощник не прочитаны — отказ
`host` без записи и без перевыставления (не узнать — не «выключено» и не «старого образца»), повтор по сроку. База —
то, что помощник действительно записал.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Literal, cast

from awgbot.agent.gw.channel.model import Broken, broken_of
from awgbot.agent.gw.own import canon, edits, status
from awgbot.agent.gw.own.ctx import Ctx
from awgbot.agent.gw.own.store import BASE, DEFERRED, ERROR, FILES_PRINT, REJECTED, Rec
from awgbot.agent.kernel.host import HostRefused, later
from awgbot.agent.wire.gwchan.kinds import Body, Json
from awgbot.agent.wire.gwchan.link import clean_hex
from awgbot.agent.wire.gwchan.ownlists import REJ_KEEP
from awgbot.agent.wire.gwchan.reasons import OwnWhy, Reason, pack_reason
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.gw.own")

Why = Literal["off", "no_files", "write", "no_helper", "host"]
_WIRE: dict[Why, OwnWhy] = {"off": "off", "no_files": "host", "write": "write", "no_helper": "no_helper",
                            "host": "host"}


@dataclass(frozen=True)
class Failure:
    """Почему канон не применён: код (`no_files` — файлов своих списков нет: обвязка VPN-транзита ещё не встала),
    поломка на шлюзе, текст системы; `unread` — служба хоста не ответила на чтение (юнит обвязки, помощник): на
    шлюзе ничего не тронуто и не записано, серверу — `host`, повтор — по сроку."""
    why: Why
    broken: Broken = ""
    detail: str = ""
    unread: bool = False


@dataclass(frozen=True)
class Outcome:
    """Итог разбора канона. `skipped` — не применён по правилам сверки (`init`, `pending`): ответа нет, свои
    правки уходят ещё раз; `fill` — новые домены «в туннель» для догрузки адресов."""
    hash: str
    ok: bool
    n: int = 0
    failure: Failure | None = None
    skipped: str = ""
    fill: tuple[str, ...] = ()


def refused(e: HostRefused) -> Failure:
    r = e.refusal
    if r.code == "unavailable" and r.why == "script":
        return Failure("no_helper", "no_helper")
    if r.code == "failed" and r.why == "write":
        return Failure("write", broken_of(r.detail), r.detail)
    return Failure("host", "", r.detail or r.why)


def _int(v: object) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


def _rejected_in(ctx: Ctx, rej: object) -> None:
    rows: list[object] = []
    for r in rej if isinstance(rej, list) else []:
        if isinstance(r, list) and len(r) >= 2 and len(rows) < REJ_KEEP:
            rows.append([str(r[0])[:64], str(r[1])[:64]])
    ctx.store.put(REJECTED, rows or None)


def _own_sync(ctx: Ctx) -> bool | None:
    try:
        return bool(ctx.host.counts().own_sync)
    except HostRefused as e:
        log.warning("свои списки: помощник не прочитан: %s", e)
        return None


def _store(ctx: Ctx, digest: str, base: Rec | None, failure: Failure | None, unfilled: bool | None = None) -> Outcome:
    """`unfilled` — итог полного списка помощником (`None` — помощник не звался: отметку не трогать)."""
    fp = ""
    if base is not None:
        try:
            fp = str(ctx.host.files().digest)
        except HostRefused as e:
            log.warning("свои списки: отпечаток файлов после применения не прочитан: %s", e)
    with ctx.store.queue_tx():
        if unfilled is not None:
            status.mark_unfilled(ctx, unfilled)
        if base is not None:
            ctx.store.put(BASE, base)
            p = edits.pending(ctx)
            edits.pending_set(ctx, {"run": p.get("run"), "n": p.get("n"), "ev": []})
            ctx.store.put(DEFERRED, None)
            if fp:
                ctx.store.put_text(FILES_PRINT, fp)
        if failure is None:
            ctx.store.put(ERROR, None)
        else:
            ctx.store.put(ERROR, {"why": failure.why, "broken": failure.broken, "detail": failure.detail[:300]})
    _retry_note(ctx, failure)
    items = base.get("items") if base is not None else None
    return Outcome(hash=digest, ok=failure is None and base is not None,
                   n=len(items) if isinstance(items, dict) else 0, failure=failure)


def _retry_note(ctx: Ctx, failure: Failure | None) -> None:
    """Повтор после поломки — только для поломки на шлюзе: запись входного файла помощнику (её чинят руками, и после
    починки то же присланное применится), файлов своих списков ещё нет (`no_helper`: снимается тем, что файлы
    легли, — просить тогда сразу) и служба хоста не ответила на чтение (сервер второй раз за сессию то же не
    пришлёт — просить по сроку поломки ввода-вывода `io`, не раньше `RETRY_AFTER_S` канала). Отказ по содержимому
    или из-за обвязки повтором не лечится. Сроки просьб держит канал (`gw.channel.retry_due`)."""
    broken: Broken = ""
    if failure is not None and failure.why == "write":
        broken = failure.broken
    elif failure is not None and failure.why == "no_files":
        broken = "no_helper"
    elif failure is not None and failure.unread:
        broken = "io"
    try:
        ctx.channel.retry_note("own", broken)
    except ApiError as e:
        log.warning("свои списки: отметка повтора доставки не записана: %s", e)


def _unread(ctx: Ctx, digest: str) -> Outcome:
    """Служба хоста не ответила на чтение, без которого канон не применить, или занята: «не узнать» — не «выключено»
    и не «старого образца». На шлюзе ничего не пишется и обвязка не перевыставляется; серверу — `host`; повтор по сроку."""
    failure = Failure("host", unread=True)
    _retry_note(ctx, failure)
    return Outcome(hash=digest, ok=False, failure=failure)


def apply(ctx: Ctx, body: Body, mode: bool | None = None) -> Outcome:
    """Канон сервера. `mode` — режим VPN-транзита шага такта (отложенный канон: своего чтения нет); не дан — живое
    чтение (слово сервера вне такта)."""
    digest = clean_hex(body.get("hash"))
    gen = str(body.get("gen") or "")[:32]
    ver = _int(body.get("ver"))
    items = canon.items_of(body.get("items"))
    upto = body.get("upto")
    up_run, up_n = (str(upto[0] or ""), _int(upto[1])) if isinstance(upto, list) and len(upto) == 2 else ("", 0)
    with ctx.lock:
        with ctx.store.tx():
            _rejected_in(ctx, body.get("rej"))
        on = edits.lan_on(ctx) if mode is None else mode
        if on is None:
            return _unread(ctx, digest)
        if not on:
            return _store(ctx, digest, None, Failure("off"))
        files = edits.local_on(ctx, on)
        if files is None:
            return _store(ctx, digest, None, Failure("no_files"))
        base = ctx.store.obj(BASE)
        p = edits.pending(ctx)
        events = edits.events_of(p)
        first = bool(files) and (not base or gen != base.get("gen") or ver < _int(base.get("ver")))
        if first and not any(len(e) > 3 and e[3] is True for e in events):
            with ctx.store.queue_tx():
                edits.add_events(ctx, sorted(files.items()), init=True)
            log.info("свои списки: первая синхронизация — %s доменов уходят серверу", len(files))
            return Outcome(hash=digest, ok=False, skipped="init")
        # правка файлов мимо агента после последнего такта — тоже правка: канон стёр бы её без следа
        if edits.reconcile_on(ctx, on) or any(p.get("run") != up_run or _int(e[0]) > up_n for e in events):
            return Outcome(hash=digest, ok=False, skipped="pending")
        helper = _own_sync(ctx)
        if helper is None:
            return _unread(ctx, digest)
        if not helper:
            failure = _defer(ctx, body)
            if failure is not None:
                return _store(ctx, digest, None, failure)
        rec: Rec = {"gen": gen, "ver": ver, "hash": digest, "items": items}
        if items == files:
            return _store(ctx, digest, rec, None)
        vpn, ru = canon.split(items)
        try:
            ran = ctx.host.sync(vpn, ru)
        except HostRefused as e:
            return _unread(ctx, digest) if later(e.refusal) else _store(ctx, digest, None, refused(e))
        if ran.end != "ok":
            if ran.why == "lists_busy":                  # идёт сборка фидов: занято, а не поломка
                return _unread(ctx, digest)
            if ran.why == "input_write":
                return _store(ctx, digest, None, Failure("write", broken_of(ran.text), ran.text))
            return _store(ctx, digest, None, Failure("host", "", ran.text or str(ran.why or ran.end)))
        written = edits.local_on(ctx, on)          # режим — тот же, что у сверки выше: одно чтение на применение
        rec["items"] = items if written is None else written
        # набор не перестроен — канон всё равно применён (списки записаны, серверу `ok`: прислать его снова — тот же
        # итог); видно отметкой в проверке своих списков
        got = _store(ctx, digest, rec, None, unfilled="fill_skipped" in ran.warns)
    log.info("свои списки: применён канон сервера (%s)", got.n)
    stored = rec["items"] if isinstance(rec["items"], dict) else {}
    new_vpn = tuple(sorted(d for d, k in stored.items() if k == "vpn" and files.get(d) != "vpn"))
    return Outcome(hash=got.hash, ok=got.ok, n=got.n, fill=new_vpn)


def _defer(ctx: Ctx, body: Body) -> Failure | None:
    """Помощник старого образца: обновление агента положило новые скрипты, а юнит их не запускал — перевыставить
    обвязку (не чаще `REASSERT_GAP_S`) и отложить канон до такта: сервер второй раз за сессию то же не пришлёт.
    Ответ — поломка (`None` — помощник уже обновился, применяем)."""
    try:
        ctx.gwhost.reassert("own_lists", True)
    except (HostRefused, ApiError) as e:
        log.warning("свои списки: обвязка не перевыставлена: %s", e)
    with ctx.store.tx():
        ctx.store.put(DEFERRED, dict(body))
    if _own_sync(ctx) is True:
        with ctx.store.tx():
            ctx.store.put(DEFERRED, None)
        return None
    return Failure("host", "old_plumbing")


def retry_deferred(ctx: Ctx, on: bool | None) -> Outcome | None:
    """Отложенный канон: помощник обновился — применить; VPN-транзит выключили — отложенное теряет смысл (иначе
    перевыставление без конца); повторять нечего — `None`. `on` — режим VPN-транзита шага после такта (`None` — не
    узнать: ничего не трогаем)."""
    raw = ctx.store.obj(DEFERRED)
    if not raw:
        return None
    if on is None:
        return None
    if not on:
        with ctx.store.tx():
            ctx.store.put(DEFERRED, None)
        return None
    helper = _own_sync(ctx)
    if helper is None:
        return None                                # не узнать — не «старого образца»: без перевыставления
    if not helper:
        try:
            ctx.gwhost.reassert("own_lists", True)
        except (HostRefused, ApiError) as e:
            log.warning("свои списки: обвязка не перевыставлена: %s", e)
        if _own_sync(ctx) is not True:
            return None
    with ctx.store.tx():
        ctx.store.put(DEFERRED, None)
    if not raw.get("gen"):
        return None
    got = apply(ctx, cast(Body, raw), on)         # записан из тела слова: дерево JSON
    return None if got.skipped else got


def answer(ctx: Ctx, got: Outcome) -> None:
    """Итог канона серверу: пропущен по правилам сверки — свои правки; иначе `own_ack` и догрузка адресов."""
    if got.skipped:
        edits.push(ctx)
        return
    ack: dict[str, Json] = {"hash": got.hash, "ok": got.ok, "n": got.n}
    if got.failure is not None:
        f = got.failure
        ack["why"] = pack_reason("own", Reason(_WIRE[f.why], k=f.broken or (f.why if f.why == "no_files" else ""),
                                                d=f.detail))
    try:
        ctx.channel.send("own_ack", ack)
    except ApiError as e:
        log.warning("свои списки: ответ на канон не ушёл: %s", e)
    ctx.fill_later(got.fill)


__all__ = ["Failure", "Outcome", "answer", "apply", "refused", "retry_deferred"]
