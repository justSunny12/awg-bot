"""canon.py — свои списки, общие для всех шлюзов: канон, слияние правок шлюзов, раздача канона, чтение слотом.

Канон — `gwlink_own_lists` = `{gen, ver, items: {домен: [вид, слот, момент]}}`. Поколение случайное при создании и с
этого момента постоянное: по нему шлюз отличает «тот же сервер» от переустановленного; `ver` растёт с каждой
правкой канона. Правки шлюза (`own_ev`) сливаются по правилам сервера: повтор того же `run` с `n` не больше
сохранённого пропускается (повтор после оборванной сессии), новый `run` — новый счёт; «убрать» снимает домен; при
первом слиянии («init») «напрямую» сильнее; доменов в каноне — не больше потолка; домен сервера и его поддомены
отвергаются. Что из последнего пакета слота отвергнуто — `gwlink_own_rej_N`, докуда разобрано — `gwlink_own_upto_N`.

Канон уходит слоту с VPN-транзитом (`own_set`: канон целиком, `upto` его правок, отвергнутое), если отпечаток (свой
у каждого слота — в нём `upto`) не совпал ни с названным шлюзом своим, ни с ушедшим этой сессией.
"""
from __future__ import annotations

import logging
import secrets
import threading
from typing import Final, Iterable, Mapping

from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots._ports import Out
from awgbot.agent.slots.model import Delivery, OwnLists, OwnRejected, SlotId
from awgbot.agent.slots.snapshot.sess import Memory, delivery, hello_ack
from awgbot.agent.slots.store import SlotRow
from awgbot.agent.wire.gwchan import ownlists
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.ownlists import RejectWhy

log = logging.getLogger("awgbot.agent.slots")

# слияние своих списков: два слота — два потока; создание канона — внутри
_LOCK: Final = threading.RLock()
_REJ: Final[Mapping[str, RejectWhy]] = {"not_domain": "not_domain", "server_host": "server_host", "limit": "limit"}


def stored(ctx: Ctx) -> dict[str, Json]:
    """Канон как лежит (не создаёт)."""
    got = ctx.store.state.obj("gwlink_own_lists")
    if not isinstance(got.get("items"), dict):
        got["items"] = {}
    return got


def ensure(ctx: Ctx) -> dict[str, Json]:
    """Канон; нет — создаётся с новым поколением (под замком слияния: два потока не создадут два)."""
    got = stored(ctx)
    if got.get("gen"):
        return got
    with _LOCK, ctx.store.tx(immediate=True):
        got = stored(ctx)
        if not got.get("gen"):
            got = {"gen": secrets.token_hex(4), "ver": 0, "items": {}}
            ctx.store.state.put_json("gwlink_own_lists", got)
    return got


def upto(ctx: Ctx, slot: int) -> tuple[str, int]:
    raw = (ctx.store.state.text("gwlink_own_upto", int(slot)) or "").split()
    return (raw[0], int(raw[1])) if len(raw) == 2 and raw[1].isdigit() else ("", 0)


def _denied(d: str, deny: Iterable[str]) -> bool:
    for host in deny:
        h = ownlists.norm_domain(host)
        if h and (d == h or d.endswith("." + h)):
            return True
    return False


def merge(canon: Mapping[str, Json], slot: int, run: str, events: Iterable[Json], up: tuple[str, int], now: str,
          deny: Iterable[str] = ()) -> tuple[dict[str, Json], tuple[str, int], list[list[str]], bool]:
    """Слияние правок слота в канон: (канон, докуда разобрано, отвергнутые `[домен, причина]`, изменился ли)."""
    out = dict(canon)
    raw_items = out.get("items")
    items: dict[str, Json] = dict(raw_items) if isinstance(raw_items, dict) else {}
    ver_raw = out.get("ver")
    ver = ver_raw if isinstance(ver_raw, int) and not isinstance(ver_raw, bool) else 0
    run = str(run or "")[:32]
    up_run, up_n = up
    changed = False
    rejected: list[list[str]] = []
    denied = list(deny)
    for ev in list(events)[:ownlists.MAX_EVENTS]:
        if not isinstance(ev, list) or len(ev) < 3 or isinstance(ev[0], bool) or not isinstance(ev[0], int):
            continue
        n = ev[0]
        if run == up_run and n <= up_n:
            continue                                      # повтор после оборванной сессии
        up_n = max(n, up_n if run == up_run else 0)
        up_run = run
        d, kind = ownlists.norm_domain(ev[1]), str(ev[2] or "").strip().lower()
        init = len(ev) > 3 and ev[3] is True
        if not ownlists.valid_domain(d) or kind not in (*ownlists.KINDS, ownlists.DEL):
            rejected.append([str(ev[1])[:64], "not_domain"])
            continue
        if _denied(d, denied):
            rejected.append([d, "server_host"])
            continue
        cur = items.get(d)
        cur_kind = cur[0] if isinstance(cur, list) and cur else None
        if kind == ownlists.DEL:
            if cur is not None:
                del items[d]
                changed = True
            continue
        if init and cur_kind == "ru":
            continue                                      # первое слияние: «напрямую» сильнее
        if cur is None and len(items) >= ownlists.MAX_DOMAINS:
            rejected.append([d, "limit"])
            continue
        if cur_kind != kind:
            items[d] = [kind, int(slot), str(now)]
            changed = True
    if changed:
        ver += 1
    out.update({"items": items, "ver": ver})
    return out, (up_run, up_n), rejected[:ownlists.REJ_KEEP], changed


