"""Живой обход обвязки (`probe`): линк, аплинк, таблица, юнит, проверки группы обвязки и что разошлось.

Цена ошибки: отказ службы хоста под нагрузкой показан красной проверкой — «обвязка неисправна» и перевыставление по
ложному поводу; чужая политика DROP без прочитанных разрешений названа «транзит закрыт» — тревога на ровном месте;
маскарад к роутеру сочтён разошедшимся без транзита — юнит перезапускается каждые 10 минут; молчание systemd
закешировано как «автозапуск выключен» — тревога висит до перезапуска агента.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.core.fw.model import Forward, ForwardAccept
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
    assert all(c.group == "" for c in p.checks), "проверка обвязки вне группы обвязки"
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
    scene.fail("iface.show", times=5).fail("iface.handshake", times=5)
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
