"""Локальные подсети за шлюзом (`lan_nets`) и VPN-транзит (`lan_mode`): годные записываются весь список слота,
каждая не взятая — с кодом и полями для слов; пересечения с подсетями сервера (пространство), пользователей и
линков — отказ, та же подсеть у другого шлюза — не конфликт (у каждого слота свой адрес в туннеле); правка тут же
ставит таблицу адресов в туннеле и таблицу слота; отказы `lan_needed`, `lan_refused`, `no_slot`.

Цена ошибки: опечатка в сообщении стирает весь список подсетей слота; подсеть пользователей или линка берётся
как сеть за шлюзом — сервер начинает уводить в линк трафик собственных пользователей; две подсети слота с одним
адресом в туннеле — одна из них молча не видна; отказ без кода — бот промолчит или скажет не то; VPN-транзит
включается без подсети и шлюз не находит своего адреса; правка ждёт такта, и человек не видит итога.
"""
from __future__ import annotations

import pytest

from awgbot.agent.slots import model as m
from awgbot.proto.errors import ApiError

from .._make import link_name, why
from ._make import SPACE, entries_of, entry, image, lan_puts, policy_slots, twin


def _slot(w, n=1, **kw):
    w.usable_slot(n, **kw)
    w.trail.clear()


def _put(w, slot, text):
    with w.admin_acts():
        return w.slots.lan_nets(slot, text)


# ── что берётся и что нет ────────────────────────────────────────────────────

def test_good_subnets_are_written_and_each_refused_one_has_its_code(w):
    _slot(w)
    got = _put(w, 1, "192.168.1.0/24, 198.51.100.0/24; foo fd00::/64 172.16.0.0/12 192.168.5.7/32 "
                     "10.8.0.0/25 10.99.99.0/30 192.168.1.128/25 10.241.5.0/24")
    assert got.kept == ["192.168.1.0/24"]
    assert entries_of(got.refused) == [
        ("198.51.100.0/24", "public"), ("foo", "format"), ("fd00::/64", "ipv6"), ("172.16.0.0/12", "wide"),
        ("192.168.5.7/32", "host"), ("10.8.0.0/25", "users"), ("10.99.99.0/30", "link"),
        ("192.168.1.128/25", "overlap"), ("10.241.5.0/24", "reserved")], "не тот код или не тот порядок отказов"
    assert w.slots.get(1).lan_subnets == ["192.168.1.0/24"]
    assert [(t.real, t.twin) for t in got.twins] == [("192.168.1.0/24", twin(1, "192.168.1.0/24"))]


def test_a_reserved_subnet_names_the_space(w):
    """Подсеть внутри служебного пространства — `reserved`, `other` — пространство: слова «смени подсеть»."""
    _slot(w)
    got = _put(w, 1, "192.168.1.0/24 10.240.7.0/24")
    [r] = got.refused
    assert (r.entry, r.why, r.other) == ("10.240.7.0/24", "reserved", SPACE)


def test_an_overlap_within_the_list_names_no_other_subnet(w):
    """Пересечение с подсетью того же списка — `overlap` без `other` (как в 4.2.0: «пересекается с другой подсетью
    в списке»); `twin` и `reserved` называют, с чем, — у них слова «смени подсеть» зависят от другой стороны."""
    _slot(w)
    got = _put(w, 1, "192.168.1.0/24 192.168.1.128/25 192.168.1.0/24")
    assert [(r.entry, r.why, r.other, r.twin, r.other_twin) for r in got.refused] == [
        ("192.168.1.128/25", "overlap", None, None, None), ("192.168.1.0/24", "overlap", None, None, None)]
    assert got.kept == ["192.168.1.0/24"], "повтор подсети в пачке записан дважды"


def test_a_twin_clash_names_both_subnets_and_both_tunnel_addresses(w):
    """192.168.1.0/24 и 10.10.1.0/24 у одного слота дали бы один адрес в туннеле — вторая не берётся."""
    _slot(w)
    got = _put(w, 1, "192.168.1.0/24 10.10.1.0/24")
    assert got.kept == ["192.168.1.0/24"]
    [r] = got.refused
    assert (r.entry, r.why, r.other) == ("10.10.1.0/24", "twin", "192.168.1.0/24")
    assert (r.twin, r.other_twin) == (twin(1, "10.10.1.0/24"), twin(1, "192.168.1.0/24"))


def test_a_nested_twin_clash_is_a_clash(w):
    """192.168.0.0/22 накрывает в туннеле адрес 10.0.2.0/24 — пересечение вложенностью."""
    _slot(w)
    got = _put(w, 1, "192.168.0.0/22 10.0.2.0/24")
    assert entries_of(got.refused) == [("10.0.2.0/24", "twin")]


