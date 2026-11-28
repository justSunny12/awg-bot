"""Службы за шлюзами и «SMB в туннеле» (`svc`/`peer_svc`, `smb`, `smb_tunnel`,
`smb_tunnel_put`, `smb_sync`, такт `slots.smb`): записи шлюза недоверенные — берутся только целиком
совпавшие с набором `wire/gwchan/services` и с адресом из подсетей слота; соседям по связи подсетей раздаются
(`peer_svc`, отпечаток пустого списка пуст); «SMB в туннеле» — записи резолвера администратора над
`resolver.admin_records_put`; включить нельзя без своего резолвера, без резолвера администратора и без фильтра
входа (`Filter.enabled`); выключить можно всегда.

Цена ошибки: запись шлюза с директивой или чужим адресом доходит до резолвера администратора (имена ведут
наружу, адреса чужой сети открываются через туннель); имена SMB видят все пользователи сервера при выключенном
фильтре; тумблер «включён», а записей нет; служба соседа не доходит до шлюза рядом.
"""
from __future__ import annotations

import dataclasses

import pytest

from awgbot.agent.kernel.db import DATA, Commit
from awgbot.agent.slots import model as m
from awgbot.agent.wire.gwchan import services
from awgbot.agent.wire.gwchan.reasons import Reason, pack_reason
from awgbot.proto.errors import ApiError

from .._make import why
from ..cfg._make import Sess

LAN1, LAN2 = "192.168.50.0/24", "192.168.60.0/24"
NAS = {"t": "_smb._tcp", "n": "NAS", "h": "naspi5", "p": 445, "a": "192.168.50.10"}
BACKUP = {"t": "_smb._tcp", "n": "Backup", "h": "backup", "p": 445, "a": "192.168.60.20"}


def _gw(w, n=1, lan=LAN1, lan_mode=True):
    w.usable_slot(n, lan=[lan], lan_mode=lan_mode)
    return Sess(w, n)


def _offer(s, *items):
    s.send("svc", {"items": list(items)})
    return s.settle()


def _applied(w, s, n):
    """Шлюз `n` применил подсети соседей, которые ему выдал сервер (снимок с ними): записи соседей есть куда вести.
    До снимка сервер не знает, что стоит на шлюзе, и записей соседей не шлёт (как 4.2.0)."""
    s.snap(bundle={"peer_lan_nets": " ".join(str(x) for x in w.slots.lan(n).peer_nets)})
    s.settle()


def _records(w):
    calls = w.low.resolver.calls_of("admin_records_put")
    return calls[-1]["records"] if calls else None


def _twins(w, n):
    return [str(t.twin) for t in w.slots.lan(n).twins]


# ── службы слота ─────────────────────────────────────────────────────────────

def test_the_own_services_of_the_slot_are_counted(w):
    s = _gw(w)
    _offer(s, NAS)
    assert w.slots.smb(1).own == 1


@pytest.mark.parametrize("bad", [
    {"a": "192.168.99.10"},                       # вне подсетей слота
    {"n": 'x",\nserver=/awg.internal/203.0.113.66\n#'},
    {"n": "NA  S"},
    {"h": "NASPi5.evil.example.org"},
    {"p": 0},
    {"t": "_http._tcp"},
], ids=["outside", "directive", "double-space", "foreign-host", "port-0", "type"])
def test_a_record_out_of_the_set_is_dropped_and_its_neighbours_stay(w, bad):
    """Запись не прошла — выброшена, а не «починена»; соседние записи живут."""
    s = _gw(w)
    _offer(s, {**NAS, "n": "Evil", "h": "evil", "a": "192.168.50.66", **bad}, NAS)
    assert w.slots.smb(1).own == 1


def test_an_empty_list_clears_the_services(w):
    s = _gw(w)
    _offer(s, NAS)
    _offer(s)
    assert w.slots.smb(1).own == 0


