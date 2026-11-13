"""Строка «мои решения под гостем» в итоге возврата — одной функцией на все пути (move/outbound_return
`_lost_mine_lines`): возврат с журналом (journal/handover), возврат без реплики и «резерв вернулся
пустым» собирают её одним телом — правило «какой отрезок говорить» одно.

Цена ошибки: правка правила на одном пути (отрезок, порядок номеров, слова) обходит другой — итог
возврата с журналом говорит о решениях под гостем иначе, чем итог без реплики, или молчит.
"""
from __future__ import annotations

import ast
import pathlib

import pytest

from awgbot.domain.notices import reserve_tail as rt

from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv

AGENT = pathlib.Path(__file__).resolve().parents[2] / "awgbot" / "agent"


def _returning_with_journal(svc) -> dict:
    rm.go_away(svc)
    rm.st_in(svc, **{"in": "serving"})
    svc._lv.state = "ok"
    svc.reserve_return_start("button")
    return svc.db.jrn_meta()


def test_the_journal_return_takes_the_line_from_the_one_function(mv, monkeypatch):
    svc = mv.svc
    meta = _returning_with_journal(svc)
    svc.rsv_update("rsv_out", jrn_report={"clients": 1, "lost": []}, jrn_lost_mine=[3, 5])
    seen: list[dict] = []

    def one(out: dict) -> list[str]:
        seen.append(dict(out))
        return ["DUMMY-line"]

    monkeypatch.setattr(svc, "_lost_mine_lines", one)
    svc.reserve_released_jrn_in(int(meta["epoch"]), int(meta["applied"]))
    report = svc.rsv_get("rsv_out").get("merge_report") or {}
    assert "DUMMY-line" in (report.get("lost") or []), f"возврат с журналом собрал строку своей копией: {report}"
    assert len(seen) == 1 and seen[0].get("jrn_lost_mine") == [3, 5], seen
    assert rt.jrn_mine_lost(svc.reserve_peer_name(), 3, 5) not in report["lost"], "строка сказана дважды"


@pytest.mark.parametrize("mine, said", [([3, 5], True), ([5, 3], False), (None, False), ([4], False)])
def test_the_journal_return_says_the_same_as_before(mv, mine, said):
    """Поведение пути с журналом то же: отрезок в порядке — строка, иначе ничего."""
    svc = mv.svc
    meta = _returning_with_journal(svc)
    svc.rsv_update("rsv_out", jrn_report={"clients": 1, "lost": []}, jrn_lost_mine=mine)
    svc.reserve_released_jrn_in(int(meta["epoch"]), int(meta["applied"]))
    lost = (svc.rsv_get("rsv_out").get("merge_report") or {}).get("lost") or []
    want = [rt.jrn_mine_lost(svc.reserve_peer_name(), 3, 5)] if said else []
    assert lost == want, lost
    assert svc.rsv_get("rsv_out").get("jrn_lost_mine") is None, "отметка пережила итог"


def _calls_of(name: str) -> list[str]:
    """Функции агента, где зовут `<что-то>.name(...)` или `name(...)`: путь:функция."""
    out = []
    for path in sorted(AGENT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef):
                continue
            for node in ast.walk(fn):
                if isinstance(node, ast.Call):
                    f = node.func
                    called = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
                    if called == name:
                        out.append(f"{path.relative_to(AGENT)}:{fn.name}")
    return sorted(set(out))


def test_the_line_is_built_in_one_place():
    assert _calls_of("jrn_mine_lost") == ["reserve/move/outbound_return.py:_lost_mine_lines"], \
        _calls_of("jrn_mine_lost")
