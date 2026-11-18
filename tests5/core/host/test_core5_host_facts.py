"""`host`: факты о самом хосте — загрузка, замеры, SMART, слово питания, модуль ядра AWG,
покрытие ядер, другие хозяева файервола. Агент файлов ядра не читает: всё — здесь.

Цена ошибки: «не прочитано», отданное нулями или пустым замером, — экран здоровья рисует
выдуманные проценты, а тревога о памяти или диске молчит; вердикт SMART по слову «failed»
— ошибка открытия устройства объявляет здоровый диск умирающим; «нечем посмотреть»,
отданное как «здоров», прячет отказ диска; слово питания, принятое за 0 без программы, —
«питание в порядке» там, где его не спрашивали.
"""
from __future__ import annotations

import pytest

from tests5.kit.core import outcome

BOOT_ID = "00000000-0000-4000-8000-000000000001"   # заглушка по форме идентификатора загрузки
STAT = "cpu  10 0 10 80 0 0 0 0 0 0\ncpu0 10 0 10 80 0 0 0 0 0 0\nbtime 1763553600\n"
MEMINFO = "MemTotal:        2000000 kB\nMemFree:          500000 kB\nMemAvailable:    1500000 kB\n"


def _facts(system, *, model=None, temp=None):
    system.file("/proc/sys/kernel/random/boot_id", BOOT_ID + "\n", 0o444)
    system.file("/proc/stat", STAT, 0o444)
    system.file("/proc/meminfo", MEMINFO, 0o444)
    system.file("/proc/uptime", "4242.71 9000.00\n", 0o444)
    system.file("/proc/mounts", "/dev/sda1 / ext4 rw,relatime 0 0\nproc /proc proc rw 0 0\n", 0o444)
    if model is not None:
        system.file("/proc/device-tree/model", model, 0o444)
    if temp is not None:
        system.file("/sys/class/thermal/thermal_zone0/temp", temp, 0o444)


# ── boot ─────────────────────────────────────────────────────────────────────
def test_boot_names_the_kernel_boot_id_and_the_moment(core_system, core_as):
    _facts(core_system)
    got = core_as("agent").call("host.boot")
    assert got.id == BOOT_ID, got
    outcome.check_answer("host.boot", got)


def test_an_unreadable_boot_id_is_failed_read_not_a_new_boot(core_system, core_as):
    _facts(core_system)
    core_system.unreadable("/proc/sys/kernel/random/boot_id")
    err = core_as("agent").refused("host.boot")
    outcome.assert_refusal(err, "failed", "read")
    assert core_system.logical(str(err.data.get("path"))) == "/proc/sys/kernel/random/boot_id", err


# ── metrics ──────────────────────────────────────────────────────────────────
def test_metrics_carry_raw_counters_memory_uptime_and_the_board_word(core_system, core_as):
    _facts(core_system, model=b"Raspberry Pi 4 Model B Rev 1.4\x00", temp="48312\n")
    got = core_as("agent").call("host.metrics")
    assert got.cpu is not None and (got.cpu.busy, got.cpu.total) == (20, 100), got.cpu
    assert (got.ram_total, got.ram_available) == (2000000 * 1024, 1500000 * 1024), got
    assert got.uptime == 4242, got
    assert got.soc_temp_mc == 48312 and got.board is True, got


def test_what_is_not_there_is_none_in_its_field_and_not_a_refusal(core_system, core_as):
    _facts(core_system)
    core_system.remove("/proc/meminfo")
    got = core_as("agent").call("host.metrics")
    assert got.ram_total is None and got.ram_available is None, got
    assert got.cpu is not None and got.uptime == 4242, got
    assert got.soc_temp_mc is None and got.board is False, "без датчика и без слова платы — None и False"


def test_metrics_with_only_the_root_filesystem_readable_are_an_answer_not_a_refusal(core_system, core_as):
    """`/proc` не читается, а файловая система корня меряется — прочиталось хоть что-то: ответ
    с `None` в полях `/proc`, не отказ (отказ — когда не прочиталось ничего, и корень тоже)."""
    for path in ("/proc/stat", "/proc/meminfo", "/proc/uptime", "/proc/mounts"):
        core_system.unreadable(path)
    got = core_as("agent").call("host.metrics")
    assert (got.cpu, got.ram_total, got.ram_available, got.uptime) == (None, None, None, None), got
    assert got.root is not None and got.root.mount == "/", got


