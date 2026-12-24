"""Инварианты значения в кодеке провода (`proto/codec.py` над методом `wire_problem`, шапка `proto/types.py`).

Цена ошибки: исход исполнения против своих правил (`ok` без `how`, отказ без причины) проходит
провод в любую сторону, и агент решает по полю, которого нет.
"""
from __future__ import annotations

import pytest

from awgbot.core.model import Ran
from awgbot.proto import codec
from awgbot.proto.errors import ApiError


@pytest.mark.parametrize("ran", [Ran("ok", how="done"), Ran("refused", why="locked"), Ran("timeout")])
def test_a_value_by_its_invariants_goes_both_ways(ran):
    assert codec.decode(Ran[str], codec.encode(Ran[str], ran)) == ran


@pytest.mark.parametrize("wire", [{"end": "ok"}, {"end": "refused", "how": "done"},
                                  {"end": "timeout", "why": "locked"}])
def test_a_value_against_its_invariants_is_refused_on_the_way_in(wire):
    with pytest.raises(ApiError) as e:
        codec.decode(Ran[str], wire)
    assert (e.value.name, e.value.data.get("why")) == ("invalid", "shape")


def test_a_value_against_its_invariants_is_refused_on_the_way_out():
    with pytest.raises(ApiError) as e:
        codec.encode(Ran[str], Ran("ok"))
    assert (e.value.name, e.value.data.get("why")) == ("invalid", "shape")
