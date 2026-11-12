"""Тексты резерва в `render/reserve/` и помощники показа в основе `render/`.

Что стережём: прежние пути (`domain/notices/reserve*`, `util/textfmt`,
`util/timeutil`) отдают ТЕ ЖЕ объекты, что новые; тексты с моментом на прежнем
пути — прежней подписью, пояс показа (и «сейчас») берут в момент вызова и дают
ровно то, что новый текст с явным поясом; `render` при загрузке не тянет прежний
слой. Цена ошибки: копия текста на прежнем месте разъезжается с новой (бот и
агент пишут разное), пояс, взятый при импорте, не видит смены настройки, а
`render` с прежним слоем внутри не годится агенту.
"""
from __future__ import annotations

import ast
import pathlib
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pytest

from awgbot.domain.notices import reserve as old_facade
from awgbot.domain.notices import (reserve_fmt, reserve_gw, reserve_keep, reserve_move, reserve_pult, reserve_quorum,
                                   reserve_rf, reserve_tail, reserve_tg)
from awgbot.render import moment, units
from awgbot.render import reserve as new_facade
from awgbot.render.reserve import fmt, gw, keep, move, pair, pult, quorum, rf, tail, tg
from awgbot.util import textfmt, timeutil
from awgbot.util.textfmt import base as textbase

pytestmark = pytest.mark.unit

ROOT = pathlib.Path(__file__).resolve().parents[2] / "awgbot"
LATE = "2026-11-15T22:30:00+03:00"

# прежний модуль → новый
PAIRS = [(old_facade, pair), (reserve_fmt, fmt), (reserve_gw, gw), (reserve_keep, keep), (reserve_move, move),
         (reserve_pult, pult), (reserve_quorum, quorum), (reserve_rf, rf), (reserve_tail, tail), (reserve_tg, tg)]

# тексты с моментом: на прежнем пути — прежней подписью, пояс берут сами
WRAPPED = {
    old_facade: {"peer_down"},
    reserve_fmt: {"_when"},
    reserve_gw: {"gateway_reserve_down", "gateways_reserve_all_down", "gateway_moved", "gateway_tg_via",
                 "gateway_move_failed"},
    reserve_move: {"hosting_started", "moved_to_reserve", "client_returned"},
    reserve_quorum: {"quorum_code_needed_reserve", "quorum_code_needed_primary", "quorum_manual_dns", "quorum_fenced",
                     "_tie_head", "_tie_info", "quorum_tie_leader", "quorum_tie_candidate", "quorum_tie_peer"},
    reserve_rf: {"rf_transit_on", "rf_peer_use"},
    reserve_tg: {"tg_pool_stale", "_date", "webhook_stalled_reserve"},
    reserve_tail: {"_date_yy", "_tail_value", "tail_line"},
}


def _defined(mod) -> set[str]:
    """Имена верхнего уровня, определённые в файле модуля (функции и присваивания)."""
    tree = ast.parse(pathlib.Path(mod.__file__).read_text(encoding="utf-8"))
    out = set()
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            out.add(node.name)
        elif isinstance(node, ast.Assign):
            out |= {t.id for t in node.targets if isinstance(t, ast.Name) and not t.id.startswith("__")}
    return out


@pytest.mark.parametrize("old,new", PAIRS, ids=lambda m: m.__name__.rsplit(".", 1)[-1])
def test_every_new_name_is_on_the_old_path_and_the_plain_ones_are_the_same_object(old, new):
    wrapped = WRAPPED.get(old, set())
    names = _defined(new)
    assert names, f"в {new.__name__} не нашлось имён — разбор сломан"
    for name in sorted(names):
        assert hasattr(old, name), f"{old.__name__}.{name} пропало с прежнего пути"
        if name in wrapped:
            assert getattr(old, name) is not getattr(new, name), f"{name}: ждали прежнюю подпись на прежнем пути"
        else:
            assert getattr(old, name) is getattr(new, name), f"{old.__name__}.{name} — не тот же объект"


