"""«↩️ Вернуть запись»: запись — на свой адрес, отказы кодами.

Цена ошибки: возврат у сервера, лишённого кворума, или у следующего за вторым сервером уводит запись у стороны, к
которой пользователи переехали по праву (второй писатель); возврат при не определившемся своём адресе пишет
мусор; возврат на записанный прежний адрес, когда сервер уже переехал на новый и вторая сторона или шлюзы видят его
там, уводит пользователей на мёртвый адрес; отказ провайдера, проглоченный кнопкой, — администратор думает, что
запись вернулась.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.record.model import EV_PROBE, DnsProbed, RecordRefused
from tests5.reserve.record import _make as M
from tests5.reserve.record._make import FOREIGN, NAME, NEW, OWN, TOKEN


@pytest.fixture
def away(rig):
    """Запись ушла на чужой адрес; провайдер — Cloudflare с токеном."""
    rig.configure("cloudflare", TOKEN)
    M.cf_routes(rig.http, content=FOREIGN)
    rig.net.a[NAME] = [(FOREIGN, 60)]
    rig.probed(FOREIGN)
    return rig


def _writes(rig) -> list[str]:
    return [c.json().get("content") for c in rig.http.calls if c.method != "GET"]


def _refused(rig, why: str) -> RecordRefused:
    with pytest.raises(RecordRefused) as e:
        rig.record.back()
    assert e.value.why == why, f"отказ {e.value.why!r} вместо {why!r}"
    return e.value


def test_the_record_comes_back_to_the_own_address(away):
    away.record.back()
    assert _writes(away) == [OWN], "запись не возвращена на свой адрес"
    assert "button:record_return" in away.record_events(), "автомат не узнал о возврате записи"


def test_a_fenced_server_does_not_take_the_record_back(away):
    away.fenced = True
    _refused(away, "fenced")
    assert _writes(away) == [], "запись переведена на сервер без кворума"


def test_a_following_server_does_not_take_the_record_back(away):
    away.following = True
    _refused(away, "following")
    assert _writes(away) == [], "запись переведена на сервер, который следует за вторым"


def test_fenced_is_said_before_following(away):
    away.fenced = True
    away.following = True
    _refused(away, "fenced")


def test_an_unknown_own_address_is_refused(away):
    away.system.pop(NAME)
    _refused(away, "own_addr")
    assert _writes(away) == []


def test_a_record_proved_by_the_second_server_is_not_taken_back_to_the_old_address(away):
    """Сервер переехал на новый адрес, запись уже там (вторая сторона видит сервер по нему), резолвер ещё помнит
    прежний: возврат «на свой адрес» увёл бы пользователей на мёртвый."""
    away.net.a[NAME] = [(NEW, 60)]
    away.probed(NEW)
    M.cf_routes(away.http, content=NEW)
    away.peer_says(you=NEW)
    _refused(away, "proved")
    assert _writes(away) == []


def test_a_record_proved_by_a_gateway_is_not_taken_back_to_the_old_address(away):
    away.net.a[NAME] = [(NEW, 60)]
    away.probed(NEW)
    M.cf_routes(away.http, content=NEW)
    away.gateways[1] = NEW
    _refused(away, "proved")
    assert _writes(away) == []


def test_a_provider_refusal_is_refused_with_its_code(away):
    away.http.route(None, "/zones/Z1/dns_records/R1", M.cf_error(403, "Authentication error"))
    err = _refused(away, "provider")
    assert err.fault == "refused", err.fault


def test_the_manual_provider_cannot_take_the_record_back(away):
    away.record.provider_put("manual")
    err = _refused(away, "provider")
    assert err.fault == "not_supported", err.fault
    assert _writes(away) == []


def test_a_refusal_carries_no_token(away):
    away.http.route(None, "/zones/Z1/dns_records/R1", M.cf_error(403, f"bad token {TOKEN}"))
    err = _refused(away, "provider")
    assert TOKEN not in err.detail and TOKEN not in repr(err), "токен в тексте отказа"


def test_a_provider_refusal_sends_no_event(away):
    """Запись не вернулась — автомат не узнаёт о возврате, отметка надзора остаётся."""
    seen = away.record_events().count("button:record_return")
    away.http.route(None, "/zones/Z1/dns_records/R1", M.cf_error(403, "Authentication error"))
    _refused(away, "provider")
    assert away.record_events().count("button:record_return") == seen


def test_an_unreadable_last_probe_proves_nothing(away):
    """Доказанность — только по прочитанной пробе: «не узнать» не мешает вернуть запись."""
    away.peer_says(you=NEW)
    unread = DnsProbed(name=NAME, addrs=(), ttl=0, at=away.clock.moment(), fault="server_silent")
    away.engine.send("record", Event(EV_PROBE, unread))
    away.record.back()
    assert _writes(away) == [OWN]


def test_the_proof_is_the_fresh_word_of_the_second_server(away):
    """Проба на новом адресе, но вторая сторона его не называет: доказательства нет, запись возвращается."""
    away.net.a[NAME] = [(NEW, 60)]
    away.probed(NEW)
    M.cf_routes(away.http, content=NEW)
    away.peer_says(you=FOREIGN)
    away.record.back()
    assert _writes(away) == [OWN]
