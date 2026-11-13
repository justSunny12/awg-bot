"""Справка о трафике спорного сервера полями события ничьей (agent/reserve/quorum/tie.py `_info_fields`):
справки нет — полей нет (у слов — «справки нет»); есть — устройства на связи и трафик всегда, момент
справки — строкой хранения с поясом, если он разобран, и чьих слов справка — если названо.

Цена ошибки: событие с моментом не по схеме откажет на выпуске (тревога ничьей уйдёт запасным
шаблоном); справка без числа устройств — шаблон назовёт её отсутствующей.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.quorum.tie import _info_fields
from awgbot.proto.events_types import fits

pytestmark = pytest.mark.unit


def test_no_note_gives_no_fields():
    assert _info_fields(None, "шлюз 3") == {} and _info_fields({}, "") == {}


def test_a_note_gives_the_count_the_flow_the_moment_and_whose_words():
    f = _info_fields({"hs": 37, "flow": True, "at": "2026-10-30T14:07:00+03:00"}, "шлюз 3 «Beta»")
    assert f == {"online": 37, "flow": True, "info_at": "2026-10-30T14:07:00+03:00", "info_by": "шлюз 3 «Beta»"}


def test_a_note_of_the_leader_names_nobody_and_a_zero_count_is_kept():
    assert _info_fields({"hs": 0, "flow": False, "at": ""}, "") == {"online": 0, "flow": False}


@pytest.mark.parametrize("at", ["2026-10-30T14:07:00", "2026-10-30T11:07:00+00:00", "DUMMY", 5])
def test_the_moment_is_a_moment_of_the_schema_or_absent(at):
    f = _info_fields({"hs": 1, "flow": True, "at": at}, "")
    assert "info_at" not in f or fits("moment", f["info_at"]), f
    if at == "DUMMY":
        assert "info_at" not in f
