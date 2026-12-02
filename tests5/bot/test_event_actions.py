"""Сторож полноты таблицы кнопок уведомлений: каждое действие каталога есть в таблице, лишних нет; каждая
кнопка на образцах полей каталога — не длиннее 64 байт.

Цена ошибки: действие, которое каталог назвал, а таблица не знает, теряет кнопку молча (строка журнала);
лишняя строка таблицы — кнопка без события; данные длиннее 64 байт Telegram отвергает вместе с сообщением.
"""
from __future__ import annotations

import pytest

from awgbot.bot.events import actions
from awgbot.proto import events_load
from awgbot.render import links
from tests5.bot.events._kit import sample_fields


def _pairs() -> list[tuple[str, str, tuple[str, ...]]]:
    out = []
    for kind, rec in events_load.catalog().items():
        for variant in (rec.variants or ("",)):
            acts = tuple(rec.resolved(variant).actions)
            if acts:
                out.append((kind, variant, acts))
    return out


def test_the_table_is_closed_both_ways_against_the_catalog():
    named = {a for _k, _v, acts in _pairs() for a in acts}
    assert named == set(actions.TABLE)


@pytest.mark.parametrize("kind,variant,acts", _pairs(), ids=lambda x: x if isinstance(x, str) else "")
def test_every_button_fits_64_bytes_on_the_catalog_samples(kind, variant, acts):
    m = actions.markup(acts, sample_fields(kind, variant), links.build("snap", key="abcde12345"))
    for row in m.inline_keyboard:
        for b in row:
            assert b.callback_data and len(b.callback_data.encode()) <= 64
