"""Свой адрес, адрес второго сервера и такт надзора.

Цена ошибки: «не определился» показан как «адреса нет» — надзор кричит о чужой записи, а экран — «запись не здесь»;
резолвер дёргается на каждый экран и такт (и выглядит маячком); упавший резолв затирает последний известный адрес —
возврат записи «на себя» идёт в никуда; чтение экрана, пишущее в базу, — каждый показ экрана будит журнал и пакет;
такт надзора, сам идущий в сеть, ходит к серверам имён мимо срока строки автомата и без сдвига.
"""
from __future__ import annotations

from typing import Any

from awgbot.agent.reserve.pair.store.model import Peer
from awgbot.agent.reserve.record.model import OWN_IP_RETRY_S, OWN_IP_TTL_S, WATCH_S
from awgbot.agent.reserve.record.table_model import WatchTick
from tests5.kit import T0
from tests5.reserve.record._make import FOREIGN, NAME, NEW, OWN, PEER, PEER_HOST


def _resolves(rig, host: str) -> int:
    return sum(1 for args in rig.resolve.calls if args[0] == host)


# ── свой адрес ───────────────────────────────────────────────────────────────
def test_the_own_address_is_resolved_from_the_own_host(rig):
    assert rig.record.own_ip() == OWN
    assert _resolves(rig, NAME) == 1
    assert all(0 < args[1] <= 3 for args in rig.resolve.calls), "резолв своего адреса дольше 3 с"


def test_an_address_as_the_own_host_is_taken_as_it_is(rig):
    rig.address_host(NEW)
    assert rig.record.own_ip() == NEW
    assert rig.resolve.calls == [], "адрес вместо имени ушёл резолверу"


def test_the_own_address_is_resolved_not_more_often_than_its_ttl(rig):
    assert rig.record.own_ip() == OWN and rig.record.own_ip() == OWN
    assert _resolves(rig, NAME) == 1, "резолвер дёргается на каждое чтение"
    rig.advance(OWN_IP_TTL_S - 1)
    rig.record.own_ip()
    assert _resolves(rig, NAME) == 1
    rig.advance(2)
    rig.system[NAME] = [NEW]
    assert rig.record.own_ip() == NEW
    assert _resolves(rig, NAME) == 2, "после срока памяти адрес не перечитан"


def test_an_unresolved_own_address_without_a_previous_one_is_none(rig):
    rig.system.pop(NAME)
    assert rig.record.own_ip() is None, "«не определился» — не адрес"


def test_an_unresolved_own_address_is_retried_after_the_short_pause(rig):
    rig.system.pop(NAME)
    rig.record.own_ip()
    rig.record.own_ip()
    assert _resolves(rig, NAME) == 1, "неудачный резолв повторяется на каждое чтение"
    rig.advance(OWN_IP_RETRY_S + 1)
    rig.system[NAME] = [OWN]
    assert rig.record.own_ip() == OWN
    assert _resolves(rig, NAME) == 2


def test_a_failed_resolve_falls_back_to_the_last_success_of_the_automaton_row(rig):
    rig.own_seen(OWN)
    rig.system.pop(NAME)
    assert rig.record.own_ip() == OWN, "упавший резолв затёр последний известный адрес"


def test_reading_the_own_address_writes_nothing(rig):
    before = rig.changes()
    rig.record.own_ip()
    rig.system.pop(NAME)
    rig.advance(OWN_IP_TTL_S + 1)
    rig.record.own_ip()
    assert rig.changes() == before, "чтение своего адреса пишет в базу (новый адрес кладёт переход автомата)"


def test_reading_the_own_address_touches_no_provider_and_no_zone_server(rig):
    rig.record.own_ip()
    assert rig.http.calls == [] and rig.net.asked == []


# ── адрес второго сервера ────────────────────────────────────────────────────
def test_the_peer_address_is_its_own_address_from_st(rig):
    rig.peer_says(host=PEER)
    assert rig.record.peer_ip() == PEER


