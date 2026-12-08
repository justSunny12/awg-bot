"""Копия кнопкой при занятых слотах: пока идёт подключение шлюза или смена ключей линка, на диске промежуточные
ключи — копия не снимается, отказ временный (`busy`), после конца та же кнопка снимает копию.

Цена ошибки: в копию ложатся ключи токена подключения или полусменённые ключи линка — восстановление из неё
поднимает линк, на котором шлюз уже не стоит; либо отказ постоянный (`failed`), и повтор той же кнопки после
конца отвечает тем же отказом из памяти вызова.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.agent.slots.model import Join
from awgbot.proto.errors import ApiError
from tests5.kit import T0

from ._make import PHRASE, RELEASE, at, link, slot


def _join() -> Join:
    return Join(slot=1, id="0123456789abcdef", kind="new", state="connected", name="Gw1", row=False,
                version=RELEASE, kit=False, expires_at=at(T0 + timedelta(hours=1)), hosts=[], left=3)


@pytest.fixture
def ready(b):
    b.phrase(PHRASE)
    b.w.slots = [slot(1)]
    return b


def _refused(b) -> ApiError:
    before = b.files()
    with pytest.raises(ApiError) as e:
        b.api.make()
    assert b.files() == before, "при отказе файл копии записан"
    return e.value


def test_a_join_in_progress_refuses_the_copy_as_busy_and_after_it_the_copy_is_made(ready):
    ready.w.joins = [_join()]
    err = _refused(ready)
    assert (err.name, err.data.get("why"), err.data.get("slot")) == ("busy", "join", 1)
    ready.w.joins = []
    made = ready.api.make()
    assert all((ready.dir / n).is_file() for n in made.names), "после конца подключения копия не снята"


def test_a_rekey_in_progress_refuses_the_copy_as_busy_and_after_it_the_copy_is_made(ready):
    ready.w.links[1] = link(1, busy=True)
    err = _refused(ready)
    assert (err.name, err.data.get("why"), err.data.get("slot")) == ("busy", "rekey", 1)
    ready.w.links[1] = link(1)
    made = ready.api.make()
    assert all((ready.dir / n).is_file() for n in made.names), "после конца смены ключей копия не снята"


def test_without_a_phrase_the_refusal_is_the_phrase_even_during_a_join(b):
    b.w.slots = [slot(1)]
    b.w.joins = [_join()]
    with pytest.raises(ApiError) as e:
        b.api.make()
    assert (e.value.name, e.value.data.get("why")) == ("failed", "no_phrase")
