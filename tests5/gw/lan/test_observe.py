"""Шаг такта монитора `observe` и чтения VPN-транзита: апстрим по статистике резолвера, состояние, рецепт роутера.

Цена ошибки: ради проверки апстрима шлюз раз в такт спрашивает наружу — маячок; ночной простой (запросов нет)
переворачивает отказ в «работает» или наоборот; экран VPN-транзита показывает старую дату списков, хотя канал
привёз новые; рецепт роутера называет не ту подсеть.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.agent.wire.gwchan.link import feeds_hash
from awgbot.core.iface.model import LinkAddrs
from tests5.kit import T0, FakeClock

from ._make import (DOMAINS, LAN4, LAN_ADDR, LAN_IF, NETS, Scene, at_of, check, handler, lan_stand, lists_word, moment,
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
    st, scene, _ = lan_stand(tmp_path, Scene(FakeClock(), lan_mode=False))
    transit, _ = st.api.observe(probe(scene))
    assert transit is None and st.api.state() is None, "VPN-транзит выключен — а состояние есть"


def test_the_lists_date_is_the_later_of_the_helper_and_the_channel(tmp_path):
    clock = FakeClock()
    scene = Scene(clock)
    older = moment(T0 - timedelta(days=1))
    scene.lists_state = scene.lists_state.__class__(updated_at=older, domains=2, nets=2, ok=True,       # type: ignore[arg-type]
                                                    source="net", own_vpn=0, own_ru=0, own_sync=True,
                                                    lists_helper=True)
    st, scene, part = lan_stand(tmp_path, scene)
    handler(part, "lists")(lists_word())
    handler(part, "lists_ok")(server_word("lists_ok", {"hash": feeds_hash(DOMAINS, NETS)}))     # сервер подтвердил
    transit, _ = st.api.observe(probe())
    assert transit is not None and at_of(transit.updated_at) == T0, "дата списков — не позднее из двух"
    clock.shift(hours=2)
    newer = moment(clock.now())
    scene.lists_state = scene.lists_state.__class__(updated_at=newer, domains=2, nets=2, ok=True,       # type: ignore[arg-type]
                                                    source="net", own_vpn=0, own_ru=0, own_sync=True,
                                                    lists_helper=True)
    transit, _ = st.api.observe(probe())
    assert transit is not None and at_of(transit.updated_at) == clock.now()


def test_the_router_recipe_names_the_subnet_and_the_gateway_address(tmp_path):
    st, _, _ = lan_stand(tmp_path)
    got = st.api.router()
    assert (got.net, got.addr) == (LAN4, LAN_ADDR)


def test_the_gateway_names_where_it_stands_the_default_route_first(tmp_path):
    st, scene, _ = lan_stand(tmp_path)
    links = (LinkAddrs("lo", ("127.0.0.1/8",)), LinkAddrs("awg-up", ("10.8.0.9/32",)), LinkAddrs("docker0", ("172.17.0.1/16",)),
             LinkAddrs("eth1", ("192.168.77.3/24",)), LinkAddrs(LAN_IF, (LAN_ADDR + "/24",)))
    scene.host.reset("iface.addrs_all").answer_with("iface.addrs_all", lambda: links)
    assert [(s.net, s.addr) for s in st.api.router().seats] == [(LAN4, LAN_ADDR), ("192.168.77.0/24", "192.168.77.3")]
    scene.host.reset("iface.addrs_all").refuse("iface.addrs_all", "unavailable")
    assert st.api.router().seats is None, "не прочитано — не «нигде не стоит»"


def test_a_subnet_that_is_not_here_is_the_only_thing_said(tmp_path):
    """Скрипт остановился на подсети: резолвера, списков и таблицы он не ставил — «не найдено» про них не говорится."""
    st, scene, _ = lan_stand(tmp_path)
    _helper(scene, False)
    scene.resolver, scene.lan_table, scene.addr_on, scene.lan_addrs = "inactive", False, LAN_IF, ("192.168.99.5/24",)
    transit, checks = st.api.observe(probe(lan_fail="lan_no_addr", lan_if=None))
    assert [(c.code, c.ok, c.note.names) for c in checks] == [("transit", False, ("lan_no_addr",))]
    assert transit is not None and st.api.state() == transit, "режим включён — экран это видит"


# ── помощник списков, непрочитанные счётчики, порядок «прочитал — записал» ────

def _helper(scene, present: bool) -> None:
    from dataclasses import replace
    scene.lists_state = replace(scene.lists_state, lists_helper=present)


def test_a_missing_lists_helper_is_red_every_tick_while_the_channel_carries_the_feeds(tmp_path):
    """Канал жив и возит фиды, своя задача молчит, а помощник пропал — проверка красная тем же тактом: по признаку
    службы хоста, а не по памяти о провале своей задачи (её не было)."""
    st, scene, part = lan_stand(tmp_path, Scene(FakeClock(), online=True))
    handler(part, "lists")(lists_word())
    _, checks = st.api.observe(probe())
    assert "lists_script" not in [c.code for c in checks], "помощник на месте — а проверка про него есть"
    _helper(scene, False)
    _, checks = st.api.observe(probe())
    got = check(checks, "lists_script")
    assert got.ok is False and got.note is not None and got.note.code == "absent"


def test_a_returned_lists_helper_clears_the_check_at_the_next_tick(tmp_path):
    """Кнопка нажата без помощника (провал «помощника нет»), потом «🚑 Восстановить» его вернул — проверка снята
    следующим тактом, а не новой сменой фидов или ручным обновлением."""
    scene = Scene(FakeClock(), online=False)
    scene.refuse("lan.lists_refresh", "unavailable", "script")
    st, scene, _ = lan_stand(tmp_path, scene)
    _helper(scene, False)
    assert st.api.lists_refresh().why == "no_helper"
    _, checks = st.api.observe(probe())
    assert check(checks, "lists_script").ok is False
    _helper(scene, True)
    _, checks = st.api.observe(probe())
    assert "lists_script" not in [c.code for c in checks], "помощник вернулся — а проверка держится по памяти"


def test_an_unread_lists_state_is_an_unknown_helper_and_unknown_counts(tmp_path):
    """Служба хоста не отдала итог списков: помощник «не проверено», счётчики списков — «не прочитано» (`None`), а
    не «списков нет» нулями."""
    st, scene, _ = lan_stand(tmp_path)
    scene.refuse("lan.lists_state", "failed", "read")
    transit, checks = st.api.observe(probe())
    assert check(checks, "lists_script").ok is None and check(checks, "lists").ok is None
    assert transit is not None and (transit.domains, transit.nets) == (None, None), transit
    assert st.api.state() == transit, "непрочитанные счётчики записаны иначе, чем отданы"


def test_an_unread_lan_table_leaves_the_router_packets_unknown(tmp_path):
    st, scene, _ = lan_stand(tmp_path)
    scene.lan_pkts = 7
    transit, _ = st.api.observe(probe())
    assert transit is not None and transit.lan_pkts == 7
    scene.refuse("fw.gw_lan_table", "failed", "exit")
    transit, _ = st.api.observe(probe())
    assert transit is not None and transit.lan_pkts is None, "таблица не прочитана — а пакетов с роутера «0»"
    assert st.api.state() is not None and st.api.state().lan_pkts is None


def test_read_counts_stay_numbers(tmp_path):
    st, scene, _ = lan_stand(tmp_path)
    from dataclasses import replace
    scene.lists_state = replace(scene.lists_state, domains=0, nets=3)
    transit, _ = st.api.observe(probe())
    assert transit is not None and (transit.domains, transit.nets) == (0, 3)


def test_the_tick_step_calls_the_host_before_its_own_write(tmp_path):
    """Сначала читай, потом пиши: пока шаг ждёт службу хоста (перевыставление, таблица, итог списков), замок записи
    базы не держится — его ждали бы слова канала и действия бота."""
    from ._make import watch_tx
    st, scene, _ = lan_stand(tmp_path)
    watch_tx(st, scene)
    st.api.observe(probe())
    scene.addr_on = "br0"                                       # переезд — шаг перевыставляет обвязку
    st.api.observe(probe())
    scene.lan_table = False                                     # таблицу снесли — тоже
    st.api.observe(probe())
    assert scene.ops() and scene.under_tx == [], f"служба хоста позвана внутри транзакции: {scene.under_tx}"
