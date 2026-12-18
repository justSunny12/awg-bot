"""Неудача обновления шлюза по команде сервера: слова причины;
у каждого кода причины из перечня провода есть слова, шлюз называется шлюзом.

Цена ошибки: человек видит голый код причины или теряет сведения о неудаче обновления.
"""
from __future__ import annotations

from typing import get_args

import pytest

from awgbot.agent.wire.gwchan.reasons import UpdWhy
from awgbot.render.gateway import why

CODES = get_args(UpdWhy)


@pytest.mark.parametrize("code", CODES)
def test_every_update_failure_code_has_words(code):
    assert why.upd_why(code), f"у кода {code} нет слов без данных"
    assert why.upd_why(code, "5.0.0", 2), f"у кода {code} нет слов с данными"


def test_the_completeness_guard_sees_the_whole_list_of_the_wire():
    assert set(CODES) == set(why.UPD) and len(CODES) >= 20


def test_busy_words_are_one_for_the_gateway_and_the_run():
    from awgbot.render import fleet
    from awgbot.render.words import HOST_REFUSED, OCCUPIED
    assert why.upd_why("busy") == OCCUPIED
    assert fleet.why_words("gateway", "busy").endswith(OCCUPIED)
    assert fleet.why_words("server_apply_failed", "busy").endswith(OCCUPIED)
    host = fleet.why_words("server_apply_failed", "host")
    assert host.endswith(HOST_REFUSED) and "<code>" not in host, host


@pytest.mark.parametrize("code,key,shown", [
    ("older", "5.0.2", "v5.0.2"), ("barrier", "v5.0.0", "v5.0.0"), ("no_step", "5.0.0", "v5.0.0"),
    ("line", "5<&", "5&lt;&amp;"),
])
def test_update_words_name_the_reason_key(code, key, shown):
    with_key = why.upd_why(code, key)
    assert with_key != why.upd_why(code)
    assert shown in with_key and "<&" not in with_key
