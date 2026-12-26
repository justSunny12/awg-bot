"""_rec.py — запись сопряжения слота (`gw_join_N`), память процесса живой сессии сопряжения, вид записи договором
и события хода подключения.

Запись: `{id (16 hex), kind (new | replace | same), slot, link_if, port, cidr, device (номер | "new"),
prev_device, name, version, kit, repo, issued, expires, sessions, attempts, endpoints, hosts {адрес: имя хоста},
state (waiting | connected | accepted | linked | closing), made, eph, accepted_at, linked_at, why, err_told,
carry_keep, undo {kind, prev_device, made}}`; `undo` — команда выдана поверх недоведённой (код принят, ключи не встали): что
возвращать за неё; `carry_keep` — только у `replace`: переносить ли настройки SSH-доступа из копии
прежнего устройства (верный код при `false` снимает их из блока `gwkeep_N`; поля нет — блок не трогается); `closing` — возврат линка начат (срок, отмена, код)
и не удался или ещё не сделан: такт его повторяет. Эфемерные ключи, код и ключ сопряжения в базу не пишутся — только в памяти процесса:
перезапуск сервера рвёт сессию, шлюз переподключается, новая сессия даёт новый код (заявка и команда живы).
"""
from __future__ import annotations

import ipaddress
from dataclasses import dataclass, field
from typing import Final, Mapping

from awgbot.agent.slots import _slot
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.model import (JOIN_TRIES, SLOTS_MAX, Join, JoinHost, JoinKind, JoinState,
                                      SlotId)
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto import events as ev
from awgbot.proto.types import VERSION_MAX, Addr4, Moment

JOIN_TTL: Final = 3600              # с — команда живёт час: чтобы выполнить её сейчас, а не хранить (4.2.0)
MAX_SESSIONS: Final = 10            # сессий сопряжения на заявку (4.2.0)
STALE_LINKED_S: Final = 24 * 3600   # линк на постоянных ключах, а конца сопряжения нет — запись снимается (4.2.0)
HOSTS_KEEP: Final = 4               # адресов шлюза в записи — последних столько (4.2.0)
NEW_NAME: Final = "Шлюз"            # имя устройства, которое заводит верный код нового слота: «Шлюз» / «Шлюз N»

OPEN: Final = frozenset({"waiting", "connected"})                  # код ещё не введён
PAIRING: Final = OPEN | {"accepted"}                               # сессия сопряжения возможна
OPEN_OR_CLOSING: Final = OPEN | {"closing"}
UNDONE: Final = PAIRING | OPEN_OR_CLOSING                           # линк ещё не на постоянных ключах

Rec = dict[str, Json]


@dataclass
class Mem:
    """Живая сессия сопряжения слота: номер сессии, ключ сопряжения, код, отпечаток эфемерного ключа шлюза, адрес;
    слоты, чьё закрытие сейчас ведёт операция (закрытие сессии каналом его не повторяет); слоты, чьё сопряжение
    этим процессом доведено (`installed` после `join_done` второго итога не даёт)."""
    live: dict[int, dict[str, object]] = field(default_factory=dict)
    closing: set[int] = field(default_factory=set)
    done: set[int] = field(default_factory=set)


def new_name(slot: int) -> str:
    return NEW_NAME if int(slot) == 1 else f"{NEW_NAME} {int(slot)}"


def get(ctx: Ctx, slot: int) -> Rec:
    return ctx.store.state.obj("gw_join", int(slot))


def put(ctx: Ctx, slot: int, rec: Mapping[str, Json] | None) -> None:
    ctx.store.state.put_json("gw_join", dict(rec) if rec else None, int(slot))


def all_recs(ctx: Ctx) -> list[Rec]:
    """Живые записи по всем номерам (новый слот строки ещё не имеет), по номеру."""
    out = []
    for n in range(1, SLOTS_MAX + 1):
        rec = get(ctx, n)
        if rec.get("id"):
            out.append(rec)
    return out


def num(rec: Mapping[str, Json], key: str) -> int:
    v = rec.get(key)
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


def undo(old: Mapping[str, Json]) -> dict[str, Json] | None:
    """Что возвращать, если новая команда слота не доведена, — от прежней `old`, тоже не доведённой: вид, прежнее
    устройство и устройства, заведённые её кодом. До кода прежняя слота не меняла — только её собственный долг."""
    if old.get("state") not in UNDONE:
        return None
    if not old.get("accepted_at"):
        owed = old.get("undo")
        return dict(owed) if isinstance(owed, dict) else None
    base = origin(old)
    return {"kind": base.get("kind"), "prev_device": num(base, "prev_device"), "made": list(made(old))}


def origin(rec: Mapping[str, Json]) -> Mapping[str, Json]:
    """Запись, по которой идёт возврат: первая недоведённая команда слота (`undo`) либо сама заявка."""
    got = rec.get("undo")
    return got if isinstance(got, dict) else rec