def test_twin_neighbours_are_fine(w):
    _slot(w)
    got = _put(w, 1, "192.168.0.0/23 10.0.2.0/24")
    assert got.kept == ["192.168.0.0/23", "10.0.2.0/24"] and got.refused == []


def test_more_than_the_limit_is_refused_by_count(w):
    _slot(w)
    nets = " ".join(f"192.168.{n}.0/24" for n in range(m.LAN_SUBNETS_MAX + 1))
    got = _put(w, 1, nets)
    assert len(got.kept) == m.LAN_SUBNETS_MAX
    assert [r.why for r in got.refused] == ["many"], "лишняя подсеть отказана не по числу"


def test_the_message_is_the_whole_list(w):
    """Присланное — весь список слота: прежние подсети, которых нет в сообщении, уходят."""
    _slot(w, lan=["192.168.1.0/24"])
    got = _put(w, 1, "192.168.2.0/24")
    assert got.kept == ["192.168.2.0/24"]
    assert w.slots.get(1).lan_subnets == ["192.168.2.0/24"]


def test_the_same_subnet_behind_two_gateways_is_no_conflict(w):
    """Снаружи шлюза сеть одна и та же, в туннеле — у каждого слота свой адрес."""
    _slot(w, 1, lan=["192.168.1.0/24"])
    w.usable_slot(2)
    got = _put(w, 2, "192.168.1.0/24")
    assert got.kept == ["192.168.1.0/24"] and got.refused == []
    assert [t.twin for t in got.twins] == [twin(2, "192.168.1.0/24")]
    assert twin(2, "192.168.1.0/24") != twin(1, "192.168.1.0/24")


def test_nothing_good_keeps_the_list_and_says_why(w):
    _slot(w, lan=["192.168.1.0/24"])
    with w.admin_acts():
        with pytest.raises(ApiError) as e:
            w.slots.lan_nets(1, "198.51.100.0/24 foo fd00::/64")
    assert why(e) == ("failed", m.LAN_REFUSED)
    got = entries_of(e.value.data["refused"])
    assert got == [("198.51.100.0/24", "public"), ("foo", "format"), ("fd00::/64", "ipv6")], \
        "отказы не по порядку присланного"
    assert w.slots.get(1).lan_subnets == ["192.168.1.0/24"], "опечатка стёрла список"
    assert lan_puts(w) == [], "отказанная правка поставила таблицу"


def test_a_refusal_of_everything_names_the_first_three_and_a_partial_success_names_all(w):
    """`lan_refused` несёт первые три отказа (их и показывает экран), `LanPut.refused` при успехе — все."""
    _slot(w, lan=["192.168.1.0/24"])
    bad = "198.51.100.0/24 foo fd00::/64 192.168.5.7/32 10.8.0.0/25"
    with w.admin_acts():
        with pytest.raises(ApiError) as e:
            w.slots.lan_nets(1, bad)
    assert [r for _e, r in entries_of(e.value.data["refused"])] == ["public", "format", "ipv6"]
    got = _put(w, 1, "192.168.2.0/24 " + bad)
    assert [r.why for r in got.refused] == ["public", "format", "ipv6", "host", "users"]


@pytest.mark.parametrize("text", ["", "—"])
def test_clearing_without_transit_removes_all(w, text):
    _slot(w, lan=["192.168.1.0/24"])
    got = _put(w, 1, text)
    assert (got.kept, got.refused, got.twins) == ([], [], [])
    assert w.slots.get(1).lan_subnets == []


@pytest.mark.parametrize("text", ["", "—"])
def test_clearing_under_transit_is_refused(w, text):
    _slot(w, lan=["192.168.1.0/24"], lan_mode=True)
    with w.admin_acts():
        with pytest.raises(ApiError) as e:
            w.slots.lan_nets(1, text)
    assert why(e) == ("failed", m.LAN_NEEDED)
    assert w.slots.get(1).lan_subnets == ["192.168.1.0/24"]


def test_subnets_of_a_missing_slot_are_refused(w):
    _slot(w)
    with w.admin_acts():
        with pytest.raises(ApiError) as e:
            w.slots.lan_nets(5, "192.168.1.0/24")
    assert why(e) == ("failed", m.NO_SLOT)


def test_a_repeated_edit_gives_the_same_answer(w):
    _slot(w)
    first = _put(w, 1, "192.168.1.0/24 10.10.1.0/24")
    second = _put(w, 1, "192.168.1.0/24 10.10.1.0/24")
    assert first == second
    assert w.slots.get(1).lan_subnets == ["192.168.1.0/24"]


# ── правка ставит таблицы сразу ──────────────────────────────────────────────

def test_the_edit_puts_the_tunnel_table_and_the_slot_table_at_once(w):
    _slot(w)
    _put(w, 1, "192.168.1.0/24")
    puts = lan_puts(w)
    assert puts, "таблица адресов в туннеле ждёт такта"
    assert image(puts[-1]) == {entry(1, "192.168.1.0/24")}
    assert str(puts[-1]["space"]) == SPACE
    assert 1 in policy_slots(w), "таблица слота не поставлена вместе с адресами"


