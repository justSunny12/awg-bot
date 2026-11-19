"""Чтения `gw.host`: последний такт без хоста, строки юнита, конфиги с ключами, пир линка, метка выпуска, токен пометки.

Цена ошибки: экран, читающий линк, дёргает хост на каждое нажатие; отказ службы хоста показан пустым списком
устройств администратора — следующая правка снимет их с фильтра; «пира не узнать» сочтено «сервер не виден» —
подсказка адреса уводит живой линк; метка выпуска пошла назад — шлюз примет устаревший документ; токен пометки
уходит и у помеченного шлюза — сервер копит нонсы и шлёт лишние вопросы.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.agent.wire.gwchan import sign
from awgbot.proto.errors import ApiError
from tests5.kit import refused

from ._make import (ADMIN, CHANNEL_PORT, CLIENT, GW_PUB, LAN, LINK_IF, LINK_PRIV, LINK_TEXT, PEER_LAN, ROUTER, SRV_IP,
                    SRV_PUB, UPLINK_IF, UPLINK_PREV, UPLINK_PUB, UPLINK_TEXT, Scene, host_stand, make_probe,
                    moment_epoch)


def _unavailable(e: ApiError, op: str) -> None:
    assert e.name == "unavailable", f"отказ {e.name}, а не unavailable"
    assert e.data.get("via") == "core" and e.data.get("op") == op, e.data


# ── последний такт ───────────────────────────────────────────────────────────
def test_last_tick_reads_answer_what_the_tick_observed_without_the_host(tmp_path):
    st, scene = host_stand(tmp_path)
    probe = make_probe(st.clock, rx=10, tx=20)
    st.api.observed(probe)
    before = len(scene.host.calls)
    link = st.api.link()
    assert (link.up, link.alive, link.handshake, link.addr, link.peer) == (True, True, "fresh", probe.link.addr,
                                                                          probe.link.peer)
    assert st.api.uplink() == probe.uplink
    assert st.api.plumbing() == probe.plumbing
    assert len(scene.host.calls) == before, f"чтение последнего такта ходило к хосту: {scene.host.ops()[before:]}"


def test_a_live_probe_saves_nothing(tmp_path):
    """Живой обход («Статус») не подменяет последний такт: панель и уведомления судят по такту."""
    st, scene = host_stand(tmp_path)
    st.api.observed(make_probe(st.clock, unit="active"))
    scene.unit = "failed"
    scene.link_present = False
    st.api.probe()
    assert st.api.plumbing().unit == "active" and st.api.link().up is True


# ── строки юнита ─────────────────────────────────────────────────────────────
def test_env_reads_the_unit_lines_into_the_contract_shape(tmp_path):
    st, scene = host_stand(tmp_path)
    env = st.api.env()
    assert (env.client_subnet, env.link_if, env.admin_ips, env.lan_mode, env.lan_subnets, env.peer_lan_nets,
            env.resolver, env.channel_port) == (CLIENT, LINK_IF, (ADMIN,), True, (LAN,), (PEER_LAN,), ROUTER,
                                                CHANNEL_PORT)
    assert scene.ops() == ["link.gw_env"]


def test_unread_unit_lines_are_a_refusal_not_empty_lines(tmp_path):
    """«Не узнать» ≠ «пусто»: пустой список устройств администратора уйдёт следующей правкой в фильтр."""
    st, scene = host_stand(tmp_path)
    scene.fail("link.gw_env")
    _unavailable(refused(st.api.env), "link.gw_env")


# ── конфиги с ключами ────────────────────────────────────────────────────────
def test_the_link_conf_is_the_installed_text(tmp_path):
    st, scene = host_stand(tmp_path)
    assert st.api.link_conf().conf == LINK_TEXT
    assert scene.calls("link.gw_link_get") == [{"kind": "link"}]
    scene.link_text = None
    assert st.api.link_conf() is None


def test_an_unread_link_conf_is_a_refusal_without_the_key(tmp_path):
    st, scene = host_stand(tmp_path)
    scene.fail("link.gw_link_get")
    e = refused(st.api.link_conf)
    _unavailable(e, "link.gw_link_get")
    assert LINK_PRIV not in repr(e.data)


def test_the_uplink_conf_carries_the_recognition_keys_of_the_unit(tmp_path):
    st, scene = host_stand(tmp_path)
    up = st.api.uplink_conf()
    assert up is not None and up.pubkey == UPLINK_PUB and up.prev_pubkey == ""
    assert "Endpoint" in up.conf and "Table = off" in UPLINK_TEXT
    assert {"kind": "uplink"} in scene.calls("link.gw_link_get")
    from dataclasses import replace
    scene.env = replace(scene.env, gateway_prev_pubkey=UPLINK_PREV)
    assert st.api.uplink_conf().prev_pubkey == UPLINK_PREV
    scene.uplink = None
    assert st.api.uplink_conf() is None


# ── пир линка ────────────────────────────────────────────────────────────────
def test_the_link_peer_is_the_kernel_peer_with_its_address_and_handshake(tmp_path):
    st, scene = host_stand(tmp_path)
    peer = st.api.link_peer()
    assert (peer.pub, peer.addr, peer.port) == (SRV_PUB, SRV_IP, 51821)
    assert moment_epoch(peer.handshake) == scene.link_hs
    assert {"iface": LINK_IF} in scene.calls("iface.show")


@pytest.mark.parametrize("case", ["refused", "absent"])
def test_an_unknown_link_peer_is_none_not_a_dead_server(tmp_path, case):
    st, scene = host_stand(tmp_path)
    if case == "refused":
        scene.fail("iface.show", times=3)
    else:
        scene.link_present = False
    assert st.api.link_peer() is None


# ── метка выпуска ────────────────────────────────────────────────────────────
def test_the_issued_mark_is_none_until_written_and_follows_the_host(tmp_path):
    st, scene = host_stand(tmp_path)
    assert st.api.issued() is None
    scene.issued = st.clock.moment()
    assert st.api.issued() == scene.issued


def test_the_issued_mark_is_the_newer_of_own_key_and_host_and_only_grows(tmp_path):
    """Метка — старшая из двух: перезапись файла хоста старой меткой (откат обвязки) не опускает её."""
    st, scene = host_stand(tmp_path)
    early = st.clock.moment()
    late = st.clock.clock.moment(st.clock.now() + timedelta(hours=1))
    st.api.issued_raise(late)
    assert st.api.issued() == late
    scene.issued = early                                      # хост знает только старую
    assert st.api.issued() == late, "метка выпуска опустилась до метки хоста"
    st.api.issued_raise(early)
    assert st.api.issued() == late, "смена ключей со старым моментом опустила метку"
    later = st.clock.clock.moment(st.clock.now() + timedelta(hours=2))
    scene.issued = later
    assert st.api.issued() == later, "метка хоста новее своей не взята"


def test_raising_the_issued_mark_writes_it_on_the_host(tmp_path):
    st, scene = host_stand(tmp_path)
    at = st.clock.moment()
    st.api.issued_raise(at)
    assert scene.issued == at and {"at": at} in scene.calls("link.gw_issued_put")


# ── токен пометки ────────────────────────────────────────────────────────────
def test_a_confirmed_gateway_sends_no_claim(tmp_path):
    st, _ = host_stand(tmp_path)
    assert st.api.claim() is None


def test_an_unmarked_gateway_signs_a_claim_with_the_link_key_for_its_uplink_key(tmp_path):
    from dataclasses import replace
    scene = Scene()
    scene.state = replace(scene.state, mark="unmarked")
    st, _ = host_stand(tmp_path, scene)
    token = st.api.claim()
    assert token is not None and token.startswith(sign.PREFIX)
    got = sign.verify(LINK_PRIV, token, st.clock.now().timestamp())
    # ключ аплинка — открытый ключ его интерфейса со слов ядра (а не строка ключа признания в юните)
    assert got.pub == GW_PUB and any(c["iface"] == UPLINK_IF for c in scene.calls("iface.params")), \
        "токен называет не ключ интерфейса аплинка"
    assert scene.writes() == [], "у токена пометки побочные действия на хосте"


# ── до первого такта ─────────────────────────────────────────────────────────
def test_before_the_first_tick_everything_is_unknown_as_of_now(tmp_path):
    st, scene = host_stand(tmp_path)
    link, up, plumb = st.api.link(), st.api.uplink(), st.api.plumbing()
    assert (link.up, link.alive, link.handshake, link.age, link.addr, link.peer) == (False, False, "unknown", None,
                                                                                     None, None)
    assert link.at == st.clock.moment()
    assert (up.iface, up.handshake, up.rule, up.route) == (None, "unknown", None, None)
    assert (plumb.unit, plumb.enabled, plumb.mark) == ("unknown", None, "unknown")
    assert scene.host.calls == [], "чтение до первого такта ходило к хосту"


# ── токен пометки: при какой пометке ─────────────────────────────────────────
@pytest.mark.parametrize(("mark", "applied", "token"), [("foreign", True, True), ("unconfirmed", True, True),
                                                        ("unmarked", False, False), ("confirmed", True, False)],
                         ids=["foreign", "unconfirmed", "unknown", "confirmed"])
def test_the_claim_follows_the_mark_and_an_unknown_mark_gives_none(tmp_path, mark, applied, token):
    """Токен — только при `unmarked`, `foreign`, `unconfirmed`; пометка не узнана (итог прогона не записан) — не
    повод слать токен: сервер копил бы нонсы и слал лишние вопросы."""
    from dataclasses import replace
    scene = Scene()
    scene.state = replace(scene.state, mark=mark, applied=applied)  # type: ignore[arg-type]
    st, _ = host_stand(tmp_path, scene)
    assert (st.api.claim() is not None) is token
