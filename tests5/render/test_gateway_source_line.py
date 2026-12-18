"""Первая строка простой формы события шлюза в очереди сервера (`render.events.from_gateway`): какой шлюз сказал.

Цена ошибки: событие снятого шлюза неотличимо от события шлюза, получившего его номер, или называет имя нынешнего.
"""
from __future__ import annotations

from awgbot.render.events import from_gateway

TEXT = "x"


def test_a_gateway_that_is_gone_is_named_by_its_slot_with_a_mark_and_never_by_a_name():
    gone = from_gateway(TEXT, 4, gone=True)
    assert gone != from_gateway(TEXT, 4), "строка снятого шлюза не отличается от строки шлюза без имени"
    assert from_gateway(TEXT, 4, "Pi", "dacha", gone=True) == gone, "у строки снятого шлюза — имя"
    head, body = gone.split("\n", 1)
    assert "4" in head and body == TEXT


def test_a_named_gateway_bears_its_name_and_label():
    head = from_gateway(TEXT, 4, "Pi", "dacha").split("\n", 1)[0]
    assert "Pi" in head and "dacha" in head and "4" not in head
