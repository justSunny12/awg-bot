"""Общие списки и фиды локальной сети: источники, добор попыток, `down`/`gone`/`empty`, кэш переживает
недоступность, слова об источниках один раз, кнопка «обновить сейчас», фиды — только при VPN-транзите.

Цена ошибки: источник мигнул — и общий список пуст, российские сайты идут мимо шлюза; одна неудача — сразу
тревога администратору (а через 5 минут источник ответил); тревога о лежащем источнике каждые 15 минут; после
перезапуска процесса списки ждут шесть часов срока; гостевой экземпляр качает списки хоста резерва; фиды
качаются, когда VPN-транзита нет ни у одного шлюза (лишний запрос наружу каждые пять минут).
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.sched import Every, Period
from awgbot.proto.errors import ApiError

from ._make import LIST_A, LIST_B, World, slot

FAILED, BACK = "evt_regionalRouting_lists_update_failed", "evt_regionalRouting_lists_source_restored"
PAGE_A = "a.example.org\nb.example.org\nc.example.org\n"
PAGE_B = "d.example.net\ne.example.net\n"


def _lists(make, **settings) -> World:
    w = make(settings={"app.routing.enabled": True, "app.routing.lists_home_urls": [LIST_A, LIST_B], **settings})
    w.web.pages = {LIST_A: (200, PAGE_A), LIST_B: (200, PAGE_B)}
    return w


def _ticks(w: World, n: int, seconds: int = 301) -> None:
    for _ in range(n):
        w.tick("routing.lists")
        w.clock.shift(seconds=seconds)


def _went(w: World, url: str, page: tuple[int, str] | None = None) -> int:
    """Источник отдал записи (есть с чем сравнивать — как в 4.2.0: ни разу не отдававший источник не судится),
    потом лёг (`page is None`) или ответил `page`; поход сейчас — кнопкой. Ответ — попыток до беды."""
    w.tick("routing.lists")
    if page is None:
        w.web.down.add(url)
    else:
        w.web.pages[url] = page
    before = w.web.tries(url)
    with w.as_(1):
        w.rt.lists_refresh()
    return before


def test_the_lists_tick_is_a_network_tick_with_a_jitter(make):
    w = _lists(make)
    job = w.job("routing.lists")
    assert (job.when() if callable(job.when) else job.when) == Every(900)
    assert job.network is True and job.jitter > 0, "сетевой такт по расписанию без джиттера — маячок"


def test_the_feeds_tick_is_a_network_monitor_tick_woken_by_the_slots(make):
    w = _lists(make)
    job = w.job("routing.feeds")
    assert (job.when() if callable(job.when) else job.when) == Period("monitor")
    assert job.network is True and job.jitter > 0 and "slots" in job.wake


def test_the_first_tick_after_the_start_fetches_at_once(make):
    w = _lists(make)
    w.tick("routing.lists")
    assert w.web.tries(LIST_A) == 1 and w.web.tries(LIST_B) == 1, "пустой кэш не открыл поход сразу"
    got = w.rt.lists()
    assert got.count == 5 and {s.url: s.count for s in got.sources} == {LIST_A: 3, LIST_B: 2}
    assert all(s.bad is None for s in got.sources) and got.updated_at is not None


def test_a_second_tick_inside_the_term_does_not_fetch(make):
    w = _lists(make)
    w.tick("routing.lists")
    w.clock.shift(minutes=15)
    w.tick("routing.lists")
    assert w.web.tries(LIST_A) == 1, "списки качаются чаще своего срока"


def test_a_source_down_is_retried_four_times_and_said_once(make):
    w = _lists(make)
    before = _went(w, LIST_B)
    _ticks(w, 6)
    assert w.web.tries(LIST_B) - before == 4, "попыток не четыре"
    failed = w.events("routing").of(FAILED)
    assert [(e.variant, e.fields["url"], e.fields.get("tries")) for e in failed] == [("down", LIST_B, 4)], \
        "о лежащем источнике сказано не один раз или до конца попыток"


def test_nothing_is_said_before_the_tries_run_out(make):
    w = _lists(make)
    _went(w, LIST_B)
    _ticks(w, 2)
    assert w.events("routing").of(FAILED) == [], "тревога после первой же неудачи"


def test_the_cache_survives_the_sources_that_went_down(make):
    """Как в 4.2.0: не ответил никто — прежний общий список остаётся в силе (застывший лучше пустого)."""
    w = _lists(make)
    w.tick("routing.lists")
    w.web.down |= {LIST_A, LIST_B}
    with w.as_(1):
        w.rt.lists_refresh()
    _ticks(w, 6)
    assert w.rt.lists().count == 5, "недоступный источник опустошил общий список"
    listed = {d for domains in w.route.domains.values() for d in domains}
    assert {"a.example.org", "d.example.net"} <= listed, "на хосте пропали домены лежащего источника"


@pytest.mark.parametrize(("page", "variant"), [((404, ""), "gone"), ((200, "\n# пусто\n"), "empty")])
def test_a_gone_or_an_empty_source_is_its_own_word(make, page, variant):
    w = _lists(make)
    _went(w, LIST_B, page)
    _ticks(w, 6)
    failed = w.events("routing").of(FAILED)
    assert [(e.variant, e.fields["url"]) for e in failed] == [(variant, LIST_B)]
    assert {s.url: s.bad for s in w.rt.lists().sources}[LIST_B] == variant


def test_a_source_back_is_said_once_and_its_bad_clears(make):
    w = _lists(make)
    _went(w, LIST_B)
    _ticks(w, 6)
    w.web.down.discard(LIST_B)
    with w.as_(1):
        w.rt.lists_refresh()
    w.tick("routing.lists")
    assert [e.fields["url"] for e in w.events("routing").of(BACK)] == [LIST_B]
    assert {s.url: s.bad for s in w.rt.lists().sources}[LIST_B] is None


def test_a_source_that_never_gave_entries_is_not_judged(make):
    """Как в 4.2.0: источнику, ни разу не отдававшему записей, сравнивать не с чем — ни доборов, ни тревоги."""
    w = _lists(make)
    w.web.down.add(LIST_B)
    _ticks(w, 6)
    assert w.web.tries(LIST_B) == 1 and w.events("routing").of(FAILED) == []
    assert {s.url: s.bad for s in w.rt.lists().sources}[LIST_B] is None


def test_refresh_fetches_now_even_with_the_access_switched_off(make):
    w = _lists(make, **{"app.routing.enabled": False})
    w.tick("routing.lists")
    before = w.web.tries(LIST_A)
    with w.as_(1):
        got = w.rt.lists_refresh()
    assert w.web.tries(LIST_A) == before + 1 and got.count == 5


def test_the_guest_instance_does_not_fetch_or_provision(make):
    w = make(role="guest")
    with w.as_(1):
        for op in (w.rt.lists_refresh, w.rt.provision):
            with pytest.raises(ApiError) as e:
                op()
            assert (e.value.name, e.value.data.get("why")) == ("failed", "guest")
    assert w.web.fetched == [] and w.route.ops("route.provision") == []


def test_feeds_are_not_fetched_without_a_transit_slot(make):
    w = _lists(make)
    w.slot_list = [slot(1, lan_mode=False), slot(2, lan_mode=True, usable=False)]
    w.tick("routing.feeds")
    assert w.web.fetched == [] and w.slots.calls_of("feeds_put") == [], \
        "фиды качаются без VPN-транзита у пригодного слота"


def test_feeds_are_fetched_when_a_usable_slot_has_the_transit(make):
    w = _lists(make)
    w.slot_list = [slot(1, lan_mode=True)]
    w.tick("routing.feeds")
    assert w.web.fetched, "VPN-транзит у пригодного слота есть, а фиды не качаются"


def test_the_list_survives_a_restart_with_the_sources_down(make):
    """Как в 4.2.0 (список лежал на диске): процесс перезапустился, источники не отвечают — сверка отдаёт резолверу
    последний скачанный список, а не пустой набор."""
    w = _lists(make)
    w.tick("routing.lists")
    before = dict(w.route.domains)
    assert before and any(before.values())
    w.web.down |= {LIST_A, LIST_B}
    w.restart()
    w.tick("routing.sync")
    assert w.route.domains == before, "после перезапуска общий список на хосте опустел"
    w.tick("routing.lists")
    w.tick("routing.sync")
    assert w.route.domains == before and w.rt.lists().count == 5


def test_after_a_restart_the_held_list_waits_for_its_term(make):
    """Список сохранён — после перезапуска поход идёт по сроку, а не сразу (как в 4.2.0)."""
    w = _lists(make)
    w.tick("routing.lists")
    w.restart()
    before = len(w.web.fetched)
    w.tick("routing.lists")
    assert len(w.web.fetched) == before, "перезапуск процесса — поход за списками вне срока"
