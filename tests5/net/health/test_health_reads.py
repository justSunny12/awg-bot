"""Чтения `health`: загрузка хоста, ресурсы и «🔄 Обновить», доступная память, модуль AWG, железо шлюза, длина
серии; шаг старта «хост перезагружался»; замечание о месте под данными.

Цена ошибки: модули, сверяющие «ядро обнулилось» по загрузке, видят перезагрузку на каждом старте процесса (или
не видят её вовсе); «не узнать» становится нулём на экране; монитор шлюза называет не те ядра без модуля AWG или ни одного; SMART «не смотрели»
выглядит как «здоров».
"""
from __future__ import annotations

import pytest

from awgbot.agent.health.model import KERNEL_NAMES, AwgModule, Boot, Disk
from awgbot.core.host.model import AwgModule as HostAwgModule
from awgbot.core.host.model import Boot as HostBoot
from awgbot.core.host.model import DiskUse, Kernels
from awgbot.proto.errors import ApiError
from tests5.kit import FakeHost, refused
from tests5.kit.clock import T0

from . import _make

AT = T0.isoformat(timespec="seconds")
REBOOTED = "evt_health_host_rebooted"


def _unavailable(e: ApiError, op: str) -> None:
    assert e.name == "unavailable", "отказ службы хоста не общей формы"
    assert (e.data.get("via"), e.data.get("op")) == ("core", op), "отказ не называет операцию хоста"


# ── загрузка ─────────────────────────────────────────────────────────────────

def test_boot_is_read_once_per_process(tmp_path):
    host = FakeHost().answer("host.boot", HostBoot(id="DUMMY-boot-1", at=AT))
    st = _make.health_stand(tmp_path, host=host)
    assert st.api.boot() == Boot(id="DUMMY-boot-1", at=AT)
    assert st.api.boot() == Boot(id="DUMMY-boot-1", at=AT)
    assert host.ops().count("host.boot") == 1, "загрузка перечитывается у службы хоста на каждый вызов"


def test_an_unread_boot_is_the_host_refusal_as_it_is(tmp_path):
    host = FakeHost().refuse("host.boot", "failed", why="read")
    st = _make.health_stand(tmp_path, host=host)
    e = refused(st.api.boot)
    _unavailable(e, "host.boot")
    assert e.data.get("why") == "read"


def _boot_step(st):
    ran = st.start()
    assert "health.boot_seen" in ran, "шага старта «загрузка увидена» нет"


def test_the_first_boot_ever_seen_is_not_a_reboot(tmp_path):
    host = FakeHost().answer("host.boot", HostBoot(id="DUMMY-boot-1", at=AT))
    host.answer("host.metrics", _make.metrics())
    st = _make.health_stand(tmp_path, host=host)
    _boot_step(st)
    assert st.events.of(REBOOTED) == [], "первая виденная загрузка названа перезагрузкой"


def test_the_same_boot_after_a_restart_of_the_process_is_not_a_reboot(tmp_path):
    host = FakeHost().answer("host.boot", HostBoot(id="DUMMY-boot-1", at=AT))
    host.answer("host.metrics", _make.metrics())
    st = _make.health_stand(tmp_path, host=host)
    _boot_step(st)
    again = _make.rebuild(st)
    for step in again.starts:
        step.run()
    assert st.events.of(REBOOTED) == [], "перезапуск процесса без перезагрузки назван перезагрузкой"


def test_a_new_boot_is_a_reboot_told_once_with_the_role_variant(tmp_path):
    host = FakeHost().answer("host.boot", HostBoot(id="DUMMY-boot-1", at=AT))
    host.answer("host.metrics", _make.metrics())
    st = _make.health_stand(tmp_path, host=host)
    _boot_step(st)
    host.reset("host.boot")
    host.answer("host.boot", HostBoot(id="DUMMY-boot-2", at=AT))
    again = _make.rebuild(st)
    for step in again.starts:
        step.run()
    assert st.events.kinds() == [(REBOOTED, "server")], "перезагрузка не сказана или сказана не вариантом роли"
    third = _make.rebuild(st)
    for step in third.starts:
        step.run()
    assert st.events.kinds() == [(REBOOTED, "server")], "одна перезагрузка сказана дважды"


