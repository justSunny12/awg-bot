"""Свои списки шлюзов — один канон на все шлюзы (`slots.md` I.4 `own_ev`/`own_set`, II.3 `own_lists`; правило 29):
правки шлюза (`own_ev`) сливаются в канон по правилам сервера — повтор того же `run` пропускается, при первом
слиянии «напрямую» сильнее, потолок 500 доменов, хост сервера отвергается; канон уходит шлюзам с VPN-транзитом
(`own_set` с отпечатком `ownlists.digest`); `own_lists` — счёт видов, доставка и отвергнутое.

Цена ошибки: повтор правки после обрыва воскрешает домен, удалённый на другом шлюзе; первая сверка шлюза уводит
в туннель домен, который все ходили «напрямую»; домен сервера в своём списке запирает шлюз от собственного
канала; канон затирает свежую правку на всех шлюзах сразу.
"""
from __future__ import annotations

from awgbot.agent.slots import model as m
from awgbot.agent.wire.gwchan import ownlists
from awgbot.agent.wire.gwchan.reasons import Reason, pack_reason

from ..cfg._make import Sess

LAN = ["192.168.50.0/24"]
RUN, RUN2 = "run-a", "run-b"


def _gw(w, n=1, lan=LAN, lan_mode=True):
    """Шлюз на связи, открытие сессии доведено до конца (точка сверки): канон, ушедший при открытии, уже в `got`.
    Без неё правка соседа могла прийти посреди открытия — канон тогда доезжает сверкой доставок, а не сразу."""
    w.usable_slot(n, lan=lan, lan_mode=lan_mode)
    s = Sess(w, n)
    s.settle()
    return s


def _edit(s, run, events):
    """Правки шлюза и канон, который сервер прислал в ответ."""
    s.send("own_ev", {"run": run, "ev": events})
    sets = [msg for msg in s.settle() if msg.kind == "own_set"]
    assert sets, "сервер не ответил каноном на правки"
    return sets[-1].body


def _items(body):
    return {d: k for d, k in body["items"]}


def test_an_edit_enters_the_canon_and_comes_back_with_its_digest(w):
    s = _gw(w)
    body = _edit(s, RUN, [[1, "a.example.org", "vpn", False]])
    assert _items(body) == {"a.example.org": "vpn"}
    assert body["upto"] == [RUN, 1] and body["rej"] == []
    assert body["hash"] == ownlists.digest(body["gen"], body["ver"], _items(body), (RUN, 1)), \
        "отпечаток канона не тот, что считает шлюз — он отвергал бы каждый канон"
    ol = w.slots.own_lists(1)
    assert (ol.vpn, ol.ru, ol.rejected) == (1, 0, [])


def test_the_last_edit_wins_and_a_delete_removes(w):
    s = _gw(w)
    _edit(s, RUN, [[1, "shop.example.org", "ru", False]])
    body = _edit(s, RUN, [[2, "shop.example.org", "vpn", False], [3, "b.example.org", "vpn", False]])
    assert _items(body) == {"shop.example.org": "vpn", "b.example.org": "vpn"}
    body = _edit(s, RUN, [[4, "b.example.org", "del", False]])
    assert _items(body) == {"shop.example.org": "vpn"}


def test_a_replay_of_the_same_run_does_not_resurrect(w):
    """Сессия оборвалась между `own_ev` и `own_set` — шлюз шлёт то же снова: разобранное не сливается второй раз,
    иначе домен, удалённый тем временем на другом шлюзе, воскрес бы."""
    s1 = _gw(w, 1)
    _edit(s1, RUN, [[1, "a.example.org", "vpn", False]])
    s2 = _gw(w, 2, lan=["192.168.60.0/24"])
    _edit(s2, RUN2, [[1, "a.example.org", "del", False]])
    body = _edit(s1, RUN, [[1, "a.example.org", "vpn", False]])
    assert "a.example.org" not in _items(body), "повтор воскресил удалённое"
    body = _edit(s1, RUN, [[2, "c.example.org", "vpn", False]])
    assert "c.example.org" in _items(body), "номер дальше разобранного — новое, а не повтор"


