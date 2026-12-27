"""Службы за шлюзами и «SMB в туннеле» (`svc`/`peer_svc`, `smb`, `smb_tunnel`, `smb_sync`, такт `slots.smb`):
записи шлюза недоверенные — берутся только целиком совпавшие с набором `wire/gwchan/services` и с адресом из
подсетей слота; соседям по связи подсетей раздаются (`peer_svc`, отпечаток пустого списка пуст); «SMB в туннеле» —
записи резолвера администратора над `resolver.admin_records_put`, без выключателя: стоят, пока резолвер
администратора поставлен (`resolver.admin_state`, без пробы) и фильтр входа включён (`Filter.enabled`), снимаются
при выключенном фильтре; отвечает ли резолвер — не их забота. Отметка слота «в туннеле» — по записи о поставленном
и связи слота, без чтений хоста.

Цена ошибки: запись шлюза с директивой или чужим адресом доходит до резолвера администратора (имена ведут
наружу, адреса чужой сети открываются через туннель); имена SMB видят все пользователи сервера при выключенном
фильтре; ничто не мешает, а записей нет; одна неудачная проба резолвера снимает имена перезапуском; карточка шлюза
ждёт пробу молчащего резолвера дольше потолка чтения; служба соседа не доходит до шлюза рядом.
"""
from __future__ import annotations

import dataclasses

import pytest

from awgbot.agent.kernel.db import DATA, Commit
from awgbot.agent.slots import model as m
from awgbot.agent.wire.gwchan import services
from awgbot.agent.wire.gwchan.reasons import Reason, pack_reason
from awgbot.common import conflayout
from awgbot.proto.errors import ApiError

from awgbot.agent.slots.snapshot import svc

from ..channel._make import sessions_done, until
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

def _block(w, block):
    """Помеха записям: фильтр входа выключен; резолвер администратора не поставлен (при своём резолвере
    пользователей — `admin_dns`, без него — `resolver`)."""
    if block == "filter":
        w.up.set("filter.enabled", False)
    if block in ("admin_dns", "resolver"):
        w.low.admin_resolver = dataclasses.replace(w.low.admin_resolver, installed=False)
    if block == "resolver":
        w.low.users_state = dataclasses.replace(w.low.users_state, installed=False)


def _unblock(w):
    w.up.set("filter.enabled", True)
    w.low.admin_resolver = dataclasses.replace(w.low.admin_resolver, installed=True)
    w.low.users_state = dataclasses.replace(w.low.users_state, installed=True)


def _no_probe(w):
    """Ни сверка, ни чтения не звали `resolver.admin` (проба до 6 с): у подставного он и не задан."""
    assert w.low.resolver.calls_of("admin") == [], "звали резолвер администратора с пробой"


def test_there_is_no_switch(w):
    """Выключателя нет: ни настройки в объявлениях и раскладке файлов, ни действия."""
    assert "app.routing.smb_tunnel" not in {d.key for d in m.SETTINGS}
    with pytest.raises(KeyError):
        conflayout.locate("app.routing.smb_tunnel")
    assert not hasattr(w.slots, "smb_tunnel_put")
    w.usable_slot(1)
    assert w.slots.smb_tunnel() == m.SmbTunnel(blocked="", applied=False)


def test_the_services_of_the_slots_stand_by_themselves_under_their_tunnel_addresses(w):
    s = _gw(w)
    _offer(s, NAS)
    recs = _records(w)
    assert recs is not None and [(r.name, r.host, r.port) for r in recs] == [("NAS", "naspi5", 445)]
    assert services.ip_in_nets(str(recs[0].addr), _twins(w, 1)), "через туннель открыт настоящий адрес сети шлюза"
    assert w.slots.smb_tunnel() == m.SmbTunnel(blocked="", applied=True)
    assert w.slots.smb(1).tunnel is True
    _no_probe(w)


@pytest.mark.parametrize("block", ["filter", "admin_dns", "resolver"])
def test_nothing_stands_while_something_is_in_the_way(w, block):
    """Без фильтра входа имена увидят все пользователи; без поставленного резолвера администратора писать некуда —
    записей нет, причина названа."""
    s = _gw(w)
    _block(w, block)
    _offer(s, NAS)
    w.tick("slots.smb")
    assert not _records(w), "записи встали, хотя им мешает " + block
    assert w.slots.smb_tunnel() == m.SmbTunnel(blocked=block, applied=False)
    assert w.slots.smb(1).tunnel is False
    _no_probe(w)