def test_on_the_gateway_the_reboot_is_its_variant(tmp_path):
    host = FakeHost().answer("host.boot", HostBoot(id="DUMMY-boot-1", at=AT))
    host.answer("host.metrics", _make.metrics())
    st = _make.health_stand(tmp_path, host=host, role="gateway")
    _boot_step(st)
    host.reset("host.boot")
    host.answer("host.boot", HostBoot(id="DUMMY-boot-2", at=AT))
    for step in _make.rebuild(st).starts:
        step.run()
    assert st.events.kinds() == [(REBOOTED, "gateway")]


# ── ресурсы и замер ──────────────────────────────────────────────────────────

def test_resources_are_none_until_measured(tmp_path):
    st = _make.health_stand(tmp_path)
    assert st.api.resources() is None, "ресурсы выдуманы до первого замера"
    assert st.fakehost.ops() == [], "показ ресурсов пошёл к службе хоста"


def test_measure_takes_two_readings_writes_and_resources_shows_it_without_the_host(tmp_path):
    host = FakeHost()
    disks = (DiskUse(mount="/", total=1000, used=250, avail=700), DiskUse(mount="/srv", total=4000, used=1000, avail=3000))
    host.answer("host.metrics", _make.metrics(cpu=(0, 0), ram=(1000, 250), data=(1000, 250), avail=700, disks=disks))
    host.answer("host.metrics", _make.metrics(cpu=(500, 1000), ram=(1000, 250), data=(1000, 250), avail=700, disks=disks))
    st = _make.health_stand(tmp_path, host=host)
    got = st.api.measure()
    assert host.ops() == ["host.metrics", "host.metrics"], "загрузка процессора не по двум чтениям"
    assert got.cpu is not None and got.cpu.shown == 50, "процессор не по разнице двух чтений"
    assert got.ram is not None and got.ram.shown == 75, "память — не доля занятого"
    assert got.disk is not None and got.disk.shown == 25, "диск — не по каталогу данных"
    assert got.disk_avail == 700, "свободное место — не доступное без резерва суперпользователя"
    assert (got.ram_total, got.ram_available) == (1000, 250)
    assert got.disks == [Disk(mount="/", total=1000, used=250), Disk(mount="/srv", total=4000, used=1000)]
    assert st.api.resources() == got, "показ ресурсов — не последний замер"
    assert host.ops() == ["host.metrics", "host.metrics"], "показ ресурсов ходил к службе хоста"


def test_measure_after_a_tick_is_one_reading_against_the_base_of_the_tick(tmp_path):
    """После такта замер по кнопке — одно чтение: загрузка процессора за время с прошлого такта, а не за
    четверть секунды обработки самого запроса; база такта при этом не сдвигается."""
    host = FakeHost()
    for m in _make.loads(10, 10, 60, 30):
        host.answer("host.metrics", m)
    st = _make.health_stand(tmp_path, host=host)
    st.tick("health.measure")                             # первый такт процесса: два чтения
    before = len(host.ops())
    got = st.api.measure()
    assert len(host.ops()) == before + 1, "замер по кнопке после такта — не одно чтение"
    assert got.cpu is not None and got.cpu.shown == 60, "загрузка процессора — не разница с чтением такта"
    st.tick("health.measure")
    assert st.api.resources().cpu.shown == 45, "замер по кнопке сдвинул базу такта"


def test_measure_moves_no_series(tmp_path):
    host = FakeHost()
    for m in _make.loads(*[99] * 8):
        host.answer("host.metrics", m)
    st = _make.health_stand(tmp_path, host=host, settings={"app.monitoring.alert_streak": 1})
    for _ in range(4):
        st.api.measure()
    assert st.events.kinds() == [], "«🔄 Обновить» двигает серии тревог"


def test_a_refused_measure_is_the_common_form_and_the_last_reading_stays(tmp_path):
    host = FakeHost()
    host.answer("host.metrics", _make.metrics(cpu=(0, 0)))
    host.answer("host.metrics", _make.metrics(cpu=(100, 1000)))
    st = _make.health_stand(tmp_path, host=host)
    first = st.api.measure()
    host.reset("host.metrics")
    host.refuse("host.metrics", "failed", why="read")
    _unavailable(refused(st.api.measure), "host.metrics")
    assert st.api.resources() == first, "отказ замера стёр прежний замер"


# ── модуль AWG ───────────────────────────────────────────────────────────────