def test_the_first_merge_keeps_direct_stronger(w):
    """Первая сверка шлюза (`init`): спор вида — в пользу «напрямую»; обычная правка «в туннель» перебивает."""
    s = _gw(w)
    _edit(s, RUN, [[1, "shop.example.org", "ru", False]])
    body = _edit(s, RUN2, [[1, "shop.example.org", "vpn", True]])
    assert _items(body)["shop.example.org"] == "ru", "первая сверка увела «напрямую» в туннель"
    body = _edit(s, RUN2, [[2, "shop.example.org", "vpn", False]])
    assert _items(body)["shop.example.org"] == "vpn"


def test_the_server_host_and_its_subdomains_are_refused(w):
    """Домен сервера — адрес сервера для пользователей (`configs.server_host`), как в 4.2.0."""
    w.low.server_host = "vpn.example.org"
    s = _gw(w)
    body = _edit(s, RUN, [[1, "api.vpn.example.org", "ru", False], [2, "xvpn.example.org", "ru", False]])
    assert body["rej"] == [["api.vpn.example.org", "server_host"]]
    assert _items(body) == {"xvpn.example.org": "ru"}, "соседний по суффиксу домен — не поддомен сервера"
    assert w.slots.own_lists(1).rejected == [m.OwnRejected(domain="api.vpn.example.org", why="server_host")]


def test_a_non_domain_is_refused_and_counted_as_processed(w):
    s = _gw(w)
    body = _edit(s, RUN, [[1, "not a domain", "vpn", False]])
    assert body["rej"] == [["not a domain", "not_domain"]] and body["upto"] == [RUN, 1]
    assert _items(body) == {}


def test_the_ceiling_refuses_new_domains_but_not_changes(w):
    s = _gw(w)
    events = [[i + 1, f"d{i}.example.org", "vpn", False] for i in range(ownlists.MAX_EVENTS)]
    for start in range(0, ownlists.MAX_DOMAINS, ownlists.MAX_EVENTS):
        _edit(s, RUN, [[n + start, d.replace("d", f"d{start}-", 1), k, i] for n, d, k, i in events])
    body = _edit(s, RUN, [[10_000, "new.example.org", "vpn", False], [10_001, "d0-0.example.org", "ru", False]])
    assert ["new.example.org", "limit"] in body["rej"]
    assert _items(body).get("d0-0.example.org") == "ru", "смена вида при полном каноне — не новый домен"
    assert len(body["items"]) == ownlists.MAX_DOMAINS


def test_the_canon_goes_to_every_gateway_with_transit_on_line(w):
    s1 = _gw(w, 1)
    s2 = _gw(w, 2, lan=["192.168.60.0/24"])
    s1.send("own_ev", {"run": RUN, "ev": [[1, "a.example.org", "vpn", False]]})
    s1.settle()
    sets = [msg for msg in s2.settle() if msg.kind == "own_set"]
    assert sets and _items(sets[-1].body) == {"a.example.org": "vpn"}, "сосед не получил канон"


def test_a_gateway_without_transit_gets_no_canon(w):
    s1 = _gw(w, 1)
    s2 = _gw(w, 2, lan=["192.168.60.0/24"], lan_mode=False)
    s1.send("own_ev", {"run": RUN, "ev": [[1, "a.example.org", "vpn", False]]})
    s1.settle()
    assert [msg for msg in s2.heard() if msg.kind == "own_set"] == []


def test_the_ack_of_the_gateway_is_the_delivery(w):
    s = _gw(w)
    body = _edit(s, RUN, [[1, "a.example.org", "vpn", False]])
    s.send("own_ack", {"hash": body["hash"], "ok": True, "n": 1})
    s.settle()
    assert w.slots.own_lists(1).delivery.state == "ok"
    s.send("own_ack", {"hash": body["hash"], "ok": False, "n": 0,
                       "why": pack_reason("own", Reason("no_helper"))})
    s.settle()
    dl = w.slots.own_lists(1).delivery
    assert dl.state == "failed" and dl.why is not None and (dl.why.family, dl.why.code) == ("own", "no_helper")


def test_the_card_of_another_line_gets_no_canon(w):
    """Правило 47: свои списки слоту чужой линии не идут."""
    s1 = _gw(w, 1)
    w.transfer_slot(2, lan=["192.168.60.0/24"], lan_mode=True)
    s1.send("own_ev", {"run": RUN, "ev": [[1, "a.example.org", "vpn", False]]})
    s1.settle()
    assert w.slots.own_lists(2).delivery.state == "none"