def test_the_wrapped_names_are_exactly_the_texts_with_a_moment():
    """Перечень обёрток — ровно те тексты, что берут пояс: новый лишний — лишняя обёртка,
    недостающий — новый текст с моментом без прежней подписи."""
    for old, new in PAIRS:
        needs_tz = {n for n in _defined(new) if callable(getattr(new, n))
                    and "tz" in getattr(new, n).__code__.co_varnames[:getattr(new, n).__code__.co_argcount
                                                                    + getattr(new, n).__code__.co_kwonlyargcount]}
        assert needs_tz == WRAPPED.get(old, set()), (old.__name__, needs_tz ^ WRAPPED.get(old, set()))


def test_the_facades_list_the_same_names():
    assert new_facade.__all__ == old_facade.__all__
    wrapped = set().union(*WRAPPED.values())
    for name in new_facade.__all__:
        if name not in wrapped:
            assert getattr(new_facade, name) is getattr(old_facade, name), name


def test_the_shared_helpers_are_the_same_objects_on_the_old_paths():
    for name in ("plural_ru", "volume", "_updown", "amount", "unit_for", "_num", "_BYTES_PER_GB", "_BYTES_PER_TB"):
        assert getattr(textbase, name) is getattr(units, name), name
    for name in ("plural_ru", "volume", "_updown", "amount", "unit_for", "_num"):
        assert getattr(textfmt, name) is getattr(units, name), name
    assert reserve_fmt._e is fmt._e and reserve_fmt._n is fmt._n


# ── пояс показа и «сейчас» ──────────────────────────────────────────────────

ZONES = [timezone(timedelta(hours=5)), timezone(timedelta(hours=-3, minutes=-30)), timezone.utc]


