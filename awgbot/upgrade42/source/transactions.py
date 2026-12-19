"""transactions.py — незаконченные ходы 4.2.0: что найдено и на какой стадии. Можно ли с ними начинать перенос — не здесь.

Стадию называет код 4.2.0: `active` — ход идёт, `done` — кончился, а запись о нём осталась; `unknown` — запись есть, но
понять её нельзя. Незнакомая стадия «законченной» не считается никогда: довести ход после переноса будет некому.

`slot_update` — обновление одного шлюза, которое сервер не довёл; от `update`, хода на этом хосте, отличается тем, что
ждёт чужой стороны: шлюз может молчать сколько угодно.
"""
from __future__ import annotations

import json
import re
from typing import Final, Literal, NamedTuple

from ..catalog import Role
from .db import Base
from .files import Json, Tree
from .state import Key, State

Code = Literal["moving", "pair", "update", "slot_update", "restore", "join", "rekey", "generation", "uplink",
               "cfgtxn"]
Stage = Literal["active", "done", "unknown"]
Stages = tuple[tuple[str, ...], tuple[str, ...]]
DATA: Final = "/var/lib/awg-bot"
GW: Final = "/etc/awg-gw"

RUNNING: Final = "update-running"                           # номер процесса под замком установки
_UPDATE_MARKS: Final = ("update-guard", "update-hold")
# восстановление: приготовленная ботом копия и план; метка отката; хвосты файлов, чью замену оборвали
_RESTORE_MARKS: Final = (f"{DATA}/.restore-prune", f"{DATA}/backups/restore-pending.tgz.enc",
                         f"{DATA}/backups/restore-pending.plan.json")
_SWAPPED: Final = (".restore-new", ".restore-old")
_WORD: Final = re.compile(r"[a-z_]{1,32}")
# запись → (стадии, на которых ход идёт; стадии, на которых он кончился)
_RUN: Final = (("running", "rolling_back"), ("done", "rolled_back", "rollback_failed", ""))      # пусто — ход закрыт
_SLOT_UPDATE: Final = (("queued", "sent", "accepted", "reverting", "lost"),
                       ("done", "failed", "rolled_back", "refused", "reverted", "revert_failed"))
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
    """Запись о ходе: `where` — ключ состояния, таблица или путь, `state` — стадия словом 4.2.0 (пусто — не названа или
    не слово: чужого текста из данных здесь не бывает)."""
    code: Code
    where: str
    stage: Stage
    state: str = ""


def _judge(code: Code, where: str, body: Json, stages: Stages) -> Move:
    state = body.get("state") if isinstance(body, dict) else None
    if not isinstance(state, str):
        return Move(code, where, "unknown")
    return Move(code, where, "active" if state in stages[0] else "done" if state in stages[1] else "unknown",
                _word(state))


def _word(state: Json) -> str:
    return state if isinstance(state, str) and _WORD.fullmatch(state) else ""


def _body(key: Key) -> Json:
    try:
        found: Json = json.loads(key.value)
    except (ValueError, RecursionError):
        return None
    return found


def _update(tree: Tree) -> list[Move]:
    """Обновление на этом хосте. `update-running` остаётся и после хода: он значит «идёт», пока его процесс жив."""
    have = tree.names(DATA) or {}
    out = [Move("update", f"{DATA}/{name}", "active") for name in _UPDATE_MARKS if name in have]
    if RUNNING in have:
        pid = ((tree.text(f"{DATA}/{RUNNING}") or "").split() or [""])[0]
        alive = pid.isascii() and pid.isdecimal() and int(pid) > 1 and tree.is_dir(f"/proc/{int(pid)}")
        out.append(Move("update", f"{DATA}/{RUNNING}", "active" if alive else "done"))
    return out


def _restore(tree: Tree, awg_dir: str) -> list[Move]:
    """Восстановление идёт или оборвано посреди замены файлов: тогда рядом с целями лежат прежние или новые."""
    found = [path for path in _RESTORE_MARKS
             if path.rpartition("/")[2] in (tree.names(path.rpartition("/")[0]) or {})]
    found += [f"{where}/{name}" for where in (DATA, "/etc/awg-bot", "/etc/awg-bot/conf", awg_dir, "/root")
              for name in tree.names(where) or {}
              if name.endswith(_SWAPPED) and (where != "/root" or name.startswith("gw-"))]
    return [Move("restore", path, "active") for path in found]


def _slot_update(key: Key) -> Move:
    """Шаг шлюза в наборе: не кончен и тогда, когда стадия последняя, а шлюз держит прежнее или слово ему не ушло."""
    body = _body(key)
    move = _judge("slot_update", key.name, body, _SLOT_UPDATE)
    held = isinstance(body, dict) and (body.get("hold") or body.get("pending"))
    return move._replace(stage="active") if held else move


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
    return Move("join", key.name, "active" if body.get("id") else "done", _word(body.get("state")))


def _server(state: State, base: Base, tree: Tree, awg_dir: str) -> list[Move]:
    out = _pair(state, base) + _update(tree) + _restore(tree, awg_dir)
    out += [_judge("update", k.name, _body(k), _RUN) for k in state.of("fleet_target")]
    out += [_slot_update(k) for k in state.of("gwupd_<N>")]
    out += [_join(k) for k in state.of("gw_join_<N>")]
    out += [_judge("rekey", k.name, _body(k), _SLOT_REKEY) for k in state.of("gwlink_rekey_<N>")]
    out += [Move("rekey", k.name, "active") for k in state.of("gwlink_rekey_cancel_<N>")]
    out += [Move("generation", k.name, "active" if k.value == "running" else "unknown", _word(k.value))
            for k in state.of("migration_state")]
    return out


def _gateway(state: State, tree: Tree) -> list[Move]:
    out = _update(tree)
    out += [_judge("update", k.name, _body(k), _GW_UPDATE) for k in state.of("gw_upd")]
    have = tree.names(GW) or {}
    out += [Move(code, f"{GW}/{name}", "active") for code, name in _GW_MARKS if name in have]
    for code, name, stages in _GW_RECORDS:
        if name in have:
            out.append(_judge(code, f"{GW}/{name}", tree.json(f"{GW}/{name}"), stages))
    return out


def read(role: Role, state: State, base: Base, tree: Tree, awg_dir: str) -> tuple[Move, ...]:
    """Все найденные записи о ходах роли; `awg_dir` — каталог конфигов AWG. Файл хода, который не читается, —
    `SourceError`, а не «хода нет»."""
    return tuple(_server(state, base, tree, awg_dir) if role == "server" else _gateway(state, tree))