def test_awg_module_is_what_the_host_says(tmp_path):
    host = FakeHost().answer("host.awg_module", HostAwgModule(version="1.0.20250101", srcversion="DUMMYSRC"))
    st = _make.health_stand(tmp_path, host=host)
    assert st.api.awg_module() == AwgModule(version="1.0.20250101", srcversion="DUMMYSRC")


def test_no_awg_module_is_two_empty_strings(tmp_path):
    host = FakeHost().answer("host.awg_module", HostAwgModule(version="", srcversion=""))
    st = _make.health_stand(tmp_path, host=host)
    assert st.api.awg_module() == AwgModule(version="", srcversion="")


# ── железо шлюза ─────────────────────────────────────────────────────────────

def _hw_host(*, smart="OK", throttled=0x50005, kernels=None, root_dev="/dev/sda", board=True):
    host = FakeHost()
    host.answer("host.metrics", _make.metrics(temp_mc=61_500, board=board, root_dev=root_dev))
    host.answer("host.throttled", throttled)
    host.answer("host.smart", smart)
    host.answer("host.kernels", kernels or _make.kernels(3, ()))
    return host


def test_hardware_names_temperature_power_smart_and_kernels(tmp_path):
    names = ("6.12.1-v8", "6.12.2-v8")
    host = _hw_host(smart="FAIL", kernels=_make.kernels(4, names))
    st = _make.health_stand(tmp_path, host=host, role="gateway")
    hw = st.api.hardware()
    assert (hw.temp_mc, hw.throttled, hw.smart) == (61_500, 0x50005, "fail")
    assert "board" not in type(hw).__dataclass_fields__, "признак платы вышел наружу без читателя"
    assert (hw.kernels_total, hw.kernels_missing, hw.missing_names) == (4, 2, names), "ядра без модуля названы не те"
    assert host.calls_of("host.smart") == [{"dev": "/dev/sda"}], "SMART спрошен не у корневого носителя"


def test_hardware_without_the_static_part_does_not_touch_the_disk_and_the_kernels(tmp_path):
    """Температура и питание спрашиваются каждым тактом монитора, носитель и ядра — редко: чтение без статики их
    не трогает вовсе (диск не будится), поля — как «не узнать»."""
    host = _hw_host(smart="FAIL", kernels=_make.kernels(4, ("6.12.1-v8",)))
    hw = _make.health_stand(tmp_path, host=host, role="gateway").api.hardware(static=False)
    assert (hw.temp_mc, hw.throttled) == (61_500, 0x50005)
    assert (hw.smart, hw.kernels_total, hw.kernels_missing, hw.missing_names) == (None, None, None, ())
    assert host.calls_of("host.smart") == [] and host.calls_of("host.kernels") == []


def test_a_memory_card_is_not_asked_for_smart(tmp_path):
    """Карта памяти SMART не отдаёт: спрашивать её незачем, а «не смотрели» — не «здоров»."""
    host = _hw_host(root_dev="/dev/mmcblk0")
    hw = _make.health_stand(tmp_path, host=host, role="gateway").api.hardware()
    assert hw.smart is None and host.calls_of("host.smart") == [], "SMART спрошен у карты памяти"


def test_hardware_names_at_most_sixteen_kernels_and_counts_all(tmp_path):
    names = tuple(f"6.12.{i}-v8" for i in range(20))
    host = _hw_host(kernels=Kernels(total=24, missing=20, missing_names=names[:16]))
    hw = _make.health_stand(tmp_path, host=host, role="gateway").api.hardware()
    assert len(hw.missing_names) == KERNEL_NAMES == 16, "имён ядер больше предела или меньше данного"
    assert hw.missing_names == names[:16] and hw.kernels_missing == 20, "счёт ядер без модуля потерян"


def test_one_unread_part_of_the_hardware_is_none_in_its_field_only(tmp_path):
    host = _hw_host()
    host.reset("host.kernels")
    host.refuse("host.kernels", "failed", why="read")
    host.reset("host.smart")
    host.answer("host.smart", None)
    hw = _make.health_stand(tmp_path, host=host, role="gateway").api.hardware()
    assert (hw.kernels_total, hw.kernels_missing, hw.missing_names) == (None, None, ()), \
        "ядра «не узнать» стали нулём"
    assert hw.smart is None, "SMART «не смотрели» стал «здоров»"
    assert (hw.temp_mc, hw.throttled) == (61_500, 0x50005), "отказ одного чтения стёр остальные поля"


