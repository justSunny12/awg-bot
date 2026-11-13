"""Виды экранов бота шлюза в договоре шлюза (awgbot/agent/gw/_views.py, model.py): снимок
панели, раздел SSH-доступа, свои списки, строка обновления.

- вид несёт всё, что читают тексты и клавиатуры: панель, «🩺 Здоровье», «🔀 VPN-транзит»,
  «🛡 SSH-доступ», отказ смены порта и клавиатуры этих экранов, собранные из вида
  (прежние имена полей, доли — обратно в дробь), дают те же байты, что из прежнего снимка
  и прежнего словаря — на полном снимке и на снимке прежнего выпуска без разделов;
- дробей на проводе нет: замер — целым в своих долях (десятые доли процента и гигабайта,
  тысячные доли градуса), возраст рукопожатия — миллисекундами с отброшенной дробью;
- раздела нет — `None`, а не пустой вид: текст отличает «нет раздела» от «раздел пуст»;
- строка обновления: идёт — без бота сервера; не удалась — с ним; прочее — пусто.

Цена ошибки: поле, потерянное видом, всплывёт только на экране следующей порции (строка
пропала или «?»); дробь в виде — кодек отвергнет снимок, и панель не откроется вовсе; доля,
названная как прежнее поле, — «CPU 123%» на панели.
"""
from __future__ import annotations

import dataclasses
from types import SimpleNamespace

import pytest

from awgbot.agent.gw import _views
from awgbot.agent.gw.model import SshScreen, Status
from awgbot.bot import keyboards as kb
from awgbot.bot import texts
from awgbot.bot.roles import GATEWAY
from awgbot.domain.gateway.base import GwCheck, GwStatus

pytestmark = pytest.mark.unit

CHAN = {"online": True, "role": "active"}
NOW = "2026-11-13T08:08:14+05:00"


def _full() -> GwStatus:
    return GwStatus(
        link_up=True, handshake_age=40.5, rx=10, tx=20,
        checks=[GwCheck("линк", True, "хендшейк 40 с"),
                GwCheck("резолвер", False, "dnsmasq не запущен", group="lan"),
                GwCheck("списки", False, "списки не загружены: обновление не прошло", group="lan"),
                GwCheck("свои списки", None, "ждут синхронизации (1 правка)", group="own"),
                GwCheck("порт SSH", None, "sshd не запущен", group="ssh", off=True),
                GwCheck("выход наружу", None, "")],
        temp=51.234, throttled={"now": [], "ever": ["под-напряжение"]}, cpu=12.3, ram=45.6, ram_free_mb=2345,
        ram_used_mb=548, ram_total_mb=7812, disk=30.1, disk_free_gb=8.7,
        disks=[[10.5, 200.0, "/"], [100.2, 1720.4, "/srv"]], smart="OK", uptime_seconds=123456,
        hostname="gw1", server_name="Alpha", module_version="1.0.20260906", srcversion="ABCDEF1234567",
        kernels_missing=[], kernels_total=2, month_rx=12 * 1024 ** 3, month_tx=3 * 1024 ** 3,
        mark_status="confirmed",
        lan={"iface": "eth0", "addr": "192.0.2.10", "resolver": "198.51.100.53", "subnet": "192.0.2.0/24",
             "uplink": "awgup", "domains": 1234, "nets": 56, "updated_at": "2026-11-13T01:27:00+05:00",
             "own_vpn": 5, "own_ru": 1, "lan_pkts": 1234567, "dns_pkts": 99,
             "svc": {"active": True, "own": ["nas"], "peer": ["a", "b"], "ever": True, "browse": True},
             "own": {"active": True, "state": "rejected", "pending": 0, "err": "", "synced": True,
                     "rej": [["bad.example", "deny"]], "online": True}},
        ssh={"port": 2222, "owner": "omv", "filter": True, "allow": 3, "sshd_down": False, "new_plumbing": True},
        rsv={"name": "Alpha", "peer_name": "Beta", "seen": "ok", "since": "", "open": True,
             "state": "idle", "since_open": "2026-11-13T03:12:00+05:00", "rx": 1024, "tx": 2048, "share": True,
             "tg_via": True, "tg_since": "2026-11-13T14:05:00+05:00", "uplink_ip": "203.0.113.7", "primary": "a"},
        quo={"name": "Alpha", "w": "see", "since": "", "reserve_online": True, "y": 2, "v": 3, "r": "x"},
        ts=NOW)


