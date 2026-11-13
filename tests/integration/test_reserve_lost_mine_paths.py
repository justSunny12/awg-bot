"""Строка «мои решения перед переездом не применены» и сводка отметки С9 — на каждом пути возврата.

Гость открылся с разрывом журнала: решения основы между его точкой и подтверждённым легли под его
правки (отметка `jrn_lost_mine`). Возврат с журналом говорит это строкой итога; возврат без реплики
(резерв потерял гостя, пустая реплика — с журналом и без) и «резерв вернулся пустым» после «вернуть
без резерва» — той же строкой на том же месте итога, после чего отметка снимается. Отметка С9,
которую снимает «резерв вернулся пустым», сначала отдаёт свою сводку (перенесено, не применено).

Цена ошибки: администратор основы так и не узнаёт, что его решения перед аварией перезаписаны, и не
проверяет их; сводка перенесённых правок бота на резерве пропадает.
"""
from __future__ import annotations

import pytest

from awgbot.domain.notices import reserve as rn
from awgbot.domain.notices import reserve_tail as rt
from awgbot.infra import awg
from awgbot.proto import events as ev
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_jrn_duo import Duo
from tests.integration.test_reserve_force_home import _forced_home, gone

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["gone"]

MINE = [3, 5]


def _line() -> str:
    return rt.jrn_mine_lost("Beta", MINE[0], MINE[1])


@pytest.fixture()
def duo(mv, tmp_path, monkeypatch, fake_awg):
    monkeypatch.setattr(awg, "blocked_ips", lambda: set(fake_awg.blocked), raising=False)
    d = Duo(mv, tmp_path, monkeypatch)
    yield d
    d.close()


def _away_with_a_gap(duo) -> tuple[int, int]:
    """Дома: резерв несёт моих, гость открылся с разрывом — away, следование с отметкой."""
    a = duo.a
    duo.journal_on()
    for n in ("Анна", "Борис", "Вера"):
        duo.edit(n)
    duo.tick()
    m0 = a.db.jrn_meta()
    acked = int(m0["acked"])
    fork = acked - 4
    keep = {**duo.b.reserve_keep_view(), "guest_e": int(m0["epoch"]) + 1, "guest_fork": fork, "guest_last": fork,
            "gap": 1}
    rm.st_in(a, **{"in": "serving", "caps": duo.b_caps, "jrn": {"keep": keep}})
    a._lv.state = "ok"
    a.reserve_out_tick()
    assert a.reserve_out() == "away" and a.rsv_get("rsv_out").get("jrn_lost_mine") == [fork + 1, acked]
    return fork + 1, acked


@pytest.mark.parametrize("path", ["no_replica", "take"])
def test_a_journal_return_says_my_decisions_under_the_guest_on_both_paths(duo, path):
    a = duo.a
    first, last = _away_with_a_gap(duo)
    a.reserve_return_start("button")
    if path == "take":
        m = a.db.jrn_meta()
        a.reserve_released_jrn_in(int(m["epoch"]), int(m["applied"]))
    else:                                                 # резерв на связи без гостя (перезагрузился)
        a.rsv_update("rsv_out", at_ts=float(a.rsv_get("rsv_out")["at_ts"]) - 1,
                     return_started_at="2000-01-01T00:00:00+03:00")
        rm.st_in(a, **{"in": "idle", "caps": duo.b_caps, "jrn": {"keep": duo.b.reserve_keep_view()}})
        a.reserve_out_tick()
    out = a.rsv_get("rsv_out")
    assert out.get("step") == "take_tg", out.get("step")
    lost = list((out.get("merge_report") or {}).get("lost") or [])
    assert rt.jrn_mine_lost("Beta", first, last) in lost, f"{path}: итог возврата без строки: {lost}"
    assert out.get("jrn_lost_mine") is None, "отметка пережила итог, который её сказал"