def test_the_filter_turned_off_takes_the_records_down_and_on_brings_them_back(w):
    s = _gw(w)
    _offer(s, NAS)
    assert _records(w)
    _block(w, "filter")
    w.slots.smb_sync()
    assert _records(w) == [], "фильтр выключен — имена остались у резолвера администратора"
    assert w.slots.smb_tunnel() == m.SmbTunnel(blocked="filter", applied=False)
    assert w.slots.smb(1).tunnel is False
    _unblock(w)
    w.tick("slots.smb")
    assert [r.host for r in _records(w)] == ["naspi5"], "фильтр включён — записи не вернулись"
    assert w.slots.smb(1).tunnel is True


@pytest.mark.parametrize("block", ["admin_dns", "resolver"])
def test_an_admin_resolver_not_installed_leaves_the_records_alone(w, block):
    """Резолвера администратора нет — писать некуда: сверка записей не трогает (и не снимает), чтение называет
    причину; поставлен снова — записи сводятся."""
    s = _gw(w)
    _offer(s, NAS)
    before = len(w.low.resolver.calls_of("admin_records_put"))
    _block(w, block)
    _offer(s, NAS, BACKUP | {"a": "192.168.50.20"})
    assert w.slots.smb_sync() is False
    assert len(w.low.resolver.calls_of("admin_records_put")) == before, "записывали в непоставленный резолвер"
    assert w.slots.smb_tunnel().blocked == block
    _unblock(w)
    w.tick("slots.smb")
    assert sorted(r.host for r in _records(w)) == ["backup", "naspi5"]


def test_a_silent_admin_resolver_neither_takes_the_records_down_nor_keeps_them_from_standing(w):
    """Молчащий поставленный резолвер — его здоровье, не помеха записям: проба не звана, записи не сняты, новые
    встают, «что мешает» пусто."""
    s = _gw(w)
    _offer(s, NAS)
    w.low.resolver.raises("admin", AssertionError("проба резолвера администратора"))
    _offer(s, NAS, BACKUP | {"a": "192.168.50.20"})
    w.tick("slots.smb")
    assert sorted(r.host for r in _records(w)) == ["backup", "naspi5"]
    assert w.slots.smb_tunnel() == m.SmbTunnel(blocked="", applied=True)
    assert w.slots.smb(1).tunnel is True
    _no_probe(w)


def test_records_that_did_not_stand_are_not_applied(w):
    s = _gw(w)
    w.low.resolver.reset("admin_records_put").refuse("admin_records_put", "failed", {"why": "record"})
    _offer(s, NAS)
    assert w.slots.smb_tunnel() == m.SmbTunnel(blocked="", applied=False)
    assert w.slots.smb(1).tunnel is False, "записи не встали, а карточка числит службы у резолвера"
    assert w.slots.smb_sync() is False


def test_sync_reports_a_change_and_the_same_records_are_not_a_change(w):
    s = _gw(w)
    _offer(s, NAS)
    w.low.resolver.reset("admin_records_put").answer("admin_records_put", False)
    assert w.slots.smb_sync() is False, "те же записи названы изменением"
    w.low.resolver.reset("admin_records_put").answer("admin_records_put", True)
    _offer(s, NAS, {**NAS, "n": "Media", "h": "media", "a": "192.168.50.11"})
    w.slots.smb_sync()
    assert sorted(r.host for r in _records(w)) == ["media", "naspi5"]


def test_a_filter_not_known_is_neither_on_nor_a_refusal(w):
    """Фильтр входа не узнать (`Filter.enabled` — `None`): сверка записей их не трогает, карточка слота числит
    службы у резолвера (записи стоят), а «что мешает» — «не узнать», а не «фильтра нет»."""
    s = _gw(w)
    _offer(s, NAS)
    before = _records(w)
    w.up.set("filter.enabled", None)
    assert w.slots.smb_sync() is False and _records(w) == before, "не узнав фильтра, записи тронули"
    assert w.slots.smb(1).tunnel is True, "отказ чтения фильтра стал «записей нет»"
    with pytest.raises(ApiError) as e:
        w.slots.smb_tunnel()
    assert e.value.name == "unavailable"