def _bare() -> GwStatus:
    """Снимок прежнего выпуска: без разделов, без памяти парами и без носителей списком."""
    return GwStatus(link_up=False, handshake_age=None, checks=[GwCheck("линк", False, "интерфейс лежит")],
                    temp=None, throttled=None, cpu=None, ram=33.3, ram_free_mb=None, disk_free_gb=None,
                    smart="FAIL", uptime_seconds=None, ts="")


def legacy(v: Status) -> SimpleNamespace:
    """Вид — обратно в форму прежнего снимка: так его соберёт экран бота шлюза."""
    def dec(n, by):
        return None if n is None else n / by

    lan: dict = {}
    if v.lan is not None:
        lan = {k: getattr(v.lan, k) for k in ("iface", "addr", "resolver", "uplink", "domains", "nets",
                                              "updated_at", "own_vpn", "own_ru", "lan_pkts")}
        if v.lan.svc is not None:
            lan["svc"] = {"active": v.lan.svc.active, "peer": list(v.lan.svc.peer), "own": list(v.lan.svc.own),
                          "ever": v.lan.svc.ever}
        if v.lan.own is not None:
            lan["own"] = own_dict(v.lan.own)
    return SimpleNamespace(
        link_up=v.link_up, handshake_age=dec(v.handshake_age_ms, 1000),
        checks=[SimpleNamespace(**dataclasses.asdict(c)) for c in v.checks],
        temp=dec(v.temp_milli, 1000),
        throttled=None if v.throttled is None else {"now": list(v.throttled.now), "ever": list(v.throttled.ever)},
        cpu=dec(v.cpu_deci, 10), ram=dec(v.ram_deci, 10), ram_free_mb=v.ram_free_mb, ram_used_mb=v.ram_used_mb,
        ram_total_mb=v.ram_total_mb, disk_free_gb=dec(v.disk_free_deci, 10),
        disks=[[d.used_deci / 10, d.total_deci / 10, d.mount] for d in v.disks], smart=v.smart,
        uptime_seconds=v.uptime_seconds, hostname=v.hostname, server_name=v.server_name,
        module_version=v.module_version, srcversion=v.srcversion, kernels_missing=list(v.kernels_missing),
        kernels_total=v.kernels_total, month_rx=v.month_rx, month_tx=v.month_tx, mark_status=v.mark_status,
        lan=lan, ssh=dataclasses.asdict(v.ssh) if v.ssh else {}, rsv=dataclasses.asdict(v.rsv) if v.rsv else {},
        quo=dataclasses.asdict(v.quo) if v.quo else {}, ts=v.ts)


def own_dict(o) -> dict:
    return {"active": o.active, "state": o.state, "pending": o.pending, "err": o.err,
            "rej": [[r.domain, r.why] for r in o.rej]}


def _problems(st) -> bool:
    from awgbot.bot.handlers.gateway.panel import _has_problems
    return _has_problems(st)


@pytest.mark.parametrize("make", [_full, _bare], ids=["full", "former_release"])
def test_the_panel_health_and_transit_from_the_view_are_the_bytes_of_the_snapshot(make):
    st = make()
    view = _views.status(st)
    back = legacy(view)
    upd = {"state": "failed", "target": "v4.9.0", "prev": "v4.2.0", "error": "DUMMY", "how": "rolled_back",
           "why": "", "tries": 1, "server_bot": {"username": "srvbot"}}
    assert texts.gateway_panel(back, upd, CHAN, ["admin"], "gwbot") == texts.gateway_panel(st, upd, CHAN, ["admin"],
                                                                                           "gwbot")
    assert texts.gateway_health(back) == texts.gateway_health(st)
    items = [("vpn", "a.example"), ("ru", "b.example")]
    own = {"active": True, "state": "failed", "pending": 2, "err": "DUMMY", "rej": []}
    assert (texts.gateway_transit_text(back, items, own, virtual=["10.240.1.0/24"], bot="gwbot")
            == texts.gateway_transit_text(st, items, own, virtual=["10.240.1.0/24"], bot="gwbot"))
    assert texts.gateway_transit_text(back, [], None) == texts.gateway_transit_text(st, [], None)
    assert bool(back.lan) == bool(st.lan) and _problems(back) == _problems(st)
    assert (kb.gateway_panel_kb(bool(back.lan), pending=1, broken=_problems(back)).model_dump()
            == kb.gateway_panel_kb(bool(st.lan), pending=1, broken=_problems(st)).model_dump())