def test_an_empty_replica_says_my_decisions_under_the_guest_after_its_own_line(mv):
    """Пара без журнала, резерв отдал пустую реплику: строка «без реплики», за ней — мои решения."""
    svc = mv.svc
    rm.go_away(svc)
    rm.st_in(svc, **{"in": "serving"})
    svc.rsv_update("rsv_out", jrn_lost_mine=list(MINE))
    svc._lv.state = "ok"
    svc.reserve_return_start("button")
    svc.reserve_released_in(b"")
    out = svc.rsv_get("rsv_out")
    lost = list((out.get("merge_report") or {}).get("lost") or [])
    assert lost == [rn.returned_without_replica("Beta"), _line()], lost
    assert out.get("jrn_lost_mine") is None
    svc.reserve_set_out("returning", kind="button", step="relay")
    eventkit.take(svc)
    svc._return_done([])
    home = eventkit.queued(svc, ev.evt_reserveSwitch_returned)
    assert len(home) == 1 and home[0].fields["lost"] == lost and _line() in rm.shown(home[0]), \
        "строка не дошла до итога возврата"


def _back_empty(w) -> list:
    """События такта, на котором резерв вернулся пустым (сказанное рычагом раньше — не в счёт)."""
    _forced_home(w)                                       # рычаг: домой с ожиданием реплики
    rm.st_in(w.svc, **{"in": "idle"})                     # резерв вернулся пустым
    w.svc._lv.state = "ok"
    eventkit.take(w.svc)
    assert not rm.notices(w.svc.reserve_out_tick())
    return rm.told(w.svc)


def test_a_reserve_back_empty_after_the_lever_says_my_decisions_under_the_guest(gone):
    svc = gone.svc
    svc.rsv_update("rsv_out", jrn_lost_mine=list(MINE))
    notes = _back_empty(gone)
    assert svc.reserve_out() == "home" and not svc.rsv_get("rsv_out").get("await_merge")
    said = [e for e in notes if e.kind == ev.evt_reserveSwitch_forced_without_merge]
    assert len(said) == 1 and said[0].fields["lost"] == [_line()], [e.name for e in notes]
    text = rm.shown(said[0])
    assert text.startswith(rn.forced_no_merge("Beta")) and text.endswith("\n\n" + _line()), text
    assert svc.rsv_get("rsv_out").get("jrn_lost_mine") is None


def test_a_reserve_back_empty_without_the_mark_says_as_before(gone):
    """Контроль: отметки нет — итог прежними словами."""
    notes = _back_empty(gone)
    said = [e for e in notes if e.kind == ev.evt_reserveSwitch_forced_without_merge]
    assert [(e.fields["lost"], rm.shown(e)) for e in said] == [([], rn.forced_no_merge("Beta"))]


def test_a_reserve_back_empty_first_gives_the_summary_of_the_c9_mark(gone):
    """Отметка С9 с перенесённым (и непереданным хвостом из открытия): снимается со сводкой, а не молча."""
    svc = gone.svc
    _forced_home(gone)
    svc.rsv_put("rsv_c9", {"e": 3, "F": 3, "upto": 6, "moved": 3, "disputed": [], "total": 0, "unmoved": 2,
                           "at": "2026-11-10T10:00:00+03:00", "at_ts": 1.0, "k": svc.reserve_k().hex()})
    rm.st_in(svc, **{"in": "idle"})
    svc._lv.state = "ok"
    eventkit.take(svc)
    assert not rm.notices(svc.reserve_out_tick())
    assert svc.reserve_out() == "home" and not svc.rsv_get("rsv_c9")
    told = eventkit.take(svc)
    moved = [(e.name, e.fields) for e in told if e.kind == ev.evt_reserveJournal_tail_moved]
    assert moved == [(ev.name(ev.evt_reserveJournal_tail_moved, "c9"), {"peer": "Beta", "moved": 3, "unmoved": 2})], \
        f"сводка отметки С9 пропала: {moved}"
    # итог «вернулся пустым» — раньше сводки отметки: по номерам выпуска в очереди
    seq = {e.kind: e.seq for e in told}
    assert seq[ev.evt_reserveSwitch_forced_without_merge] < seq[ev.evt_reserveJournal_tail_moved], \
        [e.name for e in told]