def _calls(tz):
    """(прежний текст, новый текст) на одних аргументах — по одному на каждую обёртку."""
    info = {"hs": 2, "flow": True, "at": LATE}
    d = {"kind": "column", "table": "client_subscription", "col": "period_end", "tail": LATE, "kept": "2026-11-15"}
    return [
        (old_facade.peer_down("B", LATE), pair.peer_down("B", LATE, tz=tz)),
        (reserve_fmt._when(LATE), fmt._when(LATE, tz=tz)),
        (reserve_gw.gateway_reserve_down("G", "B", LATE), gw.gateway_reserve_down("G", "B", LATE, tz=tz)),
        (reserve_gw.gateways_reserve_all_down("B", LATE), gw.gateways_reserve_all_down("B", LATE, tz=tz)),
        (reserve_gw.gateway_moved("B", "rf", LATE, "vpn.example.org", "203.0.113.5"),
         gw.gateway_moved("B", "rf", LATE, "vpn.example.org", "203.0.113.5", tz=tz)),
        (reserve_gw.gateway_tg_via("A", "B", LATE), gw.gateway_tg_via("A", "B", LATE, tz=tz)),
        (reserve_gw.gateway_move_failed("B", LATE, "x"), gw.gateway_move_failed("B", LATE, "x", tz=tz)),
        (reserve_move.hosting_started("A", "dead", LATE, "x"), move.hosting_started("A", "dead", LATE, "x", tz=tz)),
        (reserve_move.moved_to_reserve("B", "rf", LATE, LATE, "203.0.113.5"),
         move.moved_to_reserve("B", "rf", LATE, LATE, "203.0.113.5", tz=tz)),
        (reserve_quorum.quorum_code_needed_reserve("A", LATE, 1, 3, 2, True, same_admin=True),
         quorum.quorum_code_needed_reserve("A", LATE, 1, 3, 2, True, same_admin=True, tz=tz)),
        (reserve_quorum.quorum_code_needed_primary("A", "B", LATE, 1, 3, 2),
         quorum.quorum_code_needed_primary("A", "B", LATE, 1, 3, 2, tz=tz)),
        (reserve_quorum.quorum_manual_dns("A", "B", LATE, 2, 3, linked=False),
         quorum.quorum_manual_dns("A", "B", LATE, 2, 3, linked=False, tz=tz)),
        (reserve_quorum.quorum_fenced("A", 1, 3, LATE), quorum.quorum_fenced("A", 1, 3, LATE, tz=tz)),
        (reserve_quorum._tie_head("A", LATE, ["G"], []), quorum._tie_head("A", LATE, ["G"], [], tz=tz)),
        (reserve_quorum._tie_info("A", info, "G"), quorum._tie_info("A", info, "G", tz=tz)),
        (reserve_quorum.quorum_tie_leader("A", "B", LATE, ["G"], ["H"], info),
         quorum.quorum_tie_leader("A", "B", LATE, ["G"], ["H"], info, tz=tz)),
        (reserve_quorum.quorum_tie_candidate("A", LATE, ["G"], ["H"], info, "G", False),
         quorum.quorum_tie_candidate("A", LATE, ["G"], ["H"], info, "G", False, tz=tz)),
        (reserve_quorum.quorum_tie_peer("A", LATE, ["G"], ["H"], info, "G"),
         quorum.quorum_tie_peer("A", LATE, ["G"], ["H"], info, "G", tz=tz)),
        (reserve_rf.rf_transit_on("B", LATE, LATE), rf.rf_transit_on("B", LATE, LATE, tz=tz)),
        (reserve_rf.rf_peer_use("A", LATE), rf.rf_peer_use("A", LATE, tz=tz)),
        (reserve_tg.tg_pool_stale(LATE), tg.tg_pool_stale(LATE, tz=tz)),
        (reserve_tg._date(LATE), tg._date(LATE, tz=tz)),
        (reserve_tg.webhook_stalled_reserve("A", LATE, "e", 8443), tg.webhook_stalled_reserve("A", LATE, "e", 8443, tz=tz)),
        (reserve_tail._date_yy(LATE), tail._date_yy(LATE, tz=tz)),
        (reserve_tail._tail_value("period_end", LATE), tail._tail_value("period_end", LATE, tz=tz)),
        (reserve_tail.tail_line(d, "P", "", "", "B", "crash"), tail.tail_line(d, "P", "", "", "B", "crash", tz=tz)),
    ]


@pytest.mark.parametrize("tz", ZONES, ids=["+5", "-3:30", "utc"])
def test_the_old_path_takes_the_display_zone_at_call_time(monkeypatch, tz):
    monkeypatch.setattr(timeutil, "TZ", tz)
    calls = _calls(tz)
    assert len(calls) == sum(len(v) for v in WRAPPED.values()) - 1, "у каждой обёртки, кроме client_returned, — вызов"
    for i, (old, new) in enumerate(calls):
        assert old == new, (i, old, new)


def test_the_zone_decides_the_hour_shown():
    """Пояс — не украшение подписи: тот же момент в двух поясах — разные часы и метки."""
    plus5 = fmt._when(LATE, tz=ZONES[0])
    minus = fmt._when(LATE, tz=ZONES[1])
    assert plus5.startswith("00:30") and plus5.endswith("(UTC+5)")
    assert minus.startswith("16:00") and minus.endswith("(UTC-3:30)")
    assert fmt._when("", tz=ZONES[0]) == fmt._when(None, tz=ZONES[0]) == ""


def test_client_returned_takes_now_and_zone_at_call_time(monkeypatch):
    """Год у даты — только не текущий: «сейчас» прежний путь берёт в момент вызова
    и только когда дату удалось разобрать."""
    until = "2027-01-10T12:00:00+03:00"
    asked = []

    def now_2026():
        asked.append(1)
        return datetime(2026, 12, 1, tzinfo=timezone.utc)

    monkeypatch.setattr(timeutil, "now", now_2026)
    old = reserve_move.client_returned(until)
    assert old == move.client_returned(until, tz=timeutil.TZ, now=now_2026)
    assert "10.01.27" in old and len(asked) == 2
    monkeypatch.setattr(timeutil, "now", lambda: datetime(2027, 1, 1, tzinfo=timezone.utc))
    assert "10.01.27" not in reserve_move.client_returned(until) and "10.01" in reserve_move.client_returned(until)
    asked.clear()
    monkeypatch.setattr(timeutil, "now", now_2026)
    assert reserve_move.client_returned("bad") == move.client_returned("bad", tz=timeutil.TZ, now=now_2026)
    assert asked == [], "«сейчас» спрошено без разобранной даты"


