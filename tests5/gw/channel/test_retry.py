"""Просьба повторить доставку: поломка на шлюзе при применении присланного (`retry_note`) — повод попросить сервер
прислать снова, но не раньше `RETRY_AFTER_S` и не чаще (`retry_due`); применилось — отметка снята.

Цена ошибки: шлюз, не сумевший применить свои списки, ждёт переподключения (раньше — так и было); или просит
сервер каждый такт — сервер за сессию второй раз то же не шлёт, а канал засоряется просьбами.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.channel.model import RETRY_AFTER_S


def test_without_a_break_there_is_nothing_to_ask(ch):
    for d in ("own", "peer_svc", "lists"):
        assert ch.api.retry_due(d) is False, d


@pytest.mark.parametrize("broken", ["no_space", "read_only", "io", "old_plumbing", "no_helper"])
def test_a_break_is_due_only_after_the_term(ch, broken):
    ch.api.retry_note("lists", broken)
    assert ch.api.retry_due("lists") is False, "просьба повторить — сразу после поломки"
    ch.advance(RETRY_AFTER_S - 1)
    assert ch.api.retry_due("lists") is False, "просьба повторить раньше срока"
    ch.advance(2)
    assert ch.api.retry_due("lists") is True, "поломка стоит дольше срока, а просить не пора"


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


def test_reading_is_clean(ch):
    """`retry_due` — чтение: два чтения подряд отвечают одно и то же."""
    ch.api.retry_note("own", "io")
    ch.advance(RETRY_AFTER_S + 1)
    assert ch.api.retry_due("own") is True
    assert ch.api.retry_due("own") is True
