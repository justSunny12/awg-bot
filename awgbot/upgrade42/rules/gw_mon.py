"""gw_mon.py — серии монитора шлюза: три ключа 4.2.0 — одна запись 5.0.0.

Серии `link` у 5.0.0 нет: о молчании шлюза говорит сервер. Выход наружу 4.2.0 считала дважды — своей серией и в числе
поломок обвязки, у 5.0.0 он только своя серия. Что было поломкой обвязки на деле, известно из последнего снимка.
"""
from __future__ import annotations

from typing import Final

from ..errors import MoveError
from ..source.state import State
from .gw_state import stored
from .keys import Around, Fates, Json, Put, count, flag, obj

FORMS: Final = ("gwst_hi_<s>", "gwst_lo_<s>", "gwst_armed_<s>")
GONE: Final = "link"
_EGRESS: Final = "выход наружу"                            # имена и группы проверок — слова 4.2.0
_SOFT: Final = frozenset({"lan", "svc", "own", "rsv"})     # не поломка обвязки
_Series = dict[str, dict[str, Json]]


def _read(state: State, fates: Fates) -> _Series:
    out: _Series = {}
    for form, field, check in zip(FORMS, ("hi", "lo", "armed"), (count, count, flag)):
        for key in state.of(form):
            name = key.params["s"]
            if name == GONE:
                fates.add("left", form)
                continue
            if not check(key.value):
                raise MoveError(f"server_state.{form}", "value")
            fates.add("moved", form)
            out.setdefault(name, {"hi": 0, "lo": 0, "armed": False})[field] = \
                key.value == "1" if field == "armed" else int(key.value)
    return out


def _broken(state: State) -> set[str] | None:
    """Имена поломок обвязки по последнему снимку; `None` — снимка нет или он не читается."""
    for key in state.of("gw_status"):
        try:
            checks = obj(key.value).get("checks")
        except ValueError:
            return None
        if isinstance(checks, list):
            return {str(c.get("name")) for c in checks
                    if isinstance(c, dict) and c.get("ok") is False and c.get("group") not in _SOFT}
    return None


def series(state: State, fates: Fates) -> list[Put]:
    """Обвязка без единой своей поломки начинает счёт заново. Если человеку сказали о ней из-за выхода наружу, сказанное
    переходит к серии выхода: новой тревоги о том же не будет, а о починке он узнает."""
    found = _read(state, fates)
    plumbing, broken = found.get("plumbing"), _broken(state)
    if plumbing is not None and (broken is None or broken == {_EGRESS}):
        if broken and plumbing["armed"]:
            found.setdefault("egress", {"hi": 0, "lo": 0, "armed": False})["armed"] = True
        found["plumbing"] = {"hi": 0, "lo": 0, "armed": False}
    return [Put("st_gw_mon", f"series:{name}", stored(rec)) for name, rec in found.items()]
