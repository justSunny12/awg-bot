"""people.py — V-4…V-11: люди, привязки, роль администратора, коды, устройства."""
from __future__ import annotations

from hashlib import sha256
from typing import Iterator

from ..source.db import Value
from .frame import Diff, Seen, lines, table

_PROFILE = ("id", "name", "device_limit", "activation_status", "is_service", "created_at", "kind")
_DEVICE = ("id", "client_id", "name", "private_key", "public_key", "preshared_key", "address", "iface", "twin_of",
           "created_at", "holder_client_id")


def who(s: Seen) -> Iterator[Diff]:
    """Люди сервера. Номера участников перенос выдаёт сам, поэтому сверяем не их, а чьи они — через привязки."""
    clients = s.was("clients")
    people = {str(c["tg_id"]): c for c in clients if c["tg_id"] is not None}
    admin, bot = str(s.admin), (s.site.env.get("BOT_TOKEN") or "").split(":")[0]
    bound = s.now("identities", "participant_id", "provider", "subject", "label", "handle", "seen_by", "seen_at", "created_at")
    chats = {b["participant_id"]: b["subject"] for b in bound if b["provider"] == "telegram"}

    yield from table(s, 4, "clients", _PROFILE, (tuple(c[k] for k in _PROFILE) for c in clients))
    links: list[dict[str, Value]] = [{"id": c["id"], "participant_id": chats.get(c["participant_id"])}
                                     for c in s.now("clients", "id", "participant_id")]
    yield from lines(5, "clients", ("id", "participant_id"), links,
                     ((c["id"], None if c["tg_id"] is None else str(c["tg_id"])) for c in clients))
    persons = [{"id": chats.get(p["id"]), "name": p["name"], "created_at": p["created_at"]}
               for p in s.now("participants", "id", "name", "created_at")]
    since = {tg: c["created_at"] for tg, c in people.items()}
    yield from lines(5, "participants", ("id", "name", "created_at"), persons,
                     ((tg, "", since.get(tg, s.at)) for tg in {*people, admin}))

    def seen(tg: str) -> Value:
        active = tg == admin or people[tg]["activation_status"] == "active"
        return f"telegram:{bot}" if active else None
    telegram = [b for b in bound if b["provider"] == "telegram"]
    yield from lines(6, "identities", ("subject", "label", "handle", "created_at"), telegram, (
        (tg, people[tg]["tg_name"] or "" if tg in people else "", people[tg]["tg_username"] or "" if tg in people else "",
         since.get(tg, s.at)) for tg in {*people, admin}))
    yield from lines(7, "identities", ("subject", "seen_by", "seen_at"), telegram, ((tg, seen(tg), None) for tg in {*people, admin}))
    root = next((pid for pid, tg in chats.items() if tg == admin), None)
    yield from _root(s, 8, root, [b for b in bound if b["provider"] != "telegram"])


def _root(s: Seen, point: int, root: Value, rest: list[dict[str, Value]]) -> Iterator[Diff]:
    """Терминал и роль — у одного участника, и больше ни у кого."""
    yield from lines(point, "identities", ("participant_id", "provider", "subject", "label", "handle", "seen_by", "created_at"),
                     rest, [(root, "cli", "root", "", "", None, s.at)])
    yield from table(s, point, "participant_roles", ("participant_id", "role"), [(root, "admin")])


def gateway(s: Seen) -> Iterator[Diff]:
    """V-26: у шлюза один участник — терминал хоста."""
    people = s.now("participants", "id", "name", "created_at")
    yield from lines(26, "participants", ("id", "name", "created_at"), people, [(1, "", s.at)])
    yield from _root(s, 26, 1, s.now("identities", "participant_id", "provider", "subject", "label", "handle", "seen_by", "created_at"))


def codes(s: Seen) -> Iterator[Diff]:
    """V-9: живой код — отпечатком и той же целью; повтор кода остаётся за первым, профили раньше держателей."""
    live = [("profile", c["id"], c["invite_code"]) for c in s.was("clients") if c["activation_status"] == "pending"]
    live += [("holder", d["device_id"], d["friend_code"]) for d in s.was("device_friend") if d["friend_status"] == "pending"]
    want: dict[str, tuple[Value, ...]] = {}
    for purpose, goal, code in live:
        if code not in (None, ""):
            want.setdefault(str(code), (purpose, goal, "", None, "system:upgrade42", s.at))
    yield from table(s, 9, "claims", ("code_sha256", "purpose", "target_id", "mode", "expires_at", "created_by", "created_at"),
                     ((sha256(code.encode()).hexdigest(), *rest) for code, rest in want.items()))


def devices(s: Seen) -> Iterator[Diff]:
    """V-10, V-11. Имя остаётся у всех, кроме пиров, которых сервер не заводил (служебный профиль, закрытого ключа нет)
    и которых сам назвал неизвестными."""
    service = {c["id"] for c in s.was("clients") if c["is_service"] == 1}
    was = s.was("devices")
    auto = {d["id"] for d in was if d["client_id"] in service and d["private_key"] is None
            and d["name"] == f"Неизвестный пир {d['address']!s}"}
    want = [{**d, "name": "" if d["id"] in auto else d["name"]} for d in was]
    yield from table(s, 10, "devices", _DEVICE, (tuple(d[c] for c in _DEVICE) for d in want))
    slots = {g["device_id"] for g in s.was("gateways")}
    yield from table(s, 11, "devices", ("id", "is_gateway"),
                     ((d["id"], int(bool(slots & ({d["id"], d["twin_of"]} - {None})))) for d in was))
