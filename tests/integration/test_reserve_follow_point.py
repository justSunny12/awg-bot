"""Следование, начатое раньше свежего `st` резерва (journal/epoch `_follow_point_locked`,
journal/follow): основа поднялась после аварии, поллинг сказал «вебхук у резерва» раньше первого
`st` сессии — в памяти взгляд резерва прошлой сессии, без точки гостя. Начало помечается; первый
свежий `st` прогоняет то же начало по своему взгляду: точка гостя раньше принятой, отметка
разрыва, сторож невозможного — туда же, куда привели бы, приди `st` первым. До сверки события
держателя не применяются (иначе события гостя до принятой точки пропали бы как применённые).

Цена ошибки: базы расходятся молча — у основы остаются её решения между точкой гостя и
подтверждённым, у гостя — его; итог возврата не скажет ни строки, сторож невозможного обойдён.
"""
from __future__ import annotations

import pytest

from awgbot.infra import awg
from awgbot.util.rsvjrn import event
from awgbot.util.rsvjrn.apply import Event

from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_jrn_duo import Duo, checked, sends

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv


@pytest.fixture()
def duo(mv, tmp_path, monkeypatch, fake_awg):
    monkeypatch.setattr(awg, "blocked_ips", lambda: set(fake_awg.blocked), raising=False)
    d = Duo(mv, tmp_path, monkeypatch)
    yield d
    d.close()


def _before_away(duo) -> tuple[list[int], dict]:
    """Журнал, три профиля, всё подтверждено резервом; гость открылся с точкой на 4 раньше."""
    duo.journal_on()
    cids = [duo.edit(n) for n in ("Анна", "Борис", "Вера")]
    duo.tick()
    m0 = duo.a.db.jrn_meta()
    acked = int(m0["acked"])
    assert acked >= 6 and acked == duo.a.db.jrn_last_i(), dict(m0)
    return cids, {"acked": acked, "fork": acked - 4, "e": int(m0["epoch"]) + 1}


def _keep(duo, w: dict, *, gap: int) -> dict:
    return {**duo.b.reserve_keep_view(), "guest_e": w["e"], "guest_fork": w["fork"], "guest_last": w["fork"] + 3,
            "gap": gap}


def _start_by_telegram(duo) -> None:
    """409 поллинга раньше первого st сессии: в памяти — st прошлой сессии."""
    a = duo.a
    a.rsv_update("rsv_peer_state", st_stale=True)
    a.reserve_set_poll("away", why="webhook")
    assert a.reserve_following(), "по слову Telegram следование не началось"


def _fresh_st(duo, keep: dict) -> None:
    rm.st_in(duo.a, **{"in": "serving", "caps": duo.b_caps, "jrn": {"keep": keep}})
    duo.a._lv.state = "ok"


def _guest_batch(duo, w: dict, cid: int, n: int = 3) -> dict:
    """События гостя сразу после его точки: правки имени профиля `cid`."""
    recs = [event.seal_event(duo.a.reserve_k(), duo.line,
                             Event(i=w["fork"] + j, e=w["e"], t="clients", op="U", k={"id": cid},
                                   c={"name": f"guest-{j}"}, at="2026-11-13T10:00:00+03:00"))
            for j in range(1, n + 1)]
    return checked("jev", {"line": duo.line, "e": w["e"], "from": w["fork"] + 1, "n": n,
                           "blob": b"".join(recs).hex()})


@pytest.mark.parametrize("stale", [True, False], ids=["telegram-first", "st-first"])
def test_a_guest_opened_with_a_gap_is_followed_from_its_point_whichever_comes_first(duo, stale):
    a = duo.a
    _cids, w = _before_away(duo)
    if stale:
        _start_by_telegram(duo)
    _fresh_st(duo, _keep(duo, w, gap=1))
    a.reserve_epoch_sync()
    m, out = a.db.jrn_meta(), a.rsv_get("rsv_out")
    assert a.reserve_following()
    assert (int(m["applied"]), int(m["fork_i"])) == (w["fork"], w["fork"]), dict(m)
    assert out.get("jrn_lost_mine") == [w["fork"] + 1, w["acked"]], out.get("jrn_lost_mine")
    assert not a.rsv_get("rsv_follow").get("point"), "точка гостя сверена, а отметка осталась"


@pytest.mark.parametrize("stale", [True, False], ids=["telegram-first", "st-first"])
def test_a_guest_point_before_the_acked_without_a_gap_stops_the_follow_whichever_comes_first(duo, stale):
    a = duo.a
    _cids, w = _before_away(duo)
    if stale:
        _start_by_telegram(duo)
    _fresh_st(duo, _keep(duo, w, gap=0))
    a.reserve_epoch_sync()
    m = a.db.jrn_meta()
    assert a.rsv_get("rsv_follow").get("halt") == {"fork": w["fork"], "acked": w["acked"]}, a.rsv_get("rsv_follow")
    assert int(m["applied"]) == w["acked"] and not a.rsv_get("rsv_out").get("jrn_lost_mine"), dict(m)


def test_a_fresh_st_at_the_follow_start_leaves_no_mark(duo):
    """Контроль: живой st в начале следования — точка известна сразу, сверять нечего."""
    a = duo.a
    _cids, w = _before_away(duo)
    _fresh_st(duo, _keep(duo, w, gap=1))
    a.reserve_epoch_sync()
    assert a.reserve_following() and not a.rsv_get("rsv_follow").get("point")


def test_the_holders_events_wait_for_the_fresh_st_and_then_land_from_the_guest_point(duo):
    """До свежего st события гостя не применяются и не подтверждаются (повторит); после — ложатся
    с его точки, сверка — прямо на пришедшей пачке, без такта."""
    a = duo.a
    cids, w = _before_away(duo)
    _start_by_telegram(duo)
    before = a.db.get_client(cids[0]).name
    batch = _guest_batch(duo, w, cids[0])
    assert a.reserve_jrn_in("jev", batch) == [], "события держателя применены по точке начала"
    assert int(a.db.jrn_meta()["applied"]) == w["acked"] and a.db.get_client(cids[0]).name == before
    _fresh_st(duo, _keep(duo, w, gap=1))
    acks = sends(a.reserve_jrn_in("jev", batch), "jack")
    assert acks and acks[-1][1]["i"] == w["fork"] + 3, acks
    assert int(a.db.jrn_meta()["applied"]) == w["fork"] + 3
    assert a.db.get_client(cids[0]).name == "guest-3", "события гостя до принятой точки пропущены"
    assert a.rsv_get("rsv_out").get("jrn_lost_mine") == [w["fork"] + 1, w["acked"]]


def test_the_mark_goes_with_the_follow_end(duo):
    """Отметка — этого следования: конец следования её снимает, следующее начинается без неё."""
    a = duo.a
    _before_away(duo)
    _start_by_telegram(duo)
    assert a.rsv_get("rsv_follow").get("point")
    a.reserve_follow_clear()
    assert not a.rsv_get("rsv_follow").get("point")