def made(rec: Mapping[str, Json]) -> tuple[int, ...]:
    """Устройства, заведённые кодами этой заявки и недоведённых до неё."""
    got = rec.get("undo")
    owed = got.get("made") if isinstance(got, dict) else None
    out = [v for v in (owed if isinstance(owed, list) else []) if isinstance(v, int) and not isinstance(v, bool)]
    own = num(rec, "made")
    return tuple(dict.fromkeys([*out, *([own] if own else [])]))


def expired(ctx: Ctx, rec: Mapping[str, Json]) -> bool:
    return ctx.clock.passed(str(rec.get("expires") or ""))


def older(ctx: Ctx, moment: Json, seconds: int) -> bool:
    try:
        return ctx.clock.now().timestamp() - ctx.clock.parse(str(moment or "")).timestamp() > seconds
    except ValueError:
        return False


def left(rec: Mapping[str, Json]) -> int:
    return max(0, min(JOIN_TRIES, JOIN_TRIES - num(rec, "attempts")))


def hosts(rec: Mapping[str, Json]) -> list[JoinHost]:
    """Адреса шлюза по порядку (последний — живой сессии) с именами хостов из приветствия."""
    raw = rec.get("hosts")
    names: Mapping[str, Json] = raw if isinstance(raw, dict) else {}
    eps = rec.get("endpoints")
    out: list[JoinHost] = []
    for a in eps if isinstance(eps, list) else []:
        try:
            addr = str(ipaddress.IPv4Address(str(a)))
        except ValueError:
            continue
        out.append(JoinHost(addr=Addr4(addr), host=str(names.get(addr) or "")[:63]))
    return out


def view(ctx: Ctx, rec: Mapping[str, Json]) -> Join | None:
    """Запись видом договора; записи нет — `None`."""
    if not rec or not rec.get("id"):
        return None
    slot = num(rec, "slot")
    kind = str(rec.get("kind") or "")
    state = str(rec.get("state") or "")
    jkind: JoinKind = "replace" if kind == "replace" else "same" if kind == "same" else "new"
    jstate: JoinState = "waiting" if state == "waiting" else "connected" if state == "connected" else \
        "accepted" if state == "accepted" else "linked" if state == "linked" else "closing"
    return Join(slot=SlotId(slot), id=str(rec["id"]), kind=jkind, state=jstate, name=str(rec.get("name") or "")[:64],
                row=ctx.store.rows.get(slot) is not None, version=str(rec.get("version") or "")[:VERSION_MAX],
                kit=bool(rec.get("kit")), expires_at=Moment(str(rec.get("expires") or "")), hosts=hosts(rec),
                left=left(rec),
                carry_keep=_carry(rec))


def _carry(rec: Mapping[str, Json]) -> bool | None:
    got = rec.get("carry_keep")
    return got if rec.get("kind") == "replace" and isinstance(got, bool) else None


# ── события ──────────────────────────────────────────────────────────────────
def ref(ctx: Ctx, rec: Mapping[str, Json]) -> dict[str, object]:
    slot = num(rec, "slot")
    row = ctx.store.rows.get(slot)
    name = _slot.device_name(ctx, row.device) if row is not None else ""
    return _slot.ref(slot, name or str(rec.get("name") or ""))


def progress(ctx: Ctx, variant: str, rec: Mapping[str, Json], **extra: object) -> None:
    """Ход подключения (живая строка сообщения подключения, ключ `join:{slot}:{join}`); в транзакции вызывающего."""
    fields: dict[str, object] = {"slot": ref(ctx, rec), "join": str(rec.get("id") or ""),
                                 "state": str(rec.get("state") or "closing")}
    got = hosts(rec)
    if got:
        fields["hosts"] = [{"addr": h.addr, "host": h.host} for h in got]
    fields.update({k: v for k, v in extra.items() if v is not None})
    ctx.events.emit(ev.evt_gateway_join_progress, variant, fields)


def failed(ctx: Ctx, variant: str, rec: Mapping[str, Json], **extra: object) -> None:
    """Подключение не доведено (срок, «не встали ключи», «нет итога», возврат не удался); без звука."""
    slot = num(rec, "slot")
    fields: dict[str, object] = {"slot": ref(ctx, rec), "removed": ctx.store.rows.get(slot) is None,
                                 "replace": rec.get("kind") in ("replace", "same")}
    fields.update({k: v for k, v in extra.items() if v not in (None, "")})
    ctx.events.emit(ev.evt_gateway_join_failed, variant, fields)


__all__ = ["HOSTS_KEEP", "JOIN_TTL", "MAX_SESSIONS", "Mem", "NEW_NAME", "OPEN", "OPEN_OR_CLOSING", "PAIRING", "Rec",
           "STALE_LINKED_S", "UNDONE", "all_recs", "expired", "failed", "get", "hosts", "left", "made", "new_name", "num", "older",
           "origin", "progress", "put", "ref", "undo", "view"]
