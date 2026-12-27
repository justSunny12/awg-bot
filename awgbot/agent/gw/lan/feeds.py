"""feeds.py — фиды локальной сети, привезённые каналом: сборка из частей, проверка, применение, ответ серверу;
«своя задача молчит, пока возит канал».

Принятое — недоверенные данные с чужой машины, поэтому: потолок размера до и после распаковки (сжатая бомба не
должна съесть память шлюза), сверка отпечатка с присланным (`wire.gwchan.link.feeds_hash`), дальше — те же
проверки помощника, что и для скачанного (формат, длина, проверка резолвера с откатом). Фиды — только данные:
помощник кладёт их в конфиги резолвера и в набор nft, ничего из них не исполняется. Помощника на диске нет — фиды не
кладутся вовсе (применять их нечем), ответ серверу — отказ службы хоста `script`, как у обновления без помощника.

Своя задача никуда не ходит, пока сессия жива и фиды из канала однажды пришли: сервер обновляет их сам и везёт,
когда они меняются; неизменные фиды — не повод идти на GitHub с локального адреса. Канал оборван — запас
`FEEDS_FRESH_S` от последнего контакта, дальше агент снова качает сам. Живая сессия — живой сервер: полуоткрытую
после жёсткой перезагрузки сервера keepalive ядра на сокете добивает за минуты.
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
import zlib
from datetime import timedelta
from typing import Final

from awgbot.agent.gw.channel.model import broken_of
from awgbot.agent.gw.lan.ctx import Ctx, Parts
from awgbot.agent.gw.lan.model import FEEDS_FRESH_S
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire import envelope
from awgbot.agent.wire.gwchan.kinds import Body, Json
from awgbot.agent.wire.gwchan.link import clean_hex, feeds_hash
from awgbot.agent.wire.gwchan.reasons import Reason, pack_reason
from awgbot.core.lan.model import ListsState
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.gw.lan")

FEED_MAX: Final = 8 * 1024 * 1024                # байт фидов до и после распаковки
NO_HELPER: Final = "script"                      # причина службы хоста «помощника нет» (`lists_refresh` без него)


def applied(ctx: Ctx) -> str:
    """Отпечаток фидов, применённых из канала; пусто — не применяли либо фида доменов на диске уже нет (выключение
    VPN-транзита его стирает, а запись о доставке остаётся). Служба хоста не ответила — по записи."""
    digest = str(ctx.store.feeds().get("hash") or "")
    return _standing(digest, _state(ctx)) if digest else ""


def _standing(digest: str, state: ListsState | None) -> str:
    return digest if state is None or state.domains else ""


def _state(ctx: Ctx) -> ListsState | None:
    """Списки со слов хоста; не узнать — `None`."""
    try:
        return ctx.host.lists_state()
    except HostRefused as e:
        log.warning("шлюз: итог списков не прочитан: %s", e)
        return None


def fresh(ctx: Ctx) -> bool:
    """Фиды возит канал — своя задача никуда не ходит. Последние привезённые не встали по временной причине
    (`missed`) — ходит: сервер то же самое за сессию второй раз не пришлёт."""
    rec = ctx.store.feeds()
    if rec.get("missed") or not applied(ctx):
        return False
    try:
        if ctx.channel.state().online:
            return True
    except ApiError as e:
        log.warning("шлюз: состояние канала не прочитано: %s", e)
    at = rec.get("at")
    if not isinstance(at, str) or not at:
        return False
    try:
        return ctx.clock.now() - ctx.clock.parse(at) < timedelta(seconds=FEEDS_FRESH_S)
    except ValueError:
        return False


def touch(ctx: Ctx, digest: str = "") -> None:
    """Канал подтвердил фиды (сервер назвал тот же отпечаток) или сессия только что закрылась — отсюда
    отсчитывается запас; подтверждение сервера — ещё и дата «обновлено»."""
    rec = ctx.store.feeds()
    have = str(rec.get("hash") or "")
    if not have or (digest and digest != have):
        return
    now = str(ctx.clock.moment())
    rec["at"] = now
    if digest:
        rec["confirmed"] = now
    with ctx.store.tx():
        ctx.store.feeds_put(rec)


def confirmed(ctx: Ctx) -> str | None:
    """Момент последнего подтверждения сервера, если фиды из канала применялись."""
    rec = ctx.store.feeds()
    got = rec.get("confirmed")
    return got if rec.get("hash") and isinstance(got, str) and got else None


def collect(ctx: Ctx, body: Body) -> str | None:
    """Сложить часть фидов; целое — когда пришли все. Части другого отпечатка или другого числа сбрасывают
    начатую сборку: сервер сменил фиды на ходу."""
    digest = clean_hex(body.get("hash"))
    i, n, z = body.get("i"), body.get("n"), body.get("z")
    if not isinstance(i, int) or not isinstance(n, int) or not isinstance(z, str):
        return None
    if not (0 < n <= envelope.MAX_CHUNKS and 0 <= i < n):
        return None
    p = ctx.parts
    if p.digest != digest or p.total != n:
        p = ctx.parts = Parts(digest=digest, total=n)
    p.got[i] = z[:envelope.CHUNK]
    if len(p.got) < n:
        return None
    whole = "".join(p.got[k] for k in range(n))
    ctx.parts = Parts()
    return whole


def apply(ctx: Ctx, digest: str, z: str) -> Reason | None:
    """Применить фиды из канала; `None` — применены (или уже стояли), иначе причина ответа серверу. Не встали из-за
    службы хоста (помощник на месте) — отметка `missed`: обновит своя задача."""
    why = _apply(ctx, digest, z)
    missed(ctx, why is not None and why.c == "host" and why.k != NO_HELPER)
    return why


def missed(ctx: Ctx, on: bool) -> None:
    """Поставить или снять отметку «привезённое не встало»; то же — без записи."""
    if bool(ctx.store.feeds().get("missed")) == on:
        return
    with ctx.store.tx():
        rec = ctx.store.feeds()
        rec.pop("missed", None)
        ctx.store.feeds_put({**rec, "missed": True} if on else rec)


def _apply(ctx: Ctx, digest: str, z: str) -> Reason | None:
    try:
        env = ctx.gwhost.env()
    except (HostRefused, ApiError) as e:
        log.warning("шлюз: строки юнита обвязки не прочитаны — фиды не применены: %s", e)
        return Reason("host", d=str(e)[:200])
    if not env.lan_mode:
        return Reason("off")
    state = _state(ctx)
    if state is not None and not state.lists_helper:     # не узнать — «есть»: решит отказ самого обновления
        # класть фиды некуда применять: ответ — тот же, что дала бы служба хоста на обновление без помощника
        log.warning("шлюз: помощника списков нет — фиды из канала не применены")
        return Reason("host", k=NO_HELPER)
    if len(z) > FEED_MAX:
        return Reason("damaged", n=FEED_MAX)
    try:
        packed = base64.b64decode(z, validate=True)
        d = zlib.decompressobj()
        raw = d.decompress(packed, FEED_MAX)
        if d.unconsumed_tail:
            return Reason("damaged", n=FEED_MAX)
        data = json.loads(raw.decode())
        domains, nets = str(data["domains"]), str(data["nets"])
    except (ValueError, KeyError, TypeError, zlib.error, binascii.Error, UnicodeDecodeError):
        return Reason("damaged")
    if feeds_hash(domains, nets) != digest:
        return Reason("damaged", k="hash")
    if digest == _standing(str(ctx.store.feeds().get("hash") or ""), state):
        now = str(ctx.clock.moment())
        rec = ctx.store.feeds()
        rec.update({"at": now, "confirmed": now})
        with ctx.store.tx():
            ctx.store.feeds_put(rec)
        return None
    with ctx.lists_lock:
        try:
            ctx.host.feed_put("domains.lst", domains.encode())
            ctx.host.feed_put("nets.lst", nets.encode())
        except HostRefused as e:
            if e.refusal.code == "failed" and e.refusal.why == "write":
                return Reason("write", k=broken_of(e.refusal.detail), d=e.refusal.detail)
            return Reason("host", k=e.refusal.code, d=e.refusal.detail)
        try:
            ran = ctx.host.lists_refresh(True)
        except HostRefused as e:
            return Reason("host", k=e.refusal.why or e.refusal.code, d=e.refusal.detail)
    if ran.end != "ok":
        return Reason("host", k=str(ran.why or ran.end), d=ran.text)
    now = str(ctx.clock.moment())
    with ctx.store.tx():
        ctx.store.feeds_put({**ctx.store.feeds(), "hash": digest, "at": now})
        ctx.store.fails_put({"n": 0})
    log.info("шлюз: фиды локальной сети из канала применены")
    return None


def ack(digest: str, why: Reason | None) -> dict[str, Json]:
    """Тело `lists_ack`."""
    out: dict[str, Json] = {"hash": digest, "ok": why is None}
    if why is not None:
        out["why"] = pack_reason("lists", why)
    return out


__all__ = ["FEED_MAX", "NO_HELPER", "ack", "applied", "apply", "collect", "confirmed", "fresh", "missed", "touch"]