def test_measurements_go_whole_in_their_own_fractions_and_absent_sections_are_none():
    v = _views.status(_full())
    assert (v.cpu_deci, v.ram_deci, v.disk_free_deci, v.temp_milli, v.handshake_age_ms) == (123, 456, 87, 51234,
                                                                                             40500)
    assert [(d.used_deci, d.total_deci, d.mount) for d in v.disks] == [(105, 2000, "/"), (1002, 17204, "/srv")]
    bare = _views.status(_bare())
    assert (bare.lan, bare.ssh, bare.rsv, bare.quo, bare.throttled, bare.handshake_age_ms) == (None,) * 6
    assert _views.status(dataclasses.replace(_full(), handshake_age=0.9999)).handshake_age_ms == 999, "дробь отброшена"
    fields = {f.name for f in dataclasses.fields(Status)}
    assert not fields & {"cpu", "ram", "temp", "disk_free_gb", "handshake_age"}, (
        "доля под прежним именем дроби — текст напишет её как дробь")


def _screen(**kw) -> dict:
    scr = {"port": 22, "sshd_down": False, "ports": [22, 2200], "env_port": 22, "conf_ports": [2222],
           "owner": "generator", "owner_where": "DUMMY-where", "owner_port": 2222, "owner_detail": "managed by DUMMY",
           "owner_files": ["/etc/ssh/sshd_config"], "filter": True, "allow": ["198.51.100.4", "home.example"],
           "resolved": ["198.51.100.4"], "unresolved": ["home.example"], "held": ["198.51.100.9"],
           "admin_ips": ["10.9.1.2"], "server": "203.0.113.10", "lan": ["192.168.1.0/24"],
           "peer_nets": ["10.20.0.0/16"], "new_plumbing": True, "table_ports": {"tunnel_in": 22}, "ufw": True,
           "omv_rules": 2}
    scr.update(kw)
    return scr


@pytest.mark.parametrize("kw", [{}, {"owner": "omv", "sshd_down": True}, {"owner": "", "new_plumbing": False,
                                                                          "filter": False, "allow": []}],
                         ids=["generator", "omv_down", "old_plumbing"])
def test_the_ssh_section_from_the_view_is_the_bytes_of_the_former_screen(kw):
    scr = _screen(**kw)
    view = dataclasses.asdict(_views.ssh_screen(scr))
    assert texts.gateway_ssh_text(view, "gwbot") == texts.gateway_ssh_text(scr, "gwbot")
    assert kb.gateway_ssh_kb(view).model_dump() == kb.gateway_ssh_kb(scr).model_dump()
    for listening in (None, 22):
        assert (texts.ssh_owner_refusal(view, listening, GATEWAY, pressed=True)
                == texts.ssh_owner_refusal(scr, listening, GATEWAY, pressed=True))
    unread = {"env_port", "owner_where", "resolved", "table_ports"}
    assert {f.name for f in dataclasses.fields(SshScreen)} == set(scr) - unread


def test_own_items_keep_the_order_of_the_script_and_own_state_keeps_the_rejected_pairs():
    assert [(i.kind, i.domain) for i in _views.own_items([("vpn", "a.example"), ("ru", "b.example")])] == [
        ("vpn", "a.example"), ("ru", "b.example")]
    st = _views.own_state({"active": True, "state": "rejected", "pending": 0, "err": "", "rej": [["x.example", "deny"]]})
    assert own_dict(st) == {"active": True, "state": "rejected", "pending": 0, "err": "", "rej": [["x.example", "deny"]]}
    from awgbot.bot.texts.gateway import own_lists_state_line
    assert own_lists_state_line(own_dict(st)) == own_lists_state_line({"state": "rejected",
                                                                       "rej": [["x.example", "deny"]]})


@pytest.mark.parametrize("upd, bot, want", [
    ({}, {"username": "srv"}, {"state": ""}),
    ({"state": "updating", "target": "v4.9.0"}, {"username": "srv"}, {"state": "updating", "target": "v4.9.0"}),
    ({"state": "failed", "target": "v4.9.0", "prev": "v4.2.0", "error": "DUMMY", "how": "revert_failed",
      "why": "disk", "tries": 2}, {"username": "srv"},
     {"state": "failed", "target": "v4.9.0", "prev": "v4.2.0", "error": "DUMMY", "how": "revert_failed",
      "why": "disk", "tries": 2, "server_bot": {"username": "srv"}}),
], ids=["none", "updating", "failed"])
def test_the_update_line_carries_the_server_bot_only_when_it_failed(upd, bot, want):
    got = dataclasses.asdict(_views.upd_panel(upd, bot))
    assert {k: v for k, v in got.items() if v not in ("", 0, {})} | {"state": got["state"]} == want
