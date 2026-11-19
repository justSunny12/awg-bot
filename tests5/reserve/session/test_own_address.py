"""«Собственный адрес отличается»: `st.you` второй стороны и адрес, по которому до сервера достучался свой шлюз
(`gw_seen`), против записанного собственного адреса; расхождение появилось — `evt_reservePair_own_address_differs`
(вариант `pair` или `gateway`) один раз на адрес; «не совпадало с начала» — ни одного события; отметка «сказано»
общая у обоих вариантов."""
from __future__ import annotations

from ._make import OWN, PEER, make, peer_st, wait

SEEN = "203.0.113.21"


def _differs(rig) -> list:
    return rig.events.of("evt_reservePair_own_address_differs")


def _say_you(rig, peer, side, you: str) -> None:
    peer.send(side.word(peer_st(you=you)))
    assert wait(lambda: rig.session.peer_st() is not None and rig.session.peer_st().you == you)
    rig.endpoint_tick(15)


def test_a_mismatch_that_appeared_in_the_peer_st_is_said_once(inviter):
    """Цена ошибки: сервер сменил публичный адрес, а записанный собственный адрес прежний — пользователи получают
    конфиги со старым адресом, и администратору никто не говорит."""
    inviter.run()
    peer, side, _ = inviter.open(st=peer_st(you=OWN))
    inviter.endpoint_tick(15)
    assert _differs(inviter) == []
    _say_you(inviter, peer, side, SEEN)
    _say_you(inviter, peer, side, SEEN)
    got = _differs(inviter)
    assert len(got) == 1, f"расхождение сказано {len(got)} раз"
    assert got[0].variant == "pair"
    assert got[0].fields["seen"] == SEEN and got[0].fields["own"] == OWN and got[0].fields.get("peer") == PEER


def test_a_mismatch_from_the_start_is_never_said(inviter):
    """Цена ошибки: сервер за NAT площадки (адрес для пользователей — имя, видят его с другого) получает
    уведомление при каждом сопряжении, хотя так было всегда."""
    inviter.run()
    peer, side, _ = inviter.open(st=peer_st(you=SEEN))
    inviter.endpoint_tick(15)
    _say_you(inviter, peer, side, SEEN)
    assert _differs(inviter) == []


def test_an_empty_you_compares_nothing(inviter):
    """Цена ошибки: вторая сторона без свежего рукопожатия («не вижу») порождает «адрес отличается»."""
    inviter.run()
    peer, side, _ = inviter.open(st=peer_st(you=OWN))
    inviter.endpoint_tick(15)
    _say_you(inviter, peer, side, "")
    assert _differs(inviter) == []


def test_a_gateway_mismatch_that_appeared_is_said_once_as_gateway(inviter):
    """Цена ошибки: шлюз достучался до сервера по новому адресу, а записан прежний — и администратор не знает."""
    inviter.session.gw_seen(1, OWN)
    inviter.endpoint_tick(15)
    inviter.session.gw_seen(1, SEEN)
    inviter.endpoint_tick(15)
    inviter.session.gw_seen(1, SEEN)
    inviter.endpoint_tick(15)
    got = _differs(inviter)
    assert len(got) == 1, f"расхождение со слов шлюза сказано {len(got)} раз"
    assert got[0].variant == "gateway"
    assert got[0].fields["gateway"]["id"] == 1 and got[0].fields["seen"] == SEEN and got[0].fields["own"] == OWN


def test_the_said_mark_is_shared_by_the_pair_and_the_gateway(inviter):
    """Цена ошибки: об одном адресе администратор получает два уведомления — от второго сервера и от шлюза."""
    inviter.run()
    peer, side, _ = inviter.open(st=peer_st(you=OWN))
    inviter.endpoint_tick(15)
    _say_you(inviter, peer, side, SEEN)
    assert len(_differs(inviter)) == 1
    inviter.session.gw_seen(1, OWN)
    inviter.endpoint_tick(15)
    inviter.session.gw_seen(1, SEEN)
    inviter.endpoint_tick(15)
    assert len(_differs(inviter)) == 1, "о том же адресе сказано второй раз со слов шлюза"


def test_gw_seen_without_a_field_changes_nothing(inviter):
    """Цена ошибки: снимок шлюза без поля (рукопожатие не свежее) читается как «адрес пропал»."""
    inviter.session.gw_seen(1, OWN)
    inviter.endpoint_tick(15)
    inviter.session.gw_seen(1, None)
    inviter.endpoint_tick(15)
    assert _differs(inviter) == []


def test_gw_seen_without_a_pair_does_nothing(tmp_path):
    """Цена ошибки: сервер без пары шлёт «собственный адрес отличается» по снимкам шлюзов (это дело пары)."""
    rig = make(tmp_path)
    rig.unpaired()
    rig.session.gw_seen(1, OWN)
    rig.endpoint_tick(15)
    rig.session.gw_seen(1, SEEN)
    rig.endpoint_tick(15)
    assert _differs(rig) == []
