"""Живой обход обвязки (`probe`): линк, аплинк, таблица, юнит, проверки группы обвязки и что разошлось.

Цена ошибки: выключенная пересылка ядра не названа — у всех нет транзита при зелёной обвязке; цепочка порта SSH
потеряна — SSH-доступ шлюза путает вход из туннеля со входом снаружи; отказ службы хоста под нагрузкой показан красной
проверкой — «обвязка неисправна» и перевыставление по ложному поводу; чужая политика DROP без прочитанных разрешений
названа «транзит закрыт» — тревога на ровном месте; маскарад к роутеру сочтён разошедшимся без транзита — юнит перезапускается каждые 10 минут; молчание systemd
закешировано как «автозапуск выключен» — тревога висит до перезапуска агента.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.core.fw.model import Forward, ForwardAccept
from awgbot.core.link.model import GwState
from awgbot.core.route.model import DefaultRoute, GwPolicy

from ._make import LINK_ADDR, LINK_IF, NAME, SRV_IP, UNIT, Scene, host_stand, refusal, uplink_text


def _check(probe, code):
    found = [c for c in probe.checks if c.code == code]
    assert len(found) <= 1, f"проверка {code} дважды"
    return found[0] if found else None


def _ok(probe, code):
    c = _check(probe, code)
    assert c is not None, f"проверки {code} нет среди {[x.code for x in probe.checks]}"
    return c.ok


# ── линк ─────────────────────────────────────────────────────────────────────
def test_a_live_link_is_read_from_the_kernel(tmp_path):
    st, scene = host_stand(tmp_path)
    p = st.api.probe()
    assert (p.link.up, p.link.alive, p.link.handshake) == (True, True, "fresh")
    assert (p.link.rx, p.link.tx, p.link.addr, p.link.peer) == (scene.link_rx, scene.link_tx, LINK_ADDR, SRV_IP)
    assert _ok(p, "link") is True
    # маскарад к роутеру — соседи (группа `svc`), не авария обвязки; остальные — группа обвязки
    assert all(c.group == ("svc" if c.code == "router_masq" else "") for c in p.checks), \
        "проверка обвязки вне группы обвязки"
    assert scene.writes() == [], f"живой обход что-то записал: {scene.writes()}"


@pytest.mark.parametrize(("age", "limit", "word", "alive"), [(100, 120, "fresh", True), (200, 120, "stale", False),
                                                             (290, None, "fresh", True), (310, None, "stale", False)])
def test_the_handshake_age_limit_is_the_setting(tmp_path, age, limit, word, alive):
    scene = Scene()
    scene.link_age(age)
    st, _ = host_stand(tmp_path, scene, settings=None if limit is None else {"app.gateway.handshake_max_age": limit})
    p = st.api.probe()
    assert (p.link.handshake, p.link.alive) == (word, alive)


def test_a_link_without_any_handshake_is_never_and_not_alive(tmp_path):
    scene = Scene()
    scene.link_age(None)
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe()
    assert (p.link.handshake, p.link.alive) == ("never", False) and _ok(p, "link") is False


def test_an_unread_link_is_unknown_and_its_check_is_not_red(tmp_path):
    """Ядро не ответило — «не узнать», а не «линк мёртв»: иначе разовый сбой под нагрузкой — тревога и серия."""
    scene = Scene()
    # молчание службы хоста — `unavailable`; `failed` у `iface.show` по договору ядра — «интерфейса в ядре нет»
    scene.fail("iface.show", refusal("iface.show", "unavailable", "connect"), times=5)
    scene.fail("iface.handshake", refusal("iface.handshake", "unavailable", "connect"), times=5)
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe()
    assert p.link.handshake == "unknown"
    assert _ok(p, "link") is None


# ── таблица и пересылка ──────────────────────────────────────────────────────
def test_an_unread_table_is_none_and_its_check_unknown_and_the_probe_does_not_fail(tmp_path):
    scene = Scene()
    scene.fail("fw.gw_table", refusal("fw.gw_table", "failed", "timeout"), times=5)
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe()
    assert p.table is None
    assert _ok(p, "guard") is None


def test_the_table_is_handed_on_as_read(tmp_path):
    st, scene = host_stand(tmp_path)
    p = st.api.probe()
    assert p.table is not None and p.table.present and p.table.router_masq == scene.table.router_masq
    assert scene.ops().count("fw.gw_table") == 1, "таблица прочитана дважды за один обход"


@pytest.mark.parametrize(("forward", "want"), [
    (Forward(policy=None, accepts=()), True),
    (Forward(policy="ACCEPT", accepts=()), True),
    (Forward(policy="DROP", accepts=()), False),
    (Forward(policy="DROP", accepts=(ForwardAccept(dir="in", iface=LINK_IF), ForwardAccept(dir="out", iface=LINK_IF))),
     True),
], ids=["no-chain", "accept", "drop", "drop-with-link-accepts"])
def test_the_forward_policy_verdict_follows_what_was_read(tmp_path, forward, want):
    scene = Scene(forward=forward)
    st, _ = host_stand(tmp_path, scene)
    assert _ok(st.api.probe(), "forward_policy") is want


def test_an_unread_forward_chain_gives_no_verdict(tmp_path):
    """Вердикта о пересылке без прочитанного ответа нет: отказ чтения — не «DROP перекрывает транзит»."""
    scene = Scene(forward=Forward(policy="DROP", accepts=()))
    scene.fail("fw.gw_forward", times=5)
    st, _ = host_stand(tmp_path, scene)
    assert _ok(st.api.probe(), "forward_policy") is None


# ── юнит и автозапуск ────────────────────────────────────────────────────────
def test_the_unit_and_its_autostart_come_from_systemd(tmp_path):
    st, scene = host_stand(tmp_path)
    p = st.api.probe()
    assert (p.plumbing.unit, p.plumbing.enabled, p.plumbing.installed) == ("active", True, True)
    assert {"name": UNIT} in scene.calls("unit.state")


def test_a_disabled_autostart_is_red(tmp_path):
    st, _ = host_stand(tmp_path, Scene(unit_file="disabled"))
    p = st.api.probe()
    assert p.plumbing.enabled is False and _ok(p, "unit") is False


def test_a_refused_unit_read_is_unknown_not_inactive(tmp_path):
    scene = Scene()
    scene.fail("unit.state", times=5)
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe()
    assert p.plumbing.unit == "unknown" and p.plumbing.enabled is None
    assert _ok(p, "unit") is None


def test_a_refused_autostart_read_is_not_cached(tmp_path):
    """Отказ хоста в кэш «автозапуск включён» не кладётся: после него — живой ответ, а не застрявшее «не узнать»."""
    scene = Scene()
    scene.fail("unit.state", times=20)
    st, _ = host_stand(tmp_path, scene)
    assert st.api.probe().plumbing.enabled is None
    scene.mend("unit.state")
    assert st.api.probe().plumbing.enabled is True, "отказ хоста закеширован"


def test_a_silent_systemd_after_a_good_answer_is_not_disabled(tmp_path):
    scene = Scene()
    st, _ = host_stand(tmp_path, scene)
    assert st.api.probe().plumbing.enabled is True
    scene.unit_seq = [""]
    p = st.api.probe()
    assert p.plumbing.enabled is not False, "молчание systemd названо «автозапуск выключен»"
    assert _ok(p, "unit") is not False


def test_an_unread_plumbing_result_is_an_unknown_mark(tmp_path):
    scene = Scene()
    scene.fail("link.gw_state", times=5)
    st, _ = host_stand(tmp_path, scene)
    assert st.api.probe().plumbing.mark == "unknown"


# ── аплинк ───────────────────────────────────────────────────────────────────
def test_the_uplink_names_its_endpoint_and_policy(tmp_path):
    st, scene = host_stand(tmp_path)
    up = st.api.probe().uplink
    assert (up.iface, up.endpoint, up.endpoint_is_ip, up.rule, up.route) == ("awgup", NAME, False, True, True)
    scene.uplink = uplink_text(f"{SRV_IP}:51820")
    assert st.api.probe().uplink.endpoint_is_ip is True


def test_a_missing_uplink_rule_is_red_and_an_unread_policy_unknown(tmp_path):
    scene = Scene(policy=GwPolicy(rule=False, route=True))
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe()
    assert (p.uplink.rule, p.uplink.route) == (False, True) and _ok(p, "uplink_policy") is False
    scene.fail("route.gw_policy", times=5)
    p = st.api.probe()
    assert (p.uplink.rule, p.uplink.route) == (None, None) and _ok(p, "uplink_policy") is None


def test_no_uplink_is_no_interface(tmp_path):
    scene = Scene()
    scene.uplink = None
    st, _ = host_stand(tmp_path, scene)
    assert st.api.probe().uplink.iface is None


# ── маскарад и что разошлось ─────────────────────────────────────────────────
def test_user_masquerade_off_the_default_route_is_stale(tmp_path):
    """OMV собрал bridge: маршрут по умолчанию ушёл на br0, маскарад пользователей остался на end0."""
    scene = Scene(route=DefaultRoute(present=True, dev="br0", via="192.0.2.1"))  # type: ignore[arg-type]
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe()
    assert p.stale.client_masq is True and _ok(p, "client_masq") is False


def test_a_moved_router_is_stale_masquerade(tmp_path):
    scene = Scene(route=DefaultRoute(present=True, dev="end0", via="192.0.2.254"))  # type: ignore[arg-type]
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe()
    assert p.stale.router_masq is True and _ok(p, "router_masq") is False


def test_a_router_masquerade_matching_the_route_is_green_and_not_stale(tmp_path):
    st, _ = host_stand(tmp_path)
    p = st.api.probe()
    assert p.stale == type(p.stale)(), f"разошлось без повода: {p.stale}"
    assert _ok(p, "router_masq") is True and _ok(p, "client_masq") is True


def test_an_unread_default_route_flags_nothing(tmp_path):
    scene = Scene(route=DefaultRoute(present=True, dev="end0", via="192.0.2.254"))  # type: ignore[arg-type]
    scene.fail("route.default_route", times=5)
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe()
    assert (p.stale.client_masq, p.stale.router_masq) == (False, False)
    assert _ok(p, "router_masq") is None


def test_without_transit_there_is_no_router_masquerade_check_and_no_flag(tmp_path):
    scene = Scene(route=DefaultRoute(present=True, dev="end0", via="192.0.2.254"))  # type: ignore[arg-type]
    scene.env = replace(scene.env, lan_mode=False)
    scene.state = replace(scene.state, lan_mode=False)
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe()
    assert _check(p, "router_masq") is None and p.stale.router_masq is False


@pytest.mark.parametrize("mark", ["foreign", "unconfirmed"])
def test_an_unconfirmed_gateway_is_not_flagged_for_the_router(tmp_path, mark):
    """Скрипт выходит до таблицы — перевыставление ничего не поставит."""
    scene = Scene(route=DefaultRoute(present=True, dev="end0", via="192.0.2.254"))  # type: ignore[arg-type]
    scene.state = replace(scene.state, mark=mark)  # type: ignore[arg-type]
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe()
    assert p.stale.router_masq is False
    c = _check(p, "router_masq")
    assert c is None or c.ok is None


def test_a_missing_plumbing_outcome_is_red_and_flagged_even_with_the_right_rule(tmp_path):
    """Файла итога обвязки нет (скрипт не дописал его, файл стёрт) — правило таблицы верное, но подтвердить его
    некому: проверка не пройдена, такт перевыставляет обвязку, и скрипт пишет итог заново. Без флага отметка шлюза
    остаётся «не узнать» до ручного перевыставления."""
    scene = Scene()
    scene.state = GwState(True, False, "unmarked", None, "", None, False, False, None, None, "", None, False, 0, None)
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe()
    c = _check(p, "router_masq")
    assert c is not None and c.ok is False and c.heal is True, c
    assert c.note is not None and c.note.code == "absent", c.note
    assert p.stale.router_masq is True


def test_an_unread_plumbing_outcome_is_unknown_and_not_flagged(tmp_path):
    """Итог не прочитан (служба хоста отказала) — не «нет итога»: перевыставлять по отказу чтения нельзя."""
    scene = Scene()
    scene.fail("link.gw_state", times=20)
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe()
    c = _check(p, "router_masq")
    assert c is not None and c.ok is None and c.heal is False, c
    assert c.note is not None and c.note.code == "unread", c.note
    assert p.stale.router_masq is False


# ── пересылка ядра ───────────────────────────────────────────────────────────
@pytest.mark.parametrize(("ip_forward", "want", "note"), [(True, True, None), (False, False, "off"),
                                                          (None, None, "unread")], ids=["on", "off", "unread"])
def test_the_kernel_forwarding_switch_is_its_own_check(tmp_path, ip_forward, want, note):
    """Пересылка IPv4 выключена — транзита пользователей нет при любой таблице; не прочитана — «не узнать»."""
    scene = Scene(forward=Forward(policy=None, accepts=(), ip_forward=ip_forward))
    st, _ = host_stand(tmp_path, scene)
    c = _check(st.api.probe(), "ip_forward")
    assert c is not None and c.ok is want and c.group == ""
    assert (c.note.code if c.note else None) == note


def test_a_refused_forwarding_read_is_unknown_not_off(tmp_path):
    scene = Scene()
    scene.fail("fw.gw_forward", times=5)
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe()
    assert _ok(p, "ip_forward") is None and _ok(p, "forward_policy") is None
    assert scene.ops().count("fw.gw_forward") == 1, "пересылка прочитана дважды за один обход"


# ── порты SSH в таблице ──────────────────────────────────────────────────────
@pytest.mark.parametrize(("chains", "ports", "flt"), [
    (("ssh_in",), (("input", 2222), ("tunnel_in", 22)), True),
    ((), (("input", 2222), ("tunnel_in", 22)), False),
    (("ssh_in",), (("tunnel_in", 22),), False),
], ids=["filter", "no-ssh_in-chain", "tunnel-only"])
def test_ssh_ports_keep_their_chain_and_the_filter_follows_from_it(tmp_path, chains, ports, flt):
    """Сосед (SSH-доступ шлюза) отличает вход из туннеля от входа снаружи только по цепочке правила."""
    from awgbot.agent.gw.host.model import SshPort
    from awgbot.core.fw.model import GwPort
    scene = Scene()
    scene.table = replace(scene.table, chains=scene.table.chains + chains,
                          ssh_ports=tuple(GwPort(chain=c, port=n) for c, n in ports))
    st, _ = host_stand(tmp_path, scene)
    tab = st.api.probe().table
    assert tab is not None and tab.ssh_ports == tuple(SshPort(c, n) for c, n in ports)
    assert tab.ssh_filter is flt


# ── маскарад к роутеру: условие проверки ─────────────────────────────────────
def test_without_peer_subnets_there_is_no_router_masquerade_check(tmp_path):
    """Проверка — только при VPN-транзите и подсетях других шлюзов вместе (как прежде): без соседей правила к роутеру
    нет по замыслу, и перевыставление каждые 10 минут было бы лечением несуществующего."""
    scene = Scene(route=DefaultRoute(present=True, dev="end0", via="192.0.2.254"))  # type: ignore[arg-type]
    scene.env = replace(scene.env, peer_lan_nets=None)
    st, _ = host_stand(tmp_path, scene)
    p = st.api.probe()
    assert _check(p, "router_masq") is None and p.stale.router_masq is False


def test_a_refused_unit_read_after_a_good_answer_keeps_the_last_autostart(tmp_path):
    scene = Scene()
    st, _ = host_stand(tmp_path, scene)
    assert st.api.probe().plumbing.enabled is True
    scene.fail("unit.state", times=5)
    p = st.api.probe()
    assert p.plumbing.enabled is True and p.plumbing.unit == "unknown", "отказ хоста стёр прочитанный автозапуск"