@pytest.mark.parametrize("static", [True, False])
def test_off_a_board_the_power_word_is_not_asked(tmp_path, static):
    """Вне одноплатника слова питания нет: служба хоста не спрашивается (ни запуска программы, ни строки журнала
    каждым тактом), слово — `None`, а не «чисто»."""
    host = _hw_host(board=False, throttled=0)
    hw = _make.health_stand(tmp_path, host=host, role="gateway").api.hardware(static=static)
    assert hw.throttled is None and host.calls_of("host.throttled") == [], "слово питания спрошено вне платы"
    assert hw.temp_mc == 61_500


def test_on_a_board_the_power_word_is_asked_every_read(tmp_path):
    host = _hw_host(throttled=0)
    api = _make.health_stand(tmp_path, host=host, role="gateway").api
    assert api.hardware().throttled == 0 and api.hardware(static=False).throttled == 0
    assert len(host.calls_of("host.throttled")) == 2


def test_an_unread_measure_leaves_the_board_unknown_and_the_word_unasked(tmp_path):
    host = _hw_host()
    host.reset("host.metrics")
    host.refuse("host.metrics", "failed", why="read")
    hw = _make.health_stand(tmp_path, host=host, role="gateway").api.hardware()
    assert hw.throttled is None and hw.temp_mc is None
    assert host.calls_of("host.throttled") == [], "плата неизвестна, а слово питания спрошено"


# ── длина серии ──────────────────────────────────────────────────────────────

def test_alert_streak_is_the_setting_as_it_is_now(tmp_path):
    st = _make.health_stand(tmp_path, role="gateway", settings={"app.monitoring.alert_streak": 7})
    assert st.api.alert_streak() == 7
    st.conf.change("app.monitoring.alert_streak", 3)
    assert st.api.alert_streak() == 3, "правка длины серии не видна монитору шлюза без перезапуска"
    assert st.fakehost.ops() == [], "длина серии читалась у службы хоста"


# ── замечание при запуске ────────────────────────────────────────────────────

def test_little_room_under_the_data_folder_is_a_remark(tmp_path):
    host = FakeHost().answer("host.metrics", _make.metrics(data=(1000 * _make.MB, 950 * _make.MB)))
    st = _make.health_stand(tmp_path, host=host)
    got = [r for r in st.remarks() if r.code == "disk_low"]
    assert len(got) == 1, "мало места под данными — без замечания"
    assert got[0].data.get("need_mb") == 200 and int(got[0].data.get("free_mb", 10**9)) < 200


@pytest.mark.parametrize("role", ["gateway"])
def test_little_room_is_a_remark_of_the_server_only(tmp_path, role):
    host = FakeHost().answer("host.metrics", _make.metrics(data=(1000 * _make.MB, 950 * _make.MB)))
    st = _make.health_stand(tmp_path, host=host, role=role)
    assert [r for r in st.remarks() if r.code == "disk_low"] == [], "замечание о месте — не у сервера"
    assert "host.metrics" not in host.ops(), "место под данными проверялось не у сервера"


def test_the_room_is_what_is_available_without_the_superuser_reserve(tmp_path):
    """Незанятого много, но почти всё — резерв суперпользователя: агенту достанется только доступное."""
    host = FakeHost().answer("host.metrics", _make.metrics(data=(1000 * _make.MB, 500 * _make.MB), avail=50 * _make.MB))
    st = _make.health_stand(tmp_path, host=host)
    got = [r for r in st.remarks() if r.code == "disk_low"]
    assert len(got) == 1 and got[0].data.get("free_mb") == 50, "место посчитано вместе с резервом суперпользователя"


def test_enough_room_is_no_remark(tmp_path):
    host = FakeHost().answer("host.metrics", _make.metrics(data=(100 * 1024 * _make.MB, 10 * _make.MB)))
    st = _make.health_stand(tmp_path, host=host)
    assert [r.code for r in st.remarks()] == [], "замечание о месте при свободном диске"


def test_the_host_alerts_switch_is_read_as_it_is_now(tmp_path):
    st = _make.health_stand(tmp_path, role="gateway", settings={"resource_alerts.enabled": True})
    assert st.api.alerts_on() is True
    st.conf.change("resource_alerts.enabled", False)
    assert st.api.alerts_on() is False, "выключенные алерты хоста не видны монитору шлюза без перезапуска"