def test_the_services_go_to_the_neighbour_with_transit(w):
    """Связь подсетей: служба одного шлюза — соседу с VPN-транзитом, под адресом в туннеле сети её шлюза;
    отпечаток — `services.feed_hash` присланного."""
    s1 = _gw(w, 1, LAN1)
    s2 = _gw(w, 2, LAN2)
    _applied(w, s2, 2)
    _offer(s1, NAS)
    got = [msg for msg in s2.heard() if msg.kind == "peer_svc"]
    assert got, "служба соседа не дошла"
    items = got[-1].body["items"]
    assert [(i["n"], i["p"]) for i in items] == [("NAS", 445)]
    assert services.ip_in_nets(items[0]["a"], _twins(w, 1)), "адрес соседа не в его адресах в туннеле"
    assert got[-1].body["hash"] == services.feed_hash(services.clean(items, _twins(w, 1)))
    assert w.slots.smb(2).peer == 1


def test_the_ack_of_the_neighbour_is_the_delivery(w):
    s1 = _gw(w, 1, LAN1)
    s2 = _gw(w, 2, LAN2)
    _applied(w, s2, 2)
    _offer(s1, NAS)
    sent = [msg for msg in s2.heard() if msg.kind == "peer_svc"][-1]
    s2.send("peer_svc_ack", {"hash": sent.body["hash"], "ok": True, "n": 1})
    s2.settle()
    assert w.slots.smb(2).delivery.state == "ok"
    s2.send("peer_svc_ack", {"hash": sent.body["hash"], "ok": False, "n": 0,
                             "why": pack_reason("svc", Reason("write", d="Read-only file system"))})
    s2.settle()
    dl = w.slots.smb(2).delivery
    assert dl.state == "failed" and dl.why == m.GwReason(family="svc", code="write", key="", n=0,
                                                         detail="Read-only file system")


def test_a_slot_of_another_line_is_not_a_neighbour(w):
    """Правило 47: службы соседей слоту чужой линии не идут."""
    s1 = _gw(w, 1, LAN1)
    w.transfer_slot(2, lan=[LAN2], lan_mode=True)
    _offer(s1, NAS)
    assert w.slots.smb(2).peer == 0


# ── «SMB в туннеле» ──────────────────────────────────────────────────────────

def test_the_toggle_is_off_by_default(w):
    w.usable_slot(1)
    assert w.slots.smb_tunnel() == m.SmbTunnel(on=False, blocked="", applied=False)


def test_turning_on_puts_the_services_of_the_slots_under_their_tunnel_addresses(w):
    s = _gw(w)
    _offer(s, NAS)
    with w.admin_acts():
        assert w.slots.smb_tunnel_put(True) is True
    recs = _records(w)
    assert recs is not None and [(r.name, r.host, r.port) for r in recs] == [("NAS", "naspi5", 445)]
    assert services.ip_in_nets(str(recs[0].addr), _twins(w, 1)), "через туннель открыт настоящий адрес сети шлюза"
    assert w.slots.smb_tunnel() == m.SmbTunnel(on=True, blocked="", applied=True)
    assert w.slots.smb(1).tunnel is True


@pytest.mark.parametrize("block", ["filter", "admin_dns", "resolver"])
def test_turning_on_is_refused_where_names_would_leak_or_not_resolve(w, block):
    """Без фильтра входа имена увидят все пользователи; без резолвера администратора или своего резолвера
    имена не разрешатся — отказ `smb` с причиной, тумблер и записи не тронуты (что стояло до отказа, то и стоит)."""
    s = _gw(w)
    _offer(s, NAS)
    before = _records(w)
    if block == "filter":
        w.up.set("filter.enabled", False)
    if block == "admin_dns":
        w.low.admin_resolver = dataclasses.replace(w.low.admin_resolver, installed=False, serving=False)
    if block == "resolver":
        w.low.users_state = dataclasses.replace(w.low.users_state, installed=False)
    assert w.slots.smb_tunnel().blocked == block
    with w.admin_acts():
        with pytest.raises(ApiError) as e:
            w.slots.smb_tunnel_put(True)
    assert why(e) == ("failed", m.SMB) and e.value.data.get("smb") == block
    assert w.slots.smb_tunnel().on is False and _records(w) == before


