"""push.py — что канал шлёт серверу сам: снимок (целиком или дельтой) и слова, которые обязаны дойти.

Снимок. Канал помнит последний снимок от монитора и отправленный в этой сессии. Первый в сессии — целиком (`snap`,
`rev` = 1), дальше — дельтой (`delta`, `rev` растёт на единицу); дельта пуста — не уходит ничего,
кроме одного случая: часы шлюза перевели. Снимки ставятся по
одному под замком `Live.snap_lock` (его берёт вызывающий): два снимка вперемешку завершались бы в обратном порядке, и
сервер держал бы устаревшее до следующего. Адрес `srv_ep` читается живьём для отправки: адрес из снимка
предыдущей сессии мог бы вернуть линк на прежний Endpoint.

Перевод часов. Расхождение своих часов с часами шлюза сервер меряет по моменту в конверте слова, а тихий шлюз молчит
минутами (до пробы жизни сервера): карточка всё это время называла бы прежнее расхождение. Перевод виден по стенным
часам против монотонных; с последнего отправленного снимка они разошлись на `CLOCK_S` — уходит дельта с одним `rev`,
её конверт и несёт новый момент.

Снимок не собран (поле не по словарю) — строка журнала, и только: снимок, положенный монитором, проверяется до того,
как канал его запомнит (прежний хороший остаётся), а сбой сборки в сессии (открытие, просьба сервера) не рвёт её —
иначе плохой снимок рвал бы каждую следующую сессию, и шлюз «мигал» бы, пока монитор не соберёт другой.

Слова, которые обязаны дойти. Поток отправки берёт их из базы по одному, по порядку постановки: ушло — снято;
сессия кончилась — оставшиеся ждут первых слов новой сессии.
"""
from __future__ import annotations

import logging
from typing import Final, Mapping, cast

from awgbot.agent.gw.channel import snap
from awgbot.agent.gw.channel._ctx import Ctx
from awgbot.agent.gw.channel.session import Sess
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import kinds
from awgbot.agent.wire.gwchan.kinds import Json, Kind
from awgbot.common import srvaddr
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.gw.channel")

CLOCK_S: Final = 10                     # с — часы перевели на столько и больше: серверу об этом — дельтой


def gateway_kind(text: str) -> Kind | None:
    """Вид слова стороны шлюза по имени; не из словаря или вид сервера — `None`."""
    if text not in kinds.WORDS:
        return None
    kind = cast(Kind, text)
    return kind if kinds.WORDS[kind].side == "gateway" else None


def server_endpoint(ctx: Ctx) -> str:
    """Адрес пира из ядра при свежем рукопожатии. Службу хоста спрашиваем вне `Live.lock`."""
    try:
        peer = ctx.host.link_peer()
    except (HostRefused, ApiError):
        return ""
    if peer is None or not peer.addr or not peer.port or not peer.handshake:
        return ""
    epoch = int(ctx.clock.parse(peer.handshake).timestamp())
    return srvaddr.fresh_host(f"{peer.addr}:{peer.port}", epoch, ctx.now())


def snapshot(ctx: Ctx, sess: Sess, *, full: bool, endpoint: str) -> bool:
    """Снимок сессии (вызывающий держит `snap_lock`). Ответ — поставлено ли что-то к отправке."""
    live = ctx.live
    cur = live.snap
    if cur is None or sess.joining:
        return False
    if endpoint:
        cur = {**cur, "srv_ep": endpoint}
    clock = ctx.now() - ctx.monotonic()                   # меняет только перевод часов
    if full or live.snap_sent is None:
        if not sess.put("snap", kinds.build("snap", {**cur, "rev": 1})):
            return False
        live.rev, live.snap_sent, live.snap_clock = 1, cur, clock
        return True
    patch = snap.delta(live.snap_sent, cur)
    if not patch and abs(clock - live.snap_clock) < CLOCK_S:
        return False
    if not sess.put("delta", kinds.build("delta", {**patch, "rev": live.rev + 1})):
        return False
    live.rev, live.snap_sent, live.snap_clock = live.rev + 1, cur, clock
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


def guarded(ctx: Ctx, sess: Sess, *, full: bool, endpoint: str) -> bool:
    """`snapshot` в местах сессии (открытие, просьба сервера): сбой сборки — строка журнала, сессия живёт без
    снимка (как часть, упавшая на открытии)."""
    try:
        return snapshot(ctx, sess, full=full, endpoint=endpoint)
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


__all__ = ["CLOCK_S", "flush", "gateway_kind", "guarded", "server_endpoint", "snapshot", "unfit", "why"]
