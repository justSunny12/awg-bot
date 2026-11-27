"""push.py — что канал шлёт серверу сам: снимок (целиком или дельтой) и слова, которые обязаны дойти.

Снимок. Канал помнит последний снимок от монитора и отправленный в этой сессии. Первый в сессии — целиком (`snap`,
`rev` = 1), дальше — дельтой (`delta`, `rev` растёт на единицу); дельта пуста — не уходит ничего. Снимки ставятся по
одному под замком `Live.snap_lock` (его берёт вызывающий): два снимка вперемешку завершались бы в обратном порядке, и
сервер держал бы устаревшее до следующего.

Снимок не собран (поле не по словарю) — строка журнала, и только: снимок, положенный монитором, проверяется до того,
как канал его запомнит (прежний хороший остаётся), а сбой сборки в сессии (открытие, просьба сервера) не рвёт её —
иначе плохой снимок рвал бы каждую следующую сессию, и шлюз «мигал» бы, пока монитор не соберёт другой.

Слова, которые обязаны дойти. Поток отправки берёт их из базы по одному, по порядку постановки: ушло — снято;
сессия кончилась — оставшиеся ждут первых слов новой сессии.
"""
from __future__ import annotations

import logging
from typing import Mapping, cast

from awgbot.agent.gw.channel import snap
from awgbot.agent.gw.channel._ctx import Ctx
from awgbot.agent.gw.channel.session import Sess
from awgbot.agent.wire.gwchan import kinds
from awgbot.agent.wire.gwchan.kinds import Json, Kind

log = logging.getLogger("awgbot.agent.gw.channel")


def gateway_kind(text: str) -> Kind | None:
    """Вид слова стороны шлюза по имени; не из словаря или вид сервера — `None`."""
    if text not in kinds.WORDS:
        return None
    kind = cast(Kind, text)
    return kind if kinds.WORDS[kind].side == "gateway" else None


def snapshot(ctx: Ctx, sess: Sess, *, full: bool) -> bool:
    """Снимок сессии (вызывающий держит `snap_lock`). Ответ — поставлено ли что-то к отправке."""
    live = ctx.live
    cur = live.snap
    if cur is None or sess.joining:
        return False
    if full or live.snap_sent is None:
        if not sess.put("snap", kinds.build("snap", {**cur, "rev": 1})):
            return False
        live.rev, live.snap_sent = 1, cur
        return True
    patch = snap.delta(live.snap_sent, cur)
    if not patch:
        return False
    if not sess.put("delta", kinds.build("delta", {**patch, "rev": live.rev + 1})):
        return False
    live.rev, live.snap_sent = live.rev + 1, cur
    return True


def why(e: Exception) -> str:
    """Причина отказа сборки — для строки журнала: путь поля и код (как у отказа `checked`), иначе вид исключения."""
    if isinstance(e, kinds.WordError):
        return f"{f'body.{e.field}' if e.field else 'body'} ({e.why})"
    return f"{type(e).__name__}: {e}" if str(e) else type(e).__name__


def unfit(cur: Mapping[str, Json]) -> str | None:
    """Снимок по словарю (та же сборка, что у снимка целиком): `None` — годен, иначе причина отказа."""
    try:
        kinds.build("snap", {**cur, "rev": 1})
    except Exception as e:                                # noqa: BLE001 — любой сбой сборки — снимок не годен
        return why(e)
    return None


def guarded(ctx: Ctx, sess: Sess, *, full: bool) -> bool:
    """`snapshot` в местах сессии (открытие, просьба сервера): сбой сборки — строка журнала, сессия живёт без
    снимка (как часть, упавшая на открытии)."""
    try:
        return snapshot(ctx, sess, full=full)
    except Exception as e:                                # noqa: BLE001 — сбой снимка не рвёт сессию
        log.warning("канал линка: снимок не собран: %s", why(e))
        return False


def flush(ctx: Ctx, sess: Sess) -> None:
    """Слова, которые обязаны дойти, — по одному (только поток отправки сессии)."""
    while sess.alive:
        head = ctx.store.queue_head()
        if head is None:
            return
        kind = gateway_kind(head.kind)
        if kind is None:
            ctx.store.queue_pop(head.n)            # вид, которого больше нет в словаре стороны шлюза, — прочь
            continue
        if not sess.write(kind, head.body):
            return
        ctx.store.queue_pop(head.n)


__all__ = ["flush", "gateway_kind", "guarded", "snapshot", "unfit", "why"]
