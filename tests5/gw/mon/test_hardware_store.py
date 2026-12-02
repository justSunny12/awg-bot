"""Запись железа монитора: слово питания — `null` либо `{now, ever}`; чтение не превращает «слова нет» в «питание
в порядке».

Цена ошибки: запись прежней или чужой формы читается пустыми кодами — панель шлюза говорит «питание ОК» о хосте,
где слово не читали; либо незнакомый код в списке роняет чтение всего железа.
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.gw.mon.model import Hardware, Module, Power
from awgbot.agent.gw.mon.store import hardware_of, hardware_rec
from awgbot.proto.types import Moment

AT = Moment("2026-09-15T12:00:00+05:00")


def _hw(power: Power | None) -> Hardware:
    return Hardware(hostname="gw-DUMMY", temp_mc=48_000, power=power, smart="ok", kernels_total=2,
                    kernels_missing=(), module=Module(version="1.0.0", srcversion="DUMMY", tag=""), at=AT)


def _through_json(h: Hardware) -> Hardware | None:
    # запись ложится в состояние строкой JSON — проверяется то, что переживает сериализацию
    return hardware_of(json.loads(json.dumps(hardware_rec(h))))


@pytest.mark.parametrize("power", [None, Power(now=(), ever=()),
                                   Power(now=("under_voltage",), ever=("throttled", "soft_temp_limit"))])
def test_the_power_word_round_trips_as_it_was(power):
    assert _through_json(_hw(power)) == _hw(power)


def test_no_word_is_written_as_null_not_as_empty_codes():
    rec = hardware_rec(_hw(None))
    assert "power" in rec and rec["power"] is None
    assert not {"throttled_now", "throttled_ever"} & set(rec), "в записи остались прежние ключи питания"


@pytest.mark.parametrize("raw_power", ["absent", None, [], "ok", 0, ["under_voltage"]])
def test_a_power_key_that_is_not_an_object_reads_as_no_word(raw_power):
    raw = dict(hardware_rec(_hw(Power(now=(), ever=()))))
    if raw_power == "absent":
        del raw["power"]
    else:
        raw["power"] = raw_power
    got = hardware_of(raw)
    assert got is not None and got.power is None, f"{raw_power!r} прочитано как известное слово"


def test_the_former_form_of_the_record_is_not_read_as_a_clean_word():
    raw = dict(hardware_rec(_hw(None)))
    del raw["power"]
    raw.update(throttled_now=[], throttled_ever=[])
    got = hardware_of(raw)
    assert got is not None and got.power is None


def test_an_unknown_code_is_dropped_and_the_known_ones_stay():
    raw = dict(hardware_rec(_hw(None)))
    raw["power"] = {"now": ["under_voltage", "DUMMY-code", 7], "ever": ["throttled"]}
    got = hardware_of(raw)
    assert got is not None and got.power == Power(now=("under_voltage",), ever=("throttled",))


def test_a_missing_slice_inside_the_word_is_empty():
    raw = dict(hardware_rec(_hw(None)))
    raw["power"] = {"now": ["freq_capped"]}
    got = hardware_of(raw)
    assert got is not None and got.power == Power(now=("freq_capped",), ever=())
