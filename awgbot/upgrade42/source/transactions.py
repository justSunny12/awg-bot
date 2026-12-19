"""transactions.py — незаконченные ходы 4.2.0: что найдено и на какой стадии. Можно ли с ними начинать перенос — не здесь.

Стадию называет код 4.2.0: `active` — ход идёт, `done` — кончился, а запись о нём осталась; `unknown` — запись есть, но
понять её нельзя. Незнакомая стадия «законченной» не считается никогда: довести ход после переноса будет некому.
"""
from __future__ import annotations

import json
from typing import Final, Literal, NamedTuple

from ..catalog import Role
from .db import Base
from .files import Json, Tree
from .state import Key, State

Code = Literal["moving", "pair", "update", "restore", "join", "rekey", "generation", "uplink", "cfgtxn"]
Stage = Literal["active", "done", "unknown"]
Stages = tuple[tuple[str, ...], tuple[str, ...]]
DATA: Final = "/var/lib/awg-bot"
GW: Final = "/etc/awg-gw"

_UPDATE_MARKS: Final = ("update-running", "update-guard", "update-hold")
_RESTORE_MARKS: Final = (".restore-new", ".restore-old", "restore-pending.tgz.enc", "restore-pending.plan.json",
                         ".restore-prune")
# запись → (стадии, на которых ход идёт; стадии, на которых он кончился)
_RUN: Final = (("running", "rolling_back"), ("done", "rolled_back", "rollback_failed"))
_OUT: Final = (("leaving", "away", "returning"), ("home",))
_IN: Final = (("taking", "serving", "releasing"), ("idle", "relay"))
_SLOT_REKEY: Final = (("staged", "asked", "switched"), ("declined",))
_GW_UPDATE: Final = (("checking", "accepted", "applying", "reverting"),
                     ("done", "failed", "rolled_back", "refused", "reverted", "revert_failed"))
_GW_REKEY: Final = (("asked", "ready", "switched", "back"), ("declined",))
_GW_JOIN: Final = (("pairing", "accepted", "linked"), ("done", "refused"))

# у этих ходов файл и есть ход: кончился — файла нет
_GW_MARKS: Final[tuple[tuple[Code, str], ...]] = (("uplink", "uplink.txn"), ("cfgtxn", "link.next"))
_GW_RECORDS: Final[tuple[tuple[Code, str, Stages], ...]] = (
    ("rekey", "link.txn", _GW_REKEY), ("join", "join.json", _GW_JOIN))

class Move(NamedTuple):
    """Запись о ходе: `where` — ключ состояния, таблица или путь, `state` — стадия словом 4.2.0 (пусто — не названа)."""
    code: Code
    where: str
    stage: Stage
    state: str = ""


def _judge(code: Code, where: str, body: Json, stages: Stages) -> Move:
    state = body.get("state") if isinstance(body, dict) else None
    if not isinstance(state, str) or not state:
        return Move(code, where, "unknown")
    return Move(code, where, "active" if state in stages[0] else "done" if state in stages[1] else "unknown", state)


def _body(key: Key) -> Json:
    try:
        found: Json = json.loads(key.value)
    except (ValueError, RecursionError):
        return None
    return found


def _marks(tree: Tree, code: Code, names: tuple[str, ...]) -> list[Move]:
    have = tree.names(DATA) or {}
    return [Move(code, f"{DATA}/{name}", "active") for name in names if name in have]


def _pair(state: State, base: Base) -> list[Move]:
    """Пара резерва и переезд пользователей: ход ведёт только пара, без её строки записи о нём мертвы."""
    if not list(base.rows("reserve_peer", ("id",))):
        return []
    out = [Move("pair", "reserve_peer", "active")]
    for form, stages, idle in (("rsv_out", _OUT, "home"), ("rsv_in", _IN, "idle")):
        for key in state.of(form):
            body = _body(key)
            if isinstance(body, dict) and not body.get("state"):
                out.append(Move("moving", key.name, "done", idle))              # стадии нет — 4.2.0 читает исходную
            else:
                out.append(_judge("moving", key.name, body, stages))
    return out


def _join(key: Key) -> Move:
    """Подключение шлюза: запись с номером живая на любой стадии, в том числе «закрывается»."""
    body = _body(key)
    if not isinstance(body, dict):
        return Move("join", key.name, "unknown")
    return Move("join", key.name, "active" if body.get("id") else "done", str(body.get("state") or ""))


def _server(state: State, base: Base, tree: Tree) -> list[Move]:
    out = _pair(state, base) + _marks(tree, "update", _UPDATE_MARKS) + _marks(tree, "restore", _RESTORE_MARKS)
    out += [_judge("update", k.name, _body(k), _RUN) for k in state.of("fleet_target")]
    out += [_join(k) for k in state.of("gw_join_<N>")]
    out += [_judge("rekey", k.name, _body(k), _SLOT_REKEY) for k in state.of("gwlink_rekey_<N>")]
    out += [Move("rekey", k.name, "active") for k in state.of("gwlink_rekey_cancel_<N>")]
    out += [Move("generation", k.name, "active" if k.value == "running" else "unknown", k.value)
            for k in state.of("migration_state")]
    return out


def _gateway(state: State, tree: Tree) -> list[Move]:
    out = _marks(tree, "update", _UPDATE_MARKS)
    out += [_judge("update", k.name, _body(k), _GW_UPDATE) for k in state.of("gw_upd")]
    have = tree.names(GW) or {}
    out += [Move(code, f"{GW}/{name}", "active") for code, name in _GW_MARKS if name in have]
    for code, name, stages in _GW_RECORDS:
        if name in have:
            out.append(_judge(code, f"{GW}/{name}", tree.json(f"{GW}/{name}"), stages))
    return out


def read(role: Role, state: State, base: Base, tree: Tree) -> tuple[Move, ...]:
    """Все найденные записи о ходах роли. Файл хода, который не читается, — `SourceError`, а не «хода нет»."""
    return tuple(_server(state, base, tree) if role == "server" else _gateway(state, tree))