@pytest.mark.parametrize("op", ["admin_state", "users_state"])
def test_an_admin_resolver_not_known_is_a_refusal_and_leaves_the_records(w, op):
    s = _gw(w)
    _offer(s, NAS)
    before = _records(w)
    if op == "admin_state":
        w.low.admin_resolver = dataclasses.replace(w.low.admin_resolver, installed=None)
    else:
        w.low.admin_resolver = dataclasses.replace(w.low.admin_resolver, installed=False)
        w.low.users_state = dataclasses.replace(w.low.users_state, installed=None)
    assert w.slots.smb_sync() is False and _records(w) == before
    with pytest.raises(ApiError) as e:
        w.slots.smb_tunnel()
    assert e.value.name == "unavailable"


def test_the_slot_card_reads_nothing_of_the_host_for_the_mark(w):
    """Отметка «в туннеле» — по записи о поставленном и связи слота: ни резолвера администратора, ни службы хоста,
    ни фильтра."""
    s = _gw(w)
    _offer(s, NAS)
    before = len(w.low.resolver.calls)
    w.trail.clear()
    assert w.slots.smb(1).tunnel is True
    asked = [c.op for c in w.low.resolver.calls[before:]]
    assert not {"admin", "admin_state"} & set(asked), "карточка слота спросила резолвер администратора: " + str(asked)
    assert w.trail.names("core") == [], "карточка слота спросила службу хоста"
    assert not [n for n in w.trail.names("port") if n.startswith("filter.")], "карточка слота спросила фильтр"


def test_a_slot_silent_for_a_day_is_not_in_the_tunnel(w):
    s = _gw(w)
    _offer(s, NAS)
    s.close()
    assert until(lambda: not w.slots.channel_alive(1)), "сессия не закрылась вслед за шлюзом"
    # часы — только после конца закрытия: оно пишет «последний раз на связи» по часам стенда и снимает память сессии
    assert sessions_done(), "закрытие сессии не отработало"
    assert w.slots.smb(1).tunnel is True, "слот молчит меньше суток — а службы уже не числятся"
    w.clock.shift(seconds=svc.STALE_S + 60)
    assert w.slots.smb(1).tunnel is False


def test_the_last_slot_removed_takes_its_records_down(w):
    s = _gw(w)
    _offer(s, NAS)
    with w.admin_acts():
        w.slots.remove(1)
    assert _records(w) == [], "службы снятого шлюза остались у резолвера администратора"


def test_the_smb_tick_is_woken_by_devices(w):
    """Такт `slots.smb` будится коммитом `devices` (новое устройство администратора — новая обратная зона)."""
    w.usable_slot(1)
    w.sched("slots").committed(Commit(DATA, frozenset({"devices"})))
    assert "slots.smb" in w.sched("slots").woken()


def test_the_smb_tick_runs_first_at_the_start(w):
    """Записи резолвера администратора производны от базы: после её смены без агента — ставятся на старте."""
    assert w.sched("slots").jobs["slots.smb"].at_start is True, "первая сверка записей — не на старте агента"


def test_after_an_applied_env_the_records_go_again_even_empty(w):
    """Раздел env мог выключить транзит и включить снова: записи на шлюзе стёрты вместе с ним."""
    near, far = _gw(w, 1, LAN1), _gw(w, 2, LAN2)
    _offer(near, NAS)
    _applied(w, far, 2)
    sent = far.all("peer_svc")
    assert sent and sent[-1].body["items"]
    far.send("peer_svc_ack", {"hash": sent[-1].body["hash"], "ok": True, "n": 1})
    far.settle()
    start = len(far.got)
    w.built.api._ctx.parts.gw.resend(2)
    far.settle()
    again = [m for m in far.got[start:] if m.kind == "peer_svc"]
    assert [m.body["hash"] for m in again] == [sent[-1].body["hash"]]


def test_after_an_applied_env_nothing_goes_to_a_gateway_that_holds_nothing(w):
    s = _gw(w, 1, LAN1)
    _applied(w, s, 1)
    start = len(s.got)
    w.built.api._ctx.parts.gw.resend(1)
    assert [m for m in s.got[start:] + s.settle() if m.kind == "peer_svc"] == []
