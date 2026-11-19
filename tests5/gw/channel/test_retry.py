"""Просьба повторить доставку: поломка на шлюзе при применении присланного (`retry_note`) — повод попросить сервер
прислать снова, но не раньше `RETRY_AFTER_S` и не чаще (`retry_due`); применилось — отметка снята.

Цена ошибки: шлюз, не сумевший применить свои списки, ждёт переподключения (раньше — так и было); или просит
сервер каждый такт — сервер за сессию второй раз то же не шлёт, а канал засоряется просьбами.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.channel.model import RETRY_AFTER_S
from awgbot.agent.kernel.wiring import Bind
from tests5.kit import bound


def test_without_a_break_there_is_nothing_to_ask(ch):
    for d in ("own", "peer_svc", "lists"):
        assert ch.api.retry_due(d) is False, d


@pytest.mark.parametrize("broken", ["no_space", "read_only", "io"])
def test_a_write_break_is_due_only_after_the_term(ch, broken):
    """Поломку записи чинят руками: просить повтор — когда отказ стоит не меньше срока."""
    ch.api.retry_note("lists", broken)
    assert ch.api.retry_due("lists") is False, "просьба повторить — сразу после поломки"
    ch.advance(RETRY_AFTER_S - 1)
    assert ch.api.retry_due("lists") is False, "просьба повторить раньше срока"
    ch.advance(2)
    assert ch.api.retry_due("lists") is True, "поломка стоит дольше срока, а просить не пора"


@pytest.mark.parametrize("broken", ["old_plumbing", "no_helper"])
def test_a_break_lifted_by_an_event_is_due_at_once(ch, broken):
    """Обвязку старого образца и нехватку помощника снимает событие на шлюзе: часть спрашивает, когда оно
    наступило, — просьба идёт сразу, без срока от отказа."""
    ch.api.retry_note("lists", broken)
    assert ch.api.retry_due("lists") is True, "поломка снята событием, а просить ждут срока"


def test_an_applied_delivery_clears_the_mark(ch):
    ch.api.retry_note("own", "io")
    ch.advance(RETRY_AFTER_S + 1)
    ch.api.retry_note("own", "")
    assert ch.api.retry_due("own") is False


def test_deliveries_are_counted_apart(ch):
    ch.api.retry_note("own", "io")
    ch.advance(RETRY_AFTER_S + 1)
    ch.api.retry_note("peer_svc", "no_space")
    assert ch.api.retry_due("own") is True
    assert ch.api.retry_due("peer_svc") is False
    assert ch.api.retry_due("lists") is False


def test_a_repeated_break_does_not_restart_the_term(ch):
    """Та же поломка на каждом такте — срок идёт от первой, иначе просьба не наступила бы никогда."""
    ch.api.retry_note("lists", "io")
    for _ in range(10):
        ch.advance(RETRY_AFTER_S / 10)
        ch.api.retry_note("lists", "io")
    ch.advance(1)
    assert ch.api.retry_due("lists") is True


@pytest.mark.parametrize("broken", ["io", "no_helper"])
def test_a_request_is_not_repeated_more_often_than_the_term(ch, broken):
    """Ответ «пора» — это и есть просьба: следующая — не раньше срока по часам шлюза, иначе канал засорялся бы
    просьбами каждый такт."""
    ch.api.retry_note("own", broken)
    ch.advance(RETRY_AFTER_S + 1)
    assert ch.api.retry_due("own") is True
    assert ch.api.retry_due("own") is False, "просьба повторена сразу"
    ch.advance(RETRY_AFTER_S - 1)
    assert ch.api.retry_due("own") is False, "просьба повторена раньше срока"
    ch.advance(2)
    assert ch.api.retry_due("own") is True, "срок с прошлой просьбы вышел, а просить не пора"


def test_asking_writes_nothing(ch):
    """`retry_due` — чтение: ответ «пора» в базу не пишет (коммит будил бы чужие такты)."""
    ch.api.retry_note("own", "io")
    ch.advance(RETRY_AFTER_S + 1)
    commits: list = []
    ch.st.kernel.on_commit(commits.append)
    assert ch.api.retry_due("own") is True
    assert ch.api.retry_due("own") is False
    assert commits == [], commits


def test_after_a_restart_the_first_request_may_come_at_once(ch):
    """Момент прошлой просьбы — память процесса: после перезапуска агента первая просьба может прийти сразу, а
    поломка (в базе) — та же."""
    from awgbot.agent.gw.channel import build as channel_build
    ch.api.retry_note("own", "io")
    ch.advance(RETRY_AFTER_S + 1)
    assert ch.api.retry_due("own") is True
    assert ch.api.retry_due("own") is False
    again = channel_build.build(ch.st.base, host=ch.scene.host, updates=ch.scene.updates, parts=bound(()),
                                foreign=Bind("gw.channel.foreign"), transport=ch.net, monotonic=ch.clock.monotonic,
                                wait=ch.waiter, jitter=ch.jitter)
    assert again.api.retry_due("own") is True, "после перезапуска поломка забыта или просьба отложена"