def test_a_peer_name_in_st_is_resolved(rig):
    rig.peer_says(host=PEER_HOST)
    assert rig.record.peer_ip() == PEER
    assert _resolves(rig, PEER_HOST) == 1


def test_an_unknown_peer_address_is_none(rig):
    """Второй сервер не говорил, его имя не разрешается, адреса пары нет — «не определился», не «адреса нет»."""
    assert rig.record.peer_ip() is None
    rig.peer_says(host="nowhere.example.org")
    assert rig.record.peer_ip() is None


def test_reading_the_peer_address_writes_nothing(rig):
    rig.peer_says(host=PEER_HOST)
    before = rig.changes()
    rig.record.peer_ip()
    assert rig.changes() == before


# ── такт надзора ─────────────────────────────────────────────────────────────
def _watch_ticks(rig) -> list[object]:
    return [e.body for e in rig.toy_log if e.kind == "tick:record_watch"]


def test_the_watch_tick_is_an_event_to_the_automaton_and_does_not_touch_the_network(rig):
    rig.record.watch_tick()
    assert "tick:record_watch" in rig.record_events(), "такт надзора не дошёл до автомата"
    assert rig.http.calls == [] and rig.net.asked == [] and rig.resolve.calls == [], \
        "такт надзора сам ходит в сеть — проба ставится переходом действием"
    if rig.toy:
        (body,) = _watch_ticks(rig)
        assert isinstance(body, WatchTick)


def test_the_watch_tick_is_due_after_its_period(rig):
    rig.record.watch_tick()
    rig.advance(WATCH_S * 2)
    rig.record.watch_tick()
    if rig.toy:
        last = _watch_ticks(rig)[-1]
        assert last == WatchTick(due=True), "после двух периодов надзор не «пора»"
    assert rig.record_events().count("tick:record_watch") == 2


# ── свой адрес — собственный адрес сервера, не имя записи ────────────────────
def test_the_own_address_is_resolved_from_the_own_host_not_from_the_record_name(rig):
    rig.self_host[0] = "self.example.org"
    rig.system["self.example.org"] = [NEW]
    assert rig.record.own_ip() == NEW, "свой адрес взят из имени записи — возврат увёл бы запись на её же адрес"
    assert _resolves(rig, NAME) == 0


# ── адрес второго сервера, пока её `st` нет ──────────────────────────────────
def _pair_peer(host: str) -> Peer:
    fields: dict[str, Any] = dict(name="Beta", host=host, link="awgpair0", cidr="10.255.255.0/30", pair_port=51900,
                                  peer_port=51901, role="inviter", bot="beta_bot",
                                  created=T0.isoformat(timespec="seconds"))
    return Peer(**fields)


def test_without_st_the_peer_address_is_the_one_of_the_pair_row(rig):
    rig.pair_peer[0] = _pair_peer(PEER_HOST)
    assert rig.record.peer_ip() == PEER
    assert _resolves(rig, PEER_HOST) == 1


def test_the_address_from_st_wins_over_the_pair_row(rig):
    rig.pair_peer[0] = _pair_peer(FOREIGN)
    rig.peer_says(host=PEER)
    assert rig.record.peer_ip() == PEER, "адрес из строки пары главнее свежего слова второго сервера"


# ── «пора» такта надзора ─────────────────────────────────────────────────────
def test_the_watch_is_not_due_sooner_than_sixty_percent_of_its_period(rig):
    """Такт `Every(WATCH_S)` со сдвигом: соседние такты не ближе 60 % периода — внеочередной раньше этого не «пора»."""
    rig.record.watch_tick()
    rig.advance(WATCH_S * 0.6 - 1)
    rig.record.watch_tick()
    rig.advance(1)
    rig.record.watch_tick()
    assert _watch_ticks(rig) == [WatchTick(due=True), WatchTick(due=False), WatchTick(due=True)]
