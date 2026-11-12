"""`back` основы на переезд, сорвавшийся раньше подъёма клона (шаги ключа и запуска процесса).

Пользователи на клон прийти не могли: зона снимается без пересылки хвоста, приём сразу в покое, о
возврате администратору резерва не говорится — возврата не было. Клон поднят — прежний путь: хвост,
пересылка, «вернулись к нему».

Второе — повтор переезда сразу после такого срыва, раньше `st` резерва: резерв пакет уже снял, а
основа с журналом и неизменным снимком просит открыть прежнее поколение.

Цена ошибки: администратор резерва получает «пользователи и бот вернулись к нему» о переезде, которого
не было, карточка до двух часов пишет «возвращаются к нему — пересылка до …».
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


def test_a_second_move_before_the_reserve_st_asks_for_the_package_the_reserve_dropped(duo):
    """Так сейчас: первый переезд сорвался на шаге ключа (`back` → резерв снял пакет), второй начат
    раньше, чем `st` резерва назвал пакет; с журналом и неизменным снимком `go_req` уходит с прежним
    поколением — и резерв отказывает: пакета у него нет. Окно — секунды до `st`; третий переезд идёт."""
    a, b = duo.a, duo.b
    duo.journal_on()
    gen = int(a.rsv_get("rsv_pkg_sent")["gen"])
    assert int(b.rsv_get("rsv_pkg_in").get("gen") or 0) == gen, "подготовка: пакет у резерва"
    rm.to_step(a, "eph", gen=gen)
    assert sent(a._move_fail("DUMMY-reason", released=True, steps=("eph",))) == ["back"]
    b.reserve_pkg_in_drop()                               # так `back` на шаге ключа снимает пакет у резерва
    a.rsv_update("rsv_pkg_sent", at=_ago(5))              # второй переезд: снимок — до его начала
    rm.to_step(a, "pkg", gen=gen)
    a._out_step("pkg", 300, pkg_unchanged=False)
    a.reserve_pkg_mark()
    duo.clock.advance(11)
    assert a.reserve_pkg_tick() is None and a.rsv_get("rsv_out").get("pkg_unchanged") is True
    go = [body for kind, body in sends(a.reserve_out_tick()) if kind == "go_req"]
    assert go and go[0]["gen"] == gen, go
    why = b.reserve_go_req_in(int(go[0]["gen"]), str(go[0]["kind"]))
    assert why and str(gen) in why, f"резерв принял go_req с пакетом, который снял: {why!r}"