def test_timeutil_formatters_answer_as_the_shared_ones():
    tz = timeutil.TZ
    at = timeutil.parse_iso(LATE)
    assert at == moment.parse_iso(LATE, tz)
    assert timeutil.parse_iso("2026-11-15T01:00:00") == moment.parse_iso("2026-11-15T01:00:00", tz)
    assert timeutil.fmt_clock_ui(at) == moment.fmt_clock_ui(at, tz)
    assert timeutil.fmt_clock_ui(at, seconds=True, label=False) == moment.fmt_clock_ui(at, tz, seconds=True, label=False)
    assert timeutil.fmt_date_yy(at) == moment.fmt_date_yy(at, tz)
    assert timeutil.fmt_date_ui(at, at + timedelta(days=400)) == moment.fmt_date_ui(at, tz, at + timedelta(days=400))
    assert timeutil.tz_label(at) == moment.tz_label(at, tz)
    assert timeutil.tz_tail(at) == moment.tz_tail(at, tz)
    for iso in (LATE, "", None, "x", 0):
        assert timeutil.iso_clock(iso, "?") == moment.iso_clock(iso, tz, "?")
        assert timeutil.iso_date_yy(iso, "?") == moment.iso_date_yy(iso, tz, "?")
    for n in (0, 1, 2, 5, 11, 21, 104, -3):
        assert timeutil._plural_ru(n, ("a", "b", "c")) == units.plural_ru(n, "a", "b", "c")


def test_the_naive_moment_is_read_in_the_store_zone():
    assert moment.parse_iso("2026-11-15T01:00:00", timezone.utc).hour == 22
    with pytest.raises(ValueError):
        moment.parse_iso("x", timezone.utc)
    with pytest.raises(TypeError):
        moment.parse_iso(None, timezone.utc)


# ── устройство пакета ───────────────────────────────────────────────────────

def test_render_loads_without_the_old_layer():
    code = ("import sys, awgbot.render.reserve, awgbot.render.units, awgbot.render.moment\n"
            "print(sorted(m for m in sys.modules if m.startswith(('awgbot.util', 'awgbot.infra', 'awgbot.domain',"
            " 'awgbot.bot', 'awgbot.common.config', 'awgbot.common.settings'))))")
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT.parent, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "[]", r.stdout


def test_the_reserve_texts_keep_one_set_of_name_and_time_helpers():
    """Имя «…», экранирование и время — только в fmt; keep, pult и tail берут их не через
    фасад пакета (встречный импорт пакета)."""
    pkg = ROOT / "render" / "reserve"
    files = sorted(pkg.glob("*.py"))
    assert len(files) == 14, [p.name for p in files]
    for path in files:
        if path.name != "fmt.py":
            assert not _names_defined(path) & {"_e", "_n", "_when"}, f"своя копия помощника в {path.name}"
    for name in ("keep.py", "pult.py", "tail.py"):
        tree = ast.parse((pkg / name).read_text(encoding="utf-8"))
        bad = [n for n in tree.body if isinstance(n, ast.ImportFrom)
               and ((n.level == 1 and not n.module) or n.module == "awgbot.render.reserve")]
        assert not bad, f"{name} берёт помощники через фасад пакета"


def _names_defined(path: pathlib.Path) -> set[str]:
    return {n.name for n in ast.parse(path.read_text(encoding="utf-8")).body if isinstance(n, ast.FunctionDef)}
