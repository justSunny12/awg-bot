"""Имя машины в замере ресурсов: `Resources.hostname` — что сказала машина каждым замером; не узнать — `None`, а
замер цел; запись последнего замера хранит имя и читает запись прежнего вида; провод везёт имя без потерь.

Цена ошибки: клиенту нечем назвать машину, о которой он показывает замер; сбой имени теряет весь замер; запись,
снятая до появления поля, перестаёт читаться — «ещё не мерили» после обновления.
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.health import api as health_api
from awgbot.agent.health import calc
from awgbot.agent.health.model import Disk, Load, Resources
from awgbot.proto.codec import MethodCodec
from awgbot.proto.errors import ApiError
from tests5.kit import FakeHost
from tests5.kit.clock import T0

from . import _make

AT = T0.isoformat(timespec="seconds")


def _host(n: int = 2) -> FakeHost:
    host = FakeHost()
    for m in _make.loads(*[50] * n):
        host.answer("host.metrics", m)
    return host


def _refuse() -> str:
    raise OSError("DUMMY")


def test_measure_names_the_machine(tmp_path):
    st = _make.health_stand(tmp_path, host=_host())
    assert st.api.measure().hostname == _make.HOSTNAME, "замер не называет машину"
    assert st.api.resources().hostname == _make.HOSTNAME, "показ ресурсов потерял имя машины"


def test_the_tick_names_the_machine_and_asks_each_time(tmp_path):
    names = iter(["awg-node-1", "awg-node-2"])
    st = _make.health_stand(tmp_path, host=_host(3), hostname=lambda: next(names))
    st.tick("health.measure")
    assert st.api.resources().hostname == "awg-node-1", "такт не называет машину"
    st.tick("health.measure")
    assert st.api.resources().hostname == "awg-node-2", "имя машины запомнено, а не спрошено замером"


@pytest.mark.parametrize("hostname", [_refuse, lambda: ""], ids=["oserror", "empty"])
def test_an_unknown_name_is_none_and_the_rest_of_the_measure_stays(tmp_path, hostname):
    st = _make.health_stand(tmp_path, host=_host(), hostname=hostname)
    got = st.api.measure()
    assert got.hostname is None, "не узнанное имя — не «не узнать»"
    assert got.cpu is not None and got.cpu.shown == 50, "сбой имени задел процессор"
    assert got.ram is not None and got.ram.shown == 50 and got.disk is not None and got.disk.shown == 50
    assert got.uptime == 3600 and got.disks, "сбой имени задел прочие поля замера"
    assert st.api.resources() == got, "замер без имени не записан"


def test_a_too_long_name_is_cut_to_the_contract(tmp_path):
    st = _make.health_stand(tmp_path, host=_host(), hostname=lambda: "n" * 80)
    assert st.api.measure().hostname == "n" * 64


def _resources(hostname: str | None) -> Resources:
    return Resources(cpu=Load(shown=12, centi=1234), ram=Load(shown=50, centi=5000), disk=None, disk_avail=700,
                     ram_total=1000, ram_available=500, disks=[Disk(mount="/", total=1000, used=300)], uptime=60,
                     hostname=hostname, at=AT, fresh=False)


@pytest.mark.parametrize("hostname", ["awg-node-1", None])
def test_the_record_keeps_the_name(hostname):
    r = _resources(hostname)
    assert calc.decode(calc.encode(r)) == r, "запись замера теряет имя машины"


def test_a_record_of_the_former_form_reads_with_no_name():
    raw = json.loads(calc.encode(_resources("awg-node-1")))
    del raw["hostname"]
    got = calc.decode(json.dumps(raw))
    assert got is not None, "запись без имени машины перестала читаться"
    assert got.hostname is None and got == _resources(None)


@pytest.mark.parametrize("bad", [17, "", ["awg"], None])
def test_a_name_not_of_the_form_reads_as_none(bad):
    raw = json.loads(calc.encode(_resources("awg-node-1")))
    raw["hostname"] = bad
    got = calc.decode(json.dumps(raw))
    assert got is not None and got.hostname is None


def test_the_wire_carries_the_name_of_the_resources(tmp_path):
    st = _make.health_stand(tmp_path, host=_host())
    value = st.api.measure()
    codec = MethodCodec(health_api.Api.resources, owner=health_api.__name__)
    wire = json.loads(json.dumps(codec.encode_result(value)))
    assert wire["hostname"] == _make.HOSTNAME, "провод не везёт имя машины"
    assert codec.decode_result(wire) == value
    wire["hostname"] = None
    assert codec.decode_result(wire).hostname is None


def test_the_wire_refuses_an_empty_or_too_long_name():
    codec = MethodCodec(health_api.Api.resources, owner=health_api.__name__)
    for bad in ("", "n" * 65):
        with pytest.raises(ApiError):
            codec.encode_result(_resources(bad))
