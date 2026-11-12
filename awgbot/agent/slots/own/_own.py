"""_own.py — свои списки, общие для всех шлюзов: канон, слияние правок, ответы, строка карточки."""
from __future__ import annotations

import json
import secrets
from typing import TYPE_CHECKING, Any, Iterable

from awgbot.agent.slots.chan import _acks
from awgbot.agent.slots.chan._ports import Gw
from awgbot.agent.slots.chan.live import _OWN_LOCK, OWN, OWN_ACK, OWN_CAP, OWN_REJ, OWN_UPTO, key, log
from awgbot.common.gwchan import gwownlists

if TYPE_CHECKING:
    from awgbot.agent.slots.chan.ops import Chan

Rec = dict[str, Any]


def hello_in(c: "Chan", slot_id: int, capable: bool) -> None:
    c.store.put(key(OWN_CAP, slot_id), "1" if capable else "0")


def canon(c: "Chan") -> Rec:
    data = c.store.json(OWN, {})
    if not data.get("gen"):
        # поколение — случайное при создании и с этого момента постоянное:
        # по нему шлюз отличает «тот же сервер» от переустановленного;
        # под той же блокировкой, что слияние, — два потока не создадут два
        with _OWN_LOCK:
            data = c.store.json(OWN, {})
            if not data.get("gen"):
                data = {"gen": secrets.token_hex(4), "ver": 0, "items": {}}
                c.store.put(OWN, json.dumps(data))
    if not isinstance(data.get("items"), dict):
        data["items"] = {}
    return data


def upto(c: "Chan", slot_id: int) -> list[Any]:
    raw = (c.store.get(key(OWN_UPTO, slot_id)) or "").split()
    return [raw[0], int(raw[1])] if len(raw) == 2 and raw[1].isdigit() else ["", 0]


def own_in(c: "Chan", slot_id: int, run: str, events: Iterable[Any]) -> bool:
    """События слота → канон (правила слияния — gwownlists.merge): под блокировкой и одной
    транзакцией — два слота разбираются в разных потоках. True — канон изменился."""
    with _OWN_LOCK, c.store.tx():
        now = canon(c)
        now, got_upto, rejected, changed = gwownlists.merge(
            now, slot_id, run, events, upto(c, slot_id),
            c.now_iso(), deny=[c.p.site.server_host()])
        c.store.put(key(OWN_UPTO, slot_id), f"{got_upto[0]} {got_upto[1]}")
        c.store.put(key(OWN_REJ, slot_id), json.dumps(rejected, ensure_ascii=False) if rejected else "")
        if changed:
            c.store.put(OWN, json.dumps(now, ensure_ascii=False))
    if changed:
        log.info("канал линка: слот %s изменил свои списки (ver %s, %s доменов)",
                 slot_id, now.get("ver"), len(now.get("items") or {}))
    if rejected:
        log.info("канал линка: слот %s — отвергнуто правок своих списков: %s", slot_id, len(rejected))
    return bool(changed)


def own_for(c: "Chan", gw: Gw) -> tuple[str, Rec]:
    """(отпечаток для слота, тело own_set): канон целиком плюс upto его
    правок и отвергнутое из последнего пакета."""
    got = canon(c)
    items = gwownlists.canon_items(got)
    at = upto(c, gw.id)
    digest = gwownlists.digest(got["gen"], got["ver"], items, at)
    rej = c.store.json(key(OWN_REJ, gw.id), [])
    return digest, {"hash": digest, "gen": got["gen"], "ver": int(got["ver"]),
                    "items": sorted([d, k] for d, k in items.items()), "upto": at, "rej": rej}


def ack_in(c: "Chan", slot_id: int, body: Rec) -> None:
    _acks.ack_put(c, OWN_ACK, slot_id, body)


def hello_ack(c: "Chan", slot_id: int, digest: str) -> None:
    _acks.hello_ack_in(c, OWN_ACK, slot_id, digest)


def ack(c: "Chan", slot_id: int) -> Rec:
    return _acks.ack_get(c, OWN_ACK, slot_id)


def card(c: "Chan", gw: Gw) -> Rec:
    """Строка карточки слота: числа канона и что с ним на шлюзе. Домены на
    экраны сервера не идут. state: applied | pending | offline | failed |
    old_agent; режим без VPN у слота выключен — off, канон не считается."""
    if not gw.lan_mode:
        return {"vpn": 0, "ru": 0, "state": "off", "error": ""}
    digest, body = own_for(c, gw)
    vpn, ru = gwownlists.counts(dict(body["items"]))
    got = ack(c, gw.id)
    cap = c.store.get(key(OWN_CAP, gw.id)) or ""
    if got and got.get("hash") == digest:
        state = "applied" if got.get("ok") else "failed"
    elif cap == "0":
        # агент не назвал own_hash в hello — синхронизацию не знает
        state = "old_agent"
    elif not c.p.hooks.session(gw.id):
        state = "offline"
    else:
        state = "pending"
    return {"vpn": vpn, "ru": ru, "state": state, "error": got.get("error") or ""}
