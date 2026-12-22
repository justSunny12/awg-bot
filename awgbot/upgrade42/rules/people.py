"""people.py — люди и их устройства: участники, привязки, администратор, коды, профили, устройства.

У 4.2.0 человек — это `clients.tg_id`; у 5.0.0 — участник с привязками, а профиль на него ссылается. Администратор
4.2.0 — номер в окружении установки, у 5.0.0 — роль участника: её получает только он. Второй администратор пары
(`reserve_peer.peer_admin_id`) прав здесь не получает — пары в 5.0.0 нет.

Коды лежат отпечатками: выданные ссылки работают дальше. Живой код — только у того, что ещё ждёт: 4.2.0 оставляет
прежний код и в строке принятого профиля.
"""
from __future__ import annotations

from hashlib import sha256
from typing import Final, NamedTuple

from ..move.rows import Rows, Value
from ..source.db import Base, Row
from .base import number

BY: Final = "system:upgrade42"                             # кто выпустил код, по словам базы: сам выпустивший неизвестен

_CLIENTS: Final = ("id", "name", "device_limit", "activation_status", "is_service", "created_at", "kind")
_DEVICES: Final = ("id", "client_id", "name", "private_key", "public_key", "preshared_key", "address", "iface",
                   "is_gateway", "twin_of", "created_at", "holder_client_id")


class Owner(NamedTuple):
    """Чья установка, из её окружения: номер администратора и номер бота (часть токена до двоеточия)."""
    admin: int
    bot: str


class People(NamedTuple):
    """`rows` — в порядке ссылок между таблицами. `admin_had_profile` — администратор нашёлся среди профилей;
    `same_code` — сколько кодов не перенесено, потому что такой же уже занят другой целью."""
    rows: tuple[Rows, ...]
    admin_had_profile: bool
    same_code: int


def _codes(clients: list[Row], friends: list[Row], at: str) -> tuple[list[tuple[Value, ...]], int]:
    """Живые коды: сначала профилей, затем держателей, внутри — по номеру цели (таким порядком строки и читаются)."""
    live = [("profile", c["id"], c["invite_code"]) for c in clients if c["activation_status"] == "pending"]
    live += [("holder", f["device_id"], f["friend_code"]) for f in friends if f["friend_status"] == "pending"]
    out: dict[str, tuple[Value, ...]] = {}
    same = 0
    for purpose, goal, code in live:
        if code is None or code == "":
            continue
        print_ = sha256(str(code).encode()).hexdigest()
        if print_ in out:
            same += 1
        else:
            out[print_] = (print_, purpose, goal, "", None, BY, at)
    return list(out.values()), same


def _devices(base: Base, services: set[Value]) -> list[tuple[Value, ...]]:
    slots = {g["device_id"] for g in base.rows("gateways", ("device_id",))}
    out: list[tuple[Value, ...]] = []
    for d in base.rows("devices", tuple(c for c in _DEVICES if c != "is_gateway")):      # у 4.2.0 она всегда пуста
        d["is_gateway"] = int(d["id"] in slots or (d["twin_of"] is not None and d["twin_of"] in slots))
        if d["client_id"] in services and d["private_key"] is None and d["name"] == f"Неизвестный пир {d['address']!s}":
            d["name"] = ""                                   # имя пиру вне базы дала 4.2.0: в 5.0.0 эти слова говорит показ
        out.append(tuple(d[c] for c in _DEVICES))
    return out


def people(base: Base, owner: Owner, at: str) -> People:
    """Строки людей и устройств; `at` — момент переноса строкой хранения."""
    last = base.sequences()
    clients = list(base.rows("clients", (*_CLIENTS, "tg_id", "invite_code", "tg_name", "tg_username")))
    who: dict[int, int] = {}                                  # номер Telegram → участник
    participants: list[tuple[Value, ...]] = []
    bindings: list[tuple[Value, ...]] = []
    profiles: list[tuple[Value, ...]] = []

    def person(tg: int, label: Value, handle: Value, talked: bool, since: Value) -> int:
        pid = who[tg] = len(who) + 1
        participants.append((pid, "", since))
        bindings.append((pid, "telegram", str(tg), label or "", handle or "",
                         f"telegram:{owner.bot}" if talked else None, since))
        return pid

    for c in clients:
        pid = None
        if c["tg_id"] is not None:
            tg = number("clients", c, "tg_id")
            pid = person(tg, c["tg_name"], c["tg_username"], c["activation_status"] == "active" or tg == owner.admin,
                         c["created_at"])
        profiles.append((*(c[k] for k in _CLIENTS), pid))
    had = owner.admin in who
    root = who[owner.admin] if had else person(owner.admin, "", "", True, at)
    bindings.append((root, "cli", "root", "", "", None, at))
    codes, same = _codes(clients, list(base.rows("device_friend", ("device_id", "friend_code", "friend_status"))), at)
    services = {c["id"] for c in clients if c["is_service"] == 1}
    return People((
        Rows("participants", ("id", "name", "created_at"), participants),
        Rows("clients", (*_CLIENTS, "participant_id"), profiles, last.get("clients", 0)),
        Rows("devices", _DEVICES, _devices(base, services), last.get("devices", 0)),
        Rows("identities", ("participant_id", "provider", "subject", "label", "handle", "seen_by", "created_at"),
             bindings),
        Rows("participant_roles", ("participant_id", "role"), [(root, "admin")]),
        Rows("claims", ("code_sha256", "purpose", "target_id", "mode", "expires_at", "created_by", "created_at"), codes),
    ), had, same)
