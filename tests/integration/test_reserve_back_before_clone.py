"""`back` основы на переезд, сорвавшийся раньше подъёма клона (шаги ключа и запуска процесса).

Пользователи на клон прийти не могли: зона снимается без пересылки хвоста, приём сразу в покое, о
возврате администратору резерва не говорится — возврата не было. Клон поднят — прежний путь: хвост,
пересылка, «вернулись к нему».

Второе — повтор переезда сразу после такого срыва, раньше `st` резерва: резерв пакет уже снял, и
основа с журналом и неизменным снимком не просит открыть прежнее поколение, пока `st` резерва после
`back` не назовёт пакет у себя; не назвал — пакет уходит заново.

Цена ошибки: администратор резерва получает «пользователи и бот вернулись к нему» о переезде, которого
не было, карточка до двух часов пишет «возвращаются к нему — пересылка до …»; второй переезд, начатый
сразу после срыва, срывается отказом резерва «пакета нет».
"""
from __future__ import annotations

import pytest

from awgbot.infra import awg
from awgbot.proto import events as ev
from awgbot.util import timeutil

from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_jrn_duo import Duo, sends
from tests.integration._reserve_move import sent
from tests.integration.test_reserve_hosting import _taking, host

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["host"]


def _primary_at(h, monkeypatch) -> None:
    real = h.svc.reserve_peer_state
    monkeypatch.setattr(h.svc, "reserve_peer_state", lambda: {**real(), "self_host": "203.0.113.9", "ports": [45877]})


@pytest.mark.parametrize("step", ["eph", "launched", "store"])
def test_back_before_the_clone_rests_the_zone_at_once_and_says_no_return(host, monkeypatch, step):
    svc = host.svc
    _primary_at(host, monkeypatch)
    _taking(host)
    host.zone.status = {"step": step}
    eventkit.take(svc)
    acts = svc.reserve_back_in()
    inn = svc.rsv_get("rsv_in")
    assert svc.reserve_in() == "idle", f"{step}: срыв до клона — не покой: {svc.reserve_in()}, relay_to={inn.get('relay_to')!r}"
    assert not inn.get("relay_to") and not inn.get("relay_until"), inn
    assert eventkit.queued(svc, ev.evt_reserveSwitch_hosting_ended) == [], "сказано о возврате, которого не было"
    assert "relay" not in host.zone.names() and "teardown" in host.zone.names() and "wipe" in host.zone.names(), \
        host.zone.calls
    assert sent(acts) == ["wiped"], acts
    assert svc.reserve_back_in() == [("send", "wiped", {})], "повтор back после покоя"


def test_back_after_the_clone_is_up_still_forwards_the_tail_and_says_so(host, monkeypatch):
    """Контроль: клон поднят — пользователи могли прийти: хвост, пересылка и итог возврата."""
    svc = host.svc
    _primary_at(host, monkeypatch)
    _taking(host)
    host.zone.status = {"step": "clone_up"}
    eventkit.take(svc)
    acts = svc.reserve_back_in()
    assert svc.reserve_in() == "relay" and svc.rsv_get("rsv_in").get("relay_to") == "203.0.113.9:45877"
    assert sent(acts) == ["relay", "wiped"]
    assert [e.kind for e in eventkit.queued(svc, ev.evt_reserveSwitch_hosting_ended)] == [ev.evt_reserveSwitch_hosting_ended]


# ── повтор переезда раньше st резерва ───────────────────────────────────────

@pytest.fixture()
def duo(mv, tmp_path, monkeypatch, fake_awg):
    monkeypatch.setattr(awg, "blocked_ips", lambda: set(fake_awg.blocked), raising=False)
    d = Duo(mv, tmp_path, monkeypatch)
    yield d
    d.close()


def _ago(seconds: float) -> str:
    return timeutil.to_iso(timeutil.shift(timeutil.now(), -seconds))


def _failed_then_second_move(duo, *, drop: bool = True) -> int:
    """Первый переезд сорвался на шаге ключа (`back` → резерв снял пакет, если `drop`), второй начат
    раньше `st` резерва; при журнале и неизменном снимке такт пакета отметил «снимок тот же».
    Поколение пакета до срыва."""
    a, b = duo.a, duo.b
    duo.journal_on()
    gen = int(a.rsv_get("rsv_pkg_sent")["gen"])
    assert int(b.rsv_get("rsv_pkg_in").get("gen") or 0) == gen, "подготовка: пакет у резерва"
    rm.to_step(a, "eph", gen=gen)
    assert sent(a._move_fail("DUMMY-reason", released=True, steps=("eph",))) == ["back"]
    if drop:
        b.reserve_pkg_in_drop()                           # так `back` на шаге ключа снимает пакет у резерва
    a.rsv_update("rsv_pkg_sent", at=_ago(5))              # второй переезд: снимок — до его начала
    rm.to_step(a, "pkg", gen=gen)
    a._out_step("pkg", 300, pkg_unchanged=False)
    a.reserve_pkg_mark()
    duo.clock.advance(11)
    assert a.reserve_pkg_tick() is None and a.rsv_get("rsv_out").get("pkg_unchanged") is True
    return gen


