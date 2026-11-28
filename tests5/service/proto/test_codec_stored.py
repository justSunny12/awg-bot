"""Разбор хранимого (`codec.decode(..., stored=True)`): тот же кодек, лишнее поле записи пропускается строкой
журнала — раз на тип и поле; провод (без признака, аргументы и ответы методов) остаётся строгим.

Цена ошибки: образ, записанный другим выпуском (откат между 5.x, снятое поле), не читается — служба хоста отдаёт
«не прочитан», и таблица хоста застывает; строгость, ослабленная заодно и на проводе, пропускает в исполнитель
аргументы, которых договор не знает; журнал на каждом чтении такта — шум, в котором не видно остального;
нехватка обязательного поля, принятая за «лишнее», — запись без значения.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

import pytest

from awgbot.proto import codec
from awgbot.proto.errors import ApiError


@dataclass(frozen=True)
class InnerA:
    a: int


@dataclass(frozen=True)
class OuterA:
    inner: InnerA
    items: tuple[InnerA, ...] = ()


@dataclass(frozen=True)
class InnerB:
    a: int


@dataclass(frozen=True)
class OuterB:
    inner: InnerB


@dataclass(frozen=True)
class OnlyC:
    a: int


@dataclass(frozen=True)
class OnlyD:
    a: int
    b: str = ""


def _skips(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == "awgbot.proto" and r.levelno == logging.WARNING]


def test_an_extra_field_of_a_stored_record_is_skipped_at_every_depth():
    wire = {"inner": {"a": 1, "later": 2}, "items": [{"a": 3, "later": 4}], "gone": True}
    assert codec.decode(OuterA, wire, stored=True) == OuterA(InnerA(1), (InnerA(3),))


def test_the_journal_tells_once_per_type_and_field(caplog):
    wire = {"inner": {"a": 1, "later": 2}, "gone": True}
    with caplog.at_level(logging.WARNING, logger="awgbot.proto"):
        for _ in range(3):
            codec.decode(OuterB, wire, stored=True)
        first = len(_skips(caplog))
        codec.decode(OuterB, {"inner": {"a": 1, "other": 2}}, stored=True)
    assert first == 2, f"строк журнала за три чтения: {first} (ждали по одной на тип и поле)"
    assert len(_skips(caplog)) == 3, "новое поле того же типа журнал не назвал"


def test_the_wire_stays_strict_before_and_after_a_stored_read():
    wire = {"a": 1, "later": 2}
    with pytest.raises(ApiError) as before:
        codec.decode(OnlyC, wire)
    assert codec.decode(OnlyC, wire, stored=True) == OnlyC(1)
    with pytest.raises(ApiError) as after:
        codec.decode(OnlyC, wire)
    for e in (before.value, after.value):
        assert (e.name, e.data.get("why"), e.data.get("path")) == ("invalid", "extra_field", "$.later")


def test_method_arguments_and_answers_stay_strict():
    def put(spec: OnlyC) -> OnlyC: ...
    m = codec.MethodCodec(put)
    with pytest.raises(ApiError) as args:
        m.decode_params({"spec": {"a": 1, "later": 2}})
    with pytest.raises(ApiError) as answer:
        m.decode_result({"a": 1, "later": 2})
    assert args.value.data.get("why") == answer.value.data.get("why") == "extra_field"


def test_a_missing_required_field_of_a_stored_record_is_still_refused():
    with pytest.raises(ApiError) as e:
        codec.decode(OnlyD, {"b": "x"}, stored=True)
    assert (e.value.data.get("why"), e.value.data.get("path")) == ("missing_field", "$.a")
    assert codec.decode(OnlyD, {"a": 1}, stored=True) == OnlyD(1), "поле с умолчанием стало обязательным"


def test_a_wrong_value_of_a_stored_record_is_still_refused():
    with pytest.raises(ApiError) as e:
        codec.decode(OnlyC, {"a": "1", "later": 2}, stored=True)
    assert e.value.data.get("why") == "type"