def test_a_table_that_did_not_go_in_keeps_the_subnets_and_names_the_refusal(w):
    _slot(w)
    w.host_refuse("route.lanmap_put", "failed", why="exit", detail="DUMMY nft refused")
    got = _put(w, 1, "192.168.1.0/24")
    assert got.kept == ["192.168.1.0/24"]
    assert w.slots.get(1).lan_subnets == ["192.168.1.0/24"], "отказ таблицы откатил подсети"
    assert w.slots.lan(1).space.table_error != "", "отказ установки таблицы не назван"


def test_a_slot_of_another_line_has_its_subnets_written(w):
    """Решение для «голой карточки» записывается и уйдёт, когда шлюз придёт с линией сервера."""
    w.transfer_slot(1)
    w.trail.clear()
    got = _put(w, 1, "192.168.1.0/24")
    assert got.kept == ["192.168.1.0/24"]
    assert w.slots.get(1).lan_subnets == ["192.168.1.0/24"]


# ── VPN-транзит ──────────────────────────────────────────────────────────────

def test_transit_needs_a_subnet(w):
    _slot(w)
    with w.admin_acts():
        with pytest.raises(ApiError) as e:
            w.slots.lan_mode(1, True)
    assert why(e) == ("failed", m.LAN_NEEDED)
    assert w.slots.get(1).lan_mode is False


def test_transit_is_written_and_switched_off_again(w):
    _slot(w, lan=["192.168.1.0/24"])
    with w.admin_acts():
        w.slots.lan_mode(1, True)
    assert w.slots.get(1).lan_mode is True
    with w.admin_acts():
        w.slots.lan_mode(1, False)
    assert w.slots.get(1).lan_mode is False


def test_transit_takes_its_first_subnet_with_it(w):
    """Подсеть и режим одной записью; одна своя заменяется, из нескольких ни одна не трогается; выключение убирает её же."""
    _slot(w)
    with w.admin_acts():
        w.slots.lan_mode(1, True, "192.168.1.0/24")
    row = w.slots.get(1)
    assert (row.lan_mode, row.lan_subnets) == (True, ["192.168.1.0/24"])
    with w.admin_acts():
        w.slots.lan_mode(1, True, "192.168.2.0/24")
        assert w.slots.get(1).lan_subnets == ["192.168.2.0/24"]
        w.slots.lan_mode(1, False, "192.168.1.0/24")
        assert w.slots.get(1).lan_subnets == ["192.168.2.0/24"], "чужую подсеть выключение не убирает"
        w.slots.lan_mode(1, False, "192.168.2.0/24")
        assert w.slots.get(1).lan_subnets == []
        w.slots.lan_nets(1, "192.168.1.0/24 192.168.2.0/24")
        w.slots.lan_mode(1, True, "192.168.3.0/24")
        w.slots.lan_mode(1, False, "192.168.1.0/24")
    assert w.slots.get(1).lan_subnets == ["192.168.1.0/24", "192.168.2.0/24"]


def test_transit_with_an_unfit_subnet_changes_nothing(w):
    _slot(w)
    with w.admin_acts():
        with pytest.raises(ApiError) as e:
            w.slots.lan_mode(1, True, "10.8.0.0/25")
    assert why(e) == ("failed", m.LAN_REFUSED) and e.value.data["refused"][0]["why"] == "users"
    row = w.slots.get(1)
    assert (row.lan_mode, row.lan_subnets) == (False, [])


def test_a_check_sorts_like_the_write_and_writes_nothing(w):
    _slot(w)
    text = "192.168.1.0/24 foo 10.8.0.0/25 10.241.5.0/24 192.168.1.128/25"
    with w.admin_acts():
        got = w.slots.lan_check(1, text)
        assert w.slots.get(1).lan_subnets == []
        put = w.slots.lan_nets(1, text)
    assert (got.kept, got.refused) == (put.kept, put.refused)


def test_switching_transit_off_needs_no_subnet(w):
    _slot(w)
    with w.admin_acts():
        w.slots.lan_mode(1, False)
    assert w.slots.get(1).lan_mode is False


def test_transit_of_a_missing_slot_is_refused(w):
    _slot(w)
    with w.admin_acts():
        with pytest.raises(ApiError) as e:
            w.slots.lan_mode(4, False)
    assert why(e) == ("failed", m.NO_SLOT)


def test_the_slot_link_is_the_one_named_to_the_slot_table(w):
    _slot(w, 2, lan=["192.168.1.0/24"])
    _put(w, 2, "192.168.2.0/24")
    routes = [a["route"] for a in w.trail.of("policy.put") if int(a["route"].slot) == 2]
    assert routes and all(str(r.link) == link_name(2) for r in routes)
