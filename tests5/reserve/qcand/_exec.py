"""_exec.py — помощники тестов исполнения открытия у стороны кандидата над стендом `_side.py`: слово шлюза с точкой
ключа кворума, сторона с решением в стадии сбора точек, чтения журнала стенда о входе процесса."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

import pytest

from awgbot.agent.reserve.pair.keys.model import GATEWAY_X0, M_LEN
from awgbot.agent.wire.quorum.words import QShare, QTakeOk
from tests5.reserve.qcand._facts import keys, qf
from tests5.reserve.qcand._make import NOW, taken
from tests5.reserve.qcand._side import LOGGER, Rig, make

GEN = 3
INPUT, DROP, EVENT = "open_input", "open_drop", "event"
SHARE, READY = "gw:qshare", "take:input"


def y_of(slot: int, tag: int = 0xe0) -> str:
    """Заглушка точки шлюза нужной длины: у слота — своя; `tag` — другая точка того же слота."""
    return (bytes([(tag + slot) % 256]) * M_LEN).hex()


def share(slot: int, **kw: Any) -> QShare:
    """Слово `qshare` шлюза основы `slot` её линии: номер точки — по слоту, поколение и отпечаток — ключей стенда."""
    fields: dict[str, Any] = {"l": "a", "q_gen": GEN, "x": slot + GATEWAY_X0, "y": y_of(slot), "qf": qf(GEN)}
    fields.update(kw)
    return QShare(**fields)


def collecting(tmp_path: Path, *, thr: int = 2, own: bool = False, stage: str = "points", **data: Any) -> Rig:
    """Решение в названной стадии и ключи её линии с порогом `thr`; `own` — свой взгляд «не вижу»: своя точка идёт
    в счёт."""
    rig = make(tmp_path, data=taken(stage, own_uns=own, **data))
    rig.keys = keys(NOW, poly=GEN, thr=thr)
    rig.voter.view = "uns" if own else "see"
    return rig


def stage_of(rig: Rig) -> str | None:
    t = rig.data().taking
    return None if t is None else str(t.stage)


def reached(tmp_path: Path, *, thr: int = 3, early: Callable[[Rig], None] | None = None) -> Rig:
    """Решение дошло до сбора точек своим ходом: его ведёт машина, и сверка такта его не снимает. Её лидер не на
    связи — просить некого; свой взгляд — «не вижу»: своя точка идёт в счёт. `early` зовётся, пока решение ждёт
    подтверждений."""
    rig = make(tmp_path)
    rig.keys = keys(NOW, poly=GEN, thr=thr)
    rig.alive = False
    rig.decide()
    if early is not None:
        early(rig)
    t = rig.data().taking
    assert t is not None
    for slot in (1, 2):
        if stage_of(rig) == "confirm":
            rig.side.guest_word(slot, QTakeOk(l="a", e=t.e, n=t.n))
    assert stage_of(rig) == "points", rig.rules()
    return rig


def inputs(rig: Rig) -> list[tuple[Any, ...]]:
    return [x for x in rig.log if x[0] == INPUT]


def drops(rig: Rig) -> list[str]:
    return [str(x[1]) for x in rig.log if x[0] == DROP]


def given(rig: Rig) -> tuple[tuple[int, str], ...]:
    """Точки последнего входа процесса."""
    points: tuple[tuple[int, str], ...] = rig.inputs[-1][2].points
    return points


def bodies(rig: Rig, kind: str) -> list[Any]:
    return [e.body for e in rig.sent if e.kind == kind]


def logged(caplog: pytest.LogCaptureFixture, code: str) -> list[tuple[Any, ...]]:
    """Аргументы строк журнала с названным кодом (без самого кода)."""
    return [tuple(r.args[1:]) for r in caplog.records
            if r.name == LOGGER and isinstance(r.args, tuple) and r.args and r.args[0] == code]


__all__ = ["DROP", "EVENT", "GEN", "INPUT", "READY", "SHARE", "bodies", "collecting", "drops", "given", "inputs",
           "logged", "reached", "share", "stage_of", "y_of"]
