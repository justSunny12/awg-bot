"""Шаг такта монитора `observe` и чтения VPN-транзита: апстрим по статистике резолвера, состояние, рецепт роутера.

Цена ошибки: ради проверки апстрима шлюз раз в такт спрашивает наружу — маячок; ночной простой (запросов нет)
переворачивает отказ в «работает» или наоборот; экран VPN-транзита показывает старую дату списков, хотя канал
привёз новые; рецепт роутера называет не ту подсеть.
"""
from __future__ import annotations

from datetime import timedelta

from awgbot.agent.wire.gwchan.link import feeds_hash
from tests5.kit import T0, FakeClock

from ._make import (DOMAINS, LAN4, LAN_ADDR, NETS, Scene, at_of, check, handler, lan_stand, lists_word, moment,
                    probe, server_word)


def _upstream(st, scene, sent, failed):
    scene.stats(sent, failed)
    _, checks = st.api.observe(probe())
    return check(checks, "upstream").ok


def test_the_upstream_is_judged_by_the_resolver_statistic_and_silence_keeps_the_verdict(tmp_path):
    st, scene, _ = lan_stand(tmp_path)
    assert _upstream(st, scene, 100, 2) is True
    assert _upstream(st, scene, 100, 9) is False, "отказы растут без отправок — а апстрим «работает»"
    for _ in range(3):
        assert _upstream(st, scene, 100, 9) is False, "простой перевернул отказ в «работает»"
    assert _upstream(st, scene, 150, 9) is True, "отправки пошли — а отказ держится"
    for _ in range(3):
        assert _upstream(st, scene, 150, 9) is True, "простой перевернул «работает» в отказ"


def test_the_upstream_is_judged_without_asking_outside(tmp_path):
    st, scene, _ = lan_stand(tmp_path)
    _upstream(st, scene, 100, 2)
    assert "dns.upstreams" in scene.ops(), "апстрим судят не по статистике резолвера"


def test_observe_gives_checks_of_its_group_and_remembers_the_state(tmp_path):
    st, scene, _ = lan_stand(tmp_path)
    transit, checks = st.api.observe(probe())
    assert transit is not None and checks and all(c.group == "lan" for c in checks)
    assert st.api.state() == transit, "чтение не отдаёт последний такт"
    assert transit.subnet == LAN4 and transit.addr == LAN_ADDR


def test_transit_off_is_none(tmp_path):
    st, _, _ = lan_stand(tmp_path, Scene(FakeClock(), lan_mode=False))
    transit, _ = st.api.observe(probe())
    assert transit is None and st.api.state() is None, "VPN-транзит выключен — а состояние есть"


def test_the_lists_date_is_the_later_of_the_helper_and_the_channel(tmp_path):
    clock = FakeClock()
    scene = Scene(clock)
    older = moment(T0 - timedelta(days=1))
    scene.lists_state = scene.lists_state.__class__(updated_at=older, domains=2, nets=2, ok=True,       # type: ignore[arg-type]
                                                    source="net", own_vpn=0, own_ru=0, own_sync=True)
    st, scene, part = lan_stand(tmp_path, scene)
    handler(part, "lists")(lists_word())
    handler(part, "lists_ok")(server_word("lists_ok", {"hash": feeds_hash(DOMAINS, NETS)}))     # сервер подтвердил
    transit, _ = st.api.observe(probe())
    assert transit is not None and at_of(transit.updated_at) == T0, "дата списков — не позднее из двух"
    clock.shift(hours=2)
    newer = moment(clock.now())
    scene.lists_state = scene.lists_state.__class__(updated_at=newer, domains=2, nets=2, ok=True,       # type: ignore[arg-type]
                                                    source="net", own_vpn=0, own_ru=0, own_sync=True)
    transit, _ = st.api.observe(probe())
    assert transit is not None and at_of(transit.updated_at) == clock.now()


def test_the_router_recipe_names_the_subnet_and_the_gateway_address(tmp_path):
    st, _, _ = lan_stand(tmp_path)
    got = st.api.router()
    assert (got.net, got.addr) == (LAN4, LAN_ADDR)