def _go(acts) -> list[dict]:
    return [body for kind, body in sends(acts) if kind == "go_req"]


def _st_with_pkg(duo) -> None:
    """`st` резерва основе после `back`: пакет — тот, что у него сейчас."""
    pkg = duo.b.rsv_get("rsv_pkg_in")
    duo.st_b(pkg={"gen": int(pkg.get("gen") or 0), "fp": str(pkg.get("fp") or "")})


def test_a_second_move_before_the_reserve_st_waits_for_it_and_sends_the_package_again(duo):
    """Второй переезд раньше `st` резерва: «снимок тот же» не берётся, пока `st` после `back` не назвал
    пакет; назвал другой (пакета нет) — пакет уходит заново новым поколением, и `go_req` резерв
    принимает."""
    a, b = duo.a, duo.b
    gen = _failed_then_second_move(duo)
    assert _go(a.reserve_out_tick()) == [], "go_req с пакетом, которого у резерва может уже не быть"
    assert a.reserve_out() == "leaving" and a.rsv_get("rsv_out").get("step") == "pkg"
    _st_with_pkg(duo)                                     # резерв: пакета нет
    assert _go(a.reserve_out_tick()) == [], "go_req при пакете, снятом резервом"
    assert a.rsv_get("rsv_out").get("pkg_unchanged") is False
    duo.clock.advance(11)
    built = a.reserve_pkg_tick()
    assert built is not None and int(built["gen"]) > gen, f"пакет заново не собран: {built}"
    duo.deliver_pkg(built)
    go = _go(a.reserve_out_tick())
    assert go and go[0]["gen"] == int(built["gen"]), go
    assert int(b.rsv_get("rsv_pkg_in").get("gen") or 0) == int(go[0]["gen"]), "go_req — не о пакете, что у резерва"


def test_a_reserve_that_kept_the_package_gets_the_go_request_after_its_st(duo):
    """`back` до резерва не дошёл — пакет на месте: его `st` после срыва называет тот же пакет, и
    `go_req` уходит с прежним поколением без новой сборки."""
    a = duo.a
    gen = _failed_then_second_move(duo, drop=False)
    assert _go(a.reserve_out_tick()) == []
    _st_with_pkg(duo)
    go = _go(a.reserve_out_tick())
    assert go and go[0]["gen"] == gen, go


def test_an_st_from_before_the_back_does_not_count(duo):
    """`st`, принятый до `back`, называл пакет — это не слово о нём после срыва."""
    a = duo.a
    duo.journal_on()
    _st_with_pkg(duo)                                     # до срыва резерв назвал пакет
    gen = int(a.rsv_get("rsv_pkg_sent")["gen"])
    rm.to_step(a, "eph", gen=gen)
    a._move_fail("DUMMY-reason", released=True, steps=("eph",))
    assert a.reserve_pkg_peer_view() == "wait"


def test_a_package_confirmed_after_the_back_needs_no_st(duo):
    """Пакет, подтверждённый после `back` (досылка дома), — у резерва: ждать его `st` незачем."""
    a = duo.a
    duo.journal_on()
    rm.to_step(a, "eph", gen=int(a.rsv_get("rsv_pkg_sent")["gen"]))
    a._move_fail("DUMMY-reason", released=True, steps=("eph",))
    assert a.reserve_pkg_peer_view() == "wait"
    duo.snapshot()
    assert a.reserve_pkg_peer_view() == ""


def test_a_failure_without_back_leaves_the_package_as_it_was(duo):
    """Срыв на шаге пакета (`back` не уходит) — пакет у резерва не снимается, отметки нет."""
    a = duo.a
    duo.journal_on()
    rm.to_step(a, "pkg", gen=int(a.rsv_get("rsv_pkg_sent")["gen"]))
    assert sent(a._move_fail("DUMMY-reason", released=False, steps=("pkg",))) == []
    assert a.reserve_pkg_peer_view() == ""