def test_turning_off_is_never_refused_and_takes_the_records_down(w):
    s = _gw(w)
    _offer(s, NAS)
    with w.admin_acts():
        w.slots.smb_tunnel_put(True)
    w.up.set("filter.enabled", False)
    with w.admin_acts():
        w.slots.smb_tunnel_put(False)
    assert w.slots.smb_tunnel().on is False
    assert _records(w) == [], "выключили — имена остались у резолвера администратора"


def test_records_that_did_not_stand_are_told_by_the_toggle(w):
    """Тумблер переставлен, а записи не встали — итог `False`, а не «включён»."""
    s = _gw(w)
    _offer(s, NAS)
    w.low.resolver.reset("admin_records_put").refuse("admin_records_put", "failed", {"why": "record"})
    with w.admin_acts():
        assert w.slots.smb_tunnel_put(True) is False
    t = w.slots.smb_tunnel()
    assert (t.on, t.applied) == (True, False)


def test_sync_reports_a_change_and_the_same_records_are_not_a_change(w):
    s = _gw(w)
    _offer(s, NAS)
    with w.admin_acts():
        w.slots.smb_tunnel_put(True)
    w.low.resolver.reset("admin_records_put").answer("admin_records_put", False)
    assert w.slots.smb_sync() is False, "те же записи названы изменением"
    w.low.resolver.reset("admin_records_put").answer("admin_records_put", True)
    _offer(s, NAS, {**NAS, "n": "Media", "h": "media", "a": "192.168.50.11"})
    w.slots.smb_sync()
    assert sorted(r.host for r in _records(w)) == ["media", "naspi5"]


def test_the_filter_turned_off_takes_the_records_down_on_sync(w):
    """Модуль выше (файервол) зовёт `smb_sync`, когда выключили фильтр: записи снимаются сразу."""
    s = _gw(w)
    _offer(s, NAS)
    with w.admin_acts():
        w.slots.smb_tunnel_put(True)
    w.up.set("filter.enabled", False)
    w.slots.smb_sync()
    assert _records(w) == [], "фильтр выключен — имена видны всем пользователям"
    assert w.slots.smb(1).tunnel is False


def test_a_filter_not_known_is_neither_on_nor_a_refusal(w):
    """Фильтр входа не узнать (`Filter.enabled` — `None`): карточка слота читается, службы слота у резолвера не
    числятся, сверка записей их не трогает, а «что мешает» — «не узнать», а не «фильтра нет»."""
    s = _gw(w)
    _offer(s, NAS)
    with w.admin_acts():
        w.slots.smb_tunnel_put(True)
    before = _records(w)
    w.up.set("filter.enabled", None)
    assert w.slots.smb(1).tunnel is False
    assert w.slots.smb_sync() is False and _records(w) == before, "не узнав фильтра, записи тронули"
    with pytest.raises(ApiError) as e:
        w.slots.smb_tunnel()
    assert e.value.name == "unavailable"


def test_the_smb_tick_is_woken_by_devices(w):
    """Такт `slots.smb` будится коммитом `devices` (новое устройство администратора — новая обратная зона)."""
    w.usable_slot(1)
    w.sched("slots").committed(Commit(DATA, frozenset({"devices"})))
    assert "slots.smb" in w.sched("slots").woken()


def test_the_smb_tick_runs_first_at_the_start(w):
    """Записи резолвера администратора производны от базы: после её смены без агента — ставятся на старте."""
    assert w.sched("slots").jobs["slots.smb"].at_start is True, "первая сверка записей — не на старте агента"
