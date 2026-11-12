"""Слова сводки после простоя интерфейса (`awgbot/render/digest.py`).

Цена ошибки: группа каталога без названия уходит в «Прочее» молча — человек видит «Прочее — 9»
и не знает, о чём девять событий; число в заголовке расходится с суммой строк.
"""
from __future__ import annotations

import pytest

from awgbot.proto import events_load
from awgbot.render import digest

pytestmark = pytest.mark.unit


def test_every_digest_group_of_the_catalog_has_a_name():
    groups = {r.resolved(v).digest for r in events_load.catalog().values() for v in (r.variants or ("",))}
    assert groups and not groups - set(digest.GROUPS), sorted(groups - set(digest.GROUPS))


def test_the_total_is_the_sum_and_rows_go_by_count():
    text = digest.marked({"gateway": 2, "backup": 7, "nothing_known": 3}, mailed=2)
    rows = digest.lines({"gateway": 2, "backup": 7, "nothing_known": 3})
    assert [n for _name, n in rows] == [7, 3, 2] and rows[1][0] == digest.OTHER
    head, *rest = text.splitlines()
    assert " 12 " in head and len(rest) == 3 + 2
    assert digest.LIST_COMMAND.format(n=12) in digest.plain({"gateway": 2, "backup": 7, "nothing_known": 3})


def test_without_mail_there_is_no_mail_line():
    assert len(digest.marked({"gateway": 1, "backup": 1}).splitlines()) == 1 + 2 + 1
