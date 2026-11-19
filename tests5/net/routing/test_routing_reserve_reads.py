"""Чтения routing для резерва: номер таблицы доступа, срок замера несущего трафик слота без трафика, выгрузка общего
списка в пакет второму серверу; подписи — те, что ждут узкие протоколы резерва.

Цена ошибки: зона второго сервера ставит подсетям не ту таблицу — трафик гостевых пользователей идёт мимо шлюзов;
срок замера без трафика расходится с настройками — запасной путь мерится каждый вызов (маячок наружу) или не
мерится часами; гость поднимается без общего списка, а его источники с резерва недоступны — российские сайты идут
мимо шлюза; выгрузка ходит наружу или трогает службу хоста посреди сборки пакета; операция появилась под другим
именем или ответом — резерв собирается с переходником или не собирается вовсе.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve._verdict import IdleProbe
from awgbot.agent.reserve.package import make as package_make
from awgbot.agent.reserve.package import ports as package_ports
from awgbot.agent.reserve.rfpeer import needs as rfpeer_needs
from awgbot.agent.reserve.zone import needs as zone_needs
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing import lists as routing_lists
from awgbot.agent.routing.model import LISTS_EXPORT_MAX, LISTS_KIND
from awgbot.proto.ops import same_signature

from ._make import LIST_A, LIST_B

PAGE_A = "b.example.org\na.example.org\n"
PAGE_B = "c.example.net\n"


# ── подписи против узких протоколов резерва ──────────────────────────────────

@pytest.mark.parametrize("proto, name", [
    (zone_needs.Routing, "table"),
    (zone_needs.SpareRouting, "monitor"),
    (zone_needs.SpareRouting, "probe_via"),
    (IdleProbe, "monitor"),
    (rfpeer_needs.Routing, "monitor"),
    (package_ports.Routing, "lists_export"),
], ids=lambda x: getattr(x, "__qualname__", x))
def test_the_operation_has_the_name_and_signature_of_the_reserve_protocol(proto, name):
    want = getattr(proto, name)
    got = getattr(routing_api.Api, name, None)
    assert got is not None, f"у routing нет операции {name} — резерв не соберётся без переходника"
    same_signature(f"routing.{name}", want, got)


# ── таблица доступа ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("settings, want", [({}, 100), ({"app.routing.table": 4321}, 4321)], ids=["default", "set"])
def test_the_table_is_the_own_setting(make, settings, want):
    assert make(settings=settings).rt.table() == want


def test_the_table_does_not_ask_the_host(make):
    w = make(settings={"app.routing.table": 200})
    w.route.journal.clear()
    w.rt.table()
    assert w.route.journal == [], "номер таблицы спрашивал службу хоста"


# ── срок замера без трафика ──────────────────────────────────────────────────

@pytest.mark.parametrize("probe, mult, want", [(30, 10, 300), (45, 4, 180), (60, 0, 0)])
def test_the_idle_probe_is_the_probe_period_times_the_idle_multiplier(make, probe, mult, want):
    w = make(settings={"app.routing.probe_seconds": probe, "app.routing.probe_idle_multiplier": mult})
    got = w.rt.monitor()
    assert got.idle_probe == want, "срок замера несущего трафик без трафика — не период × множитель простоя"
    assert got.probe == probe, "период замера сменился вместе со сроком простоя"


# ── выгрузка общего списка ───────────────────────────────────────────────────

def _lists(make, **kw):
    w = make(settings={"app.routing.enabled": True, "app.routing.lists_home_urls": [LIST_A, LIST_B]}, **kw)
    w.web.pages = {LIST_A: (200, PAGE_A), LIST_B: (200, PAGE_B)}
    return w


def test_without_a_list_the_export_is_empty(make):
    w = _lists(make)
    assert dict(w.rt.lists_export()) == {}, "списка не было, а выгрузка что-то отдала"


def test_the_export_is_the_saved_list_under_its_kind(make):
    w = _lists(make)
    w.tick("routing.lists")
    got = {k: list(v) for k, v in w.rt.lists_export().items()}
    assert got == {LISTS_KIND: ["a.example.org", "b.example.org", "c.example.net"]}


def test_the_export_survives_a_restart_of_the_process(make):
    """Кэш списков — память процесса, но последний скачанный список лежит в состоянии: после перезапуска выгрузка
    отдаёт его, а не пустоту, хотя такт ещё не ходил за списками."""
    w = _lists(make)
    w.tick("routing.lists")
    w.restart()
    w.web.fetched.clear()
    got = {k: list(v) for k, v in w.rt.lists_export().items()}
    assert got == {LISTS_KIND: ["a.example.org", "b.example.org", "c.example.net"]}
    assert w.web.fetched == [], "выгрузка после перезапуска пошла за списками наружу"


def test_a_failed_fetch_keeps_the_previous_list_in_the_export(make):
    w = _lists(make)
    w.tick("routing.lists")
    w.web.down |= {LIST_A, LIST_B}
    with w.as_(1):
        w.rt.lists_refresh()
    assert list(w.rt.lists_export()[LISTS_KIND]) == ["a.example.org", "b.example.org", "c.example.net"], \
        "недоступные источники вытеснили сохранённый список из выгрузки"


def test_the_export_neither_fetches_nor_asks_the_host(make):
    w = _lists(make)
    w.tick("routing.lists")
    w.web.fetched.clear()
    w.route.journal.clear()
    w.rt.lists_export()
    assert w.web.fetched == [] and w.route.journal == [], "выгрузка ходила наружу или к службе хоста"


def test_the_export_is_capped_per_kind(make, monkeypatch):
    monkeypatch.setattr(routing_lists, "LISTS_EXPORT_MAX", 2)
    w = _lists(make)
    w.tick("routing.lists")
    assert list(w.rt.lists_export()[LISTS_KIND]) == ["a.example.org", "b.example.org"]


def test_the_cap_and_the_kind_are_those_of_the_package_part():
    assert LISTS_EXPORT_MAX == package_make.LISTS_MAX == 200_000
    assert LISTS_KIND == "tun_domains", "вид списка не тот, под которым его ждёт гостевой экземпляр"