def take(ctx: Ctx, slot: int, run: str, events: Iterable[Json]) -> bool:
    """Правки слота → канон: под замком и одной транзакцией (два слота разбираются в разных потоках). Ответ —
    канон изменился."""
    deny = [d for d in (str(ctx.configs.server_host() or ""),) if d]
    ensure(ctx)
    with _LOCK, ctx.store.tx(immediate=True):
        if ctx.store.rows.get(int(slot)) is None:
            return False
        now, got_upto, rejected, changed = merge(stored(ctx), slot, run, events, upto(ctx, slot),
                                                 str(ctx.clock.moment()), deny)
        ctx.store.state.put("gwlink_own_upto", f"{got_upto[0]} {got_upto[1]}" if got_upto[0] or got_upto[1] else "",
                            int(slot))
        rej: list[Json] = [list(r) for r in rejected]
        ctx.store.state.put_json("gwlink_own_rej", rej, int(slot))
        if changed:
            ctx.store.state.put_json("gwlink_own_lists", now)
    if changed:
        items = now.get("items")
        log.info("slots: слот %s изменил свои списки (ver %s, доменов %s)", slot, now.get("ver"),
                 len(items) if isinstance(items, dict) else 0)
    if rejected:
        log.info("slots: слот %s — отвергнуто правок своих списков: %s", slot, len(rejected))
    return changed


def body(ctx: Ctx, slot: int, canon: Mapping[str, Json]) -> tuple[str, dict[str, Json]]:
    """(отпечаток для слота, тело `own_set`): канон целиком, `upto` его правок, отвергнутое из последнего пакета."""
    items = ownlists.canon_items(canon)
    at = upto(ctx, slot)
    gen = str(canon.get("gen") or "")
    ver_raw = canon.get("ver")
    ver = ver_raw if isinstance(ver_raw, int) and not isinstance(ver_raw, bool) else 0
    digest = ownlists.digest(gen, ver, items, at)
    rej = ctx.store.state.arr("gwlink_own_rej", int(slot))
    return digest, {"hash": digest, "gen": gen, "ver": ver, "items": [[d, k] for d, k in sorted(items.items())],
                    "upto": [at[0], at[1]], "rej": rej}


def deliver(ctx: Ctx, mem: Memory, row: SlotRow) -> list[Out]:
    """Канон слоту с VPN-транзитом на связи — если его отпечаток не совпал ни с названным шлюзом, ни с ушедшим."""
    s = mem.get(row.id)
    if s is None or not row.lan_mode:
        return []
    digest, out = body(ctx, row.id, ensure(ctx))
    with mem.lock:
        if digest == s.own_have:
            have = True
        elif digest == s.own_sent:
            return []
        else:
            have = False
            s.own_sent = digest                            # отметка ДО отправки
    if have:
        hello_ack(ctx, "gwlink_own_ack", "own", row.id, digest)   # у шлюза уже этот канон — подтверждение
        return []
    items = out.get("items")
    log.info("slots: слоту %s уходят свои списки (%s)", row.id, len(items) if isinstance(items, list) else 0)
    return [("own_set", out)]


def read(ctx: Ctx, mem: Memory, row: SlotRow) -> OwnLists:
    """Свои списки глазами слота; VPN-транзит у слота выключен — канон не считается."""
    slot = SlotId(row.id)
    if not row.lan_mode:
        return OwnLists(slot=slot, vpn=0, ru=0, delivery=Delivery(state="none", why=None, at=None), rejected=[])
    canon = stored(ctx)
    digest, _out = body(ctx, row.id, canon)
    vpn, ru = ownlists.counts(ownlists.canon_items(canon))
    s = mem.get(row.id)
    rej: list[OwnRejected] = []
    for r in ctx.store.state.arr("gwlink_own_rej", row.id):
        if isinstance(r, list) and len(r) == 2 and isinstance(r[0], str):
            why = _REJ.get(r[1], "unknown") if isinstance(r[1], str) else "unknown"
            rej.append(OwnRejected(domain=r[0][:ownlists.MAX_DOMAIN_LEN], why=why))
    return OwnLists(slot=slot, vpn=vpn, ru=ru, rejected=rej,
                    delivery=delivery(ctx, "gwlink_own_ack", "own", row.id, digest,
                                      sent=s is not None and s.own_sent == digest))


__all__ = ["body", "deliver", "ensure", "merge", "read", "stored", "take", "upto"]