# ── fw_rivals ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("conf, want", [("ENABLED=yes\n", True), ("ENABLED=no\n", False), (None, False)])
def test_ufw_counts_as_a_rival_only_when_its_config_enables_it(core_system, core_as, conf, want):
    if conf is not None:
        core_system.file("/etc/ufw/ufw.conf", conf)
    core_system.program("systemctl", out="inactive\n", code=3, has=["firewalld.service"])
    core_system.program("systemctl", out="ActiveState=inactive\n", code=0, args=["show"], has=["firewalld.service"])
    got = core_as("agent").call("host.fw_rivals")
    assert got.ufw is want, got


def test_an_active_firewalld_is_a_rival(core_system, core_as):
    core_system.program("systemctl", out="active\n", code=0, has=["firewalld.service"])
    core_system.program("systemctl", out="ActiveState=active\n", code=0, args=["show"], has=["firewalld.service"])
    assert core_as("agent").call("host.fw_rivals").firewalld is True


# ── smart ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("code, want", [(0, "OK"), (8, "FAIL"), (8 | 64, "FAIL")])
def test_the_smart_verdict_comes_from_the_bits_of_the_exit_code(core_system, core_as, code, want):
    core_system.program("smartctl", out="SMART overall-health self-assessment test result: PASSED\n", code=code)
    assert core_as("agent").call("host.smart", dev="/dev/sda") == want


def test_a_device_that_cannot_be_opened_is_never_a_failing_disk_by_its_word(core_system, core_as):
    """Ошибка открытия устройства пишет «failed» — это не вердикт «диск умирает»."""
    core_system.program("smartctl", out="Smartctl open device: /dev/sda failed: No such device\n", code=2)
    assert core_as("agent").call("host.smart", dev="/dev/sda") is None


def test_without_smartctl_there_is_no_verdict_not_ok(core_system, core_as):
    core_system.uninstall("smartctl")
    assert core_as("agent").call("host.smart", dev="/dev/sda") is None


@pytest.mark.parametrize("dev", ["sda", "/dev/../etc/shadow", "/dev/sda;reboot", "-a"])
def test_a_device_out_of_shape_reaches_no_program(core_system, core_as, dev):
    core_system.install("smartctl")
    with pytest.raises(Exception) as e:
        core_as("agent").raw("host.smart", {"dev": dev})
    assert getattr(e.value, "name", None) == "invalid", e.value
    assert core_system.calls("smartctl") == [], "устройство не по форме дошло до программы"


# ── throttled ────────────────────────────────────────────────────────────────
def test_the_power_word_comes_from_vcgencmd_without_the_firmware_file(core_system, core_as):
    core_system.program("vcgencmd", out="throttled=0x50005\n", args=["get_throttled"])
    assert core_as("agent").call("host.throttled") == 0x50005


def test_without_the_file_and_the_program_there_is_nothing_to_ask(core_system, core_as):
    core_system.uninstall("vcgencmd")
    assert core_as("agent").call("host.throttled") is None


# ── awg_module ───────────────────────────────────────────────────────────────
def test_the_module_version_and_srcversion_come_from_modinfo(core_system, core_as):
    core_system.program("modinfo", out="filename: /lib/modules/x/amneziawg.ko\nversion: 1.0.20250101\n"
                                       "parm: version:not this one\nsrcversion: 0123456789ABCDEF01234567\n")
    got = core_as("agent").call("host.awg_module")
    assert (got.version, got.srcversion) == ("1.0.20250101", "0123456789ABCDEF01234567"), got


def test_a_module_modinfo_does_not_find_is_two_empty_strings(core_system, core_as):
    core_system.program("modinfo", err="modinfo: ERROR: Module amneziawg not found.\n", code=1)
    got = core_as("agent").call("host.awg_module")
    assert (got.version, got.srcversion) == ("", ""), got


def test_without_modinfo_the_module_is_unknown_not_absent(core_system, core_as):
    core_system.uninstall("modinfo")
    outcome.assert_refusal(core_as("agent").refused("host.awg_module"), "unavailable", "program", program="modinfo")


# ── kernels ──────────────────────────────────────────────────────────────────
def test_kernels_without_any_installed_kernel_count_nothing(core_system, core_as):
    got = core_as("agent").call("host.kernels")
    assert (got.total, got.missing, got.missing_names) == (0, 0, ()), got

