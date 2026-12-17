"""`host`: факты, которые служба хоста читает в `/proc`, `/sys`, `/lib/modules` и у программ
корня хоста, — по существу: какие ядра считаются, откуда слово питания, какое устройство у
корня, какие носители, чей конфиг sshd у OMV, как отказывает «кто держит порт».

Цена ошибки: ядро другой платы, принятое за ядро без модуля, — ложная тревога на каждом такте;
новое ядро без модуля, не замеченное, — загрузка в него оставляет хост без AWG; `/dev/root`,
отданный как есть, — SMART спрашивает несуществующее устройство; bind-монтирование, посчитанное
вторым носителем, — экран здоровья удваивает диск; конфиг OMV, не узнанный, — бот правит файл,
который OMV перепишет при следующем Apply.
"""
from __future__ import annotations

import os

import pytest

from awgbot.core.host.model import KERNEL, KERNELS
from awgbot.core.host import sshd as sshd_mod

from tests5.kit.core import outcome
from tests5.kit.core.models import SshdWorld

OSRELEASE = "/proc/sys/kernel/osrelease"
RUNNING = "6.12.25+rpt-rpi-v8"


def _kernel(system, name, module=None):
    """Каталог ядра в `/lib/modules`; `module` — где в нём модуль amneziawg (`None` — нет)."""
    system.dir(f"/lib/modules/{name}/kernel/drivers")
    if module is not None:
        system.file(f"/lib/modules/{name}/{module}/amneziawg.ko.xz", b"DUMMY")


# ── kernels ──────────────────────────────────────────────────────────────────
def test_only_kernels_this_machine_can_boot_into_count_and_those_without_the_module_are_named(core_system,
                                                                                              core_as):
    """Считаются ядра того же варианта, что запущенное, и не старше его; модуль ищется в
    updates/dkms, kernel/net и extra."""
    core_system.file(OSRELEASE, RUNNING + "\n", 0o444)
    _kernel(core_system, RUNNING, "updates/dkms")
    _kernel(core_system, "6.12.34+rpt-rpi-v8")                      # новее, без модуля
    _kernel(core_system, "6.12.40+rpt-rpi-v8", "extra")             # новее, модуль есть
    _kernel(core_system, "6.12.41+rpt-rpi-v8", "kernel/net")
    _kernel(core_system, "6.12.34+rpt-rpi-2712")                    # другая плата
    _kernel(core_system, "6.6.51+rpt-rpi-v8")                       # старее запущенного
    got = core_as("agent").call("host.kernels")
    assert (got.total, got.missing, got.missing_names) == (4, 1, ("6.12.34+rpt-rpi-v8",)), got


def test_an_empty_kernel_directory_is_a_kernel_without_the_module(core_system, core_as):
    core_system.file(OSRELEASE, RUNNING + "\n", 0o444)
    _kernel(core_system, RUNNING, "updates/dkms")
    core_system.dir("/lib/modules/6.12.50+rpt-rpi-v8")
    got = core_as("agent").call("host.kernels")
    assert (got.total, got.missing, got.missing_names) == (2, 1, ("6.12.50+rpt-rpi-v8",)), got


def test_names_are_capped_and_sorted_while_the_count_keeps_them_all(core_system, core_as):
    core_system.file(OSRELEASE, "6.1.0-rpi\n", 0o444)
    for n in range(KERNELS + 3):
        _kernel(core_system, f"6.1.{n + 10}-rpi")
    long_name = "6.1." + "9" * KERNEL + "-rpi"                      # того же варианта, длиннее предела имени
    _kernel(core_system, long_name)
    got = core_as("agent").call("host.kernels")
    assert got.missing == KERNELS + 4 and got.total == KERNELS + 4, got
    assert list(got.missing_names) == sorted(got.missing_names) and len(got.missing_names) == KERNELS, got
    assert long_name not in got.missing_names


def test_a_running_kernel_that_cannot_be_read_is_failed_read_not_a_guess(core_system, core_as):
    _kernel(core_system, RUNNING)
    core_system.unreadable(OSRELEASE)
    err = core_as("agent").refused("host.kernels")
    outcome.assert_refusal(err, "failed", "read")
    assert core_system.logical(str(err.data.get("path"))) == OSRELEASE, err


# ── throttled ────────────────────────────────────────────────────────────────
FIRMWARE = "/sys/devices/platform/soc/soc:firmware/get_throttled"


@pytest.mark.parametrize("text", ["0x50005\n", "50005\n"])
def test_the_power_word_comes_from_the_firmware_file_without_a_program(core_system, core_as, text):
    core_system.file(FIRMWARE, text, 0o444)
    core_system.install("vcgencmd")
    assert core_as("agent").call("host.throttled") == 0x50005
    assert core_system.calls("vcgencmd") == [], "файл прошивки есть, а программа всё равно спрошена"


def test_a_firmware_file_off_the_form_falls_back_to_the_program(core_system, core_as):
    core_system.file(FIRMWARE, "garbage\n", 0o444)
    core_system.program("vcgencmd", out="throttled=0x0\n", args=["get_throttled"])
    assert core_as("agent").call("host.throttled") == 0


def test_a_program_answer_off_the_form_is_a_refusal_not_zero(core_system, core_as):
    core_system.program("vcgencmd", out="error=1 error_msg=\"Command not registered\"\n", args=["get_throttled"])
    outcome.assert_refusal(core_as("agent").refused("host.throttled"), "failed", "output", program="vcgencmd")


# ── metrics: устройство корня, носители, процессор ───────────────────────────
def _proc(system, mounts, stat="cpu  10 0 10 80 0 0 0 0 0 0\nbtime 1763553600\n"):
    system.file("/proc/stat", stat, 0o444)
    system.file("/proc/uptime", "100.00 100.00\n", 0o444)
    system.file("/proc/mounts", mounts, 0o444)


def test_the_root_device_of_dev_root_is_named_by_its_number_in_sysfs(core_system, core_as):
    _proc(core_system, "/dev/root / ext4 rw 0 0\n")
    dev = os.stat(core_system.root).st_dev
    core_system.link(f"/sys/dev/block/{os.major(dev)}:{os.minor(dev)}",
                     "../../devices/platform/emmc2bus/mmc_host/mmc0/mmc0:0001/block/mmcblk0/mmcblk0p2")
    assert core_as("agent").call("host.metrics").root_dev == "/dev/mmcblk0"


@pytest.mark.parametrize("mounts, want", [
    ("/dev/sda2 / ext4 rw 0 0\n", "/dev/sda"),
    ("/dev/nvme0n1p3 / ext4 rw 0 0\n", "/dev/nvme0n1"),
    ("overlay / overlay rw 0 0\n", None),
    ("/dev/root / ext4 rw 0 0\n", None),                            # номера в sysfs нет — не угадываем
])
def test_the_root_device_is_the_block_device_of_the_root_partition(core_system, core_as, mounts, want):
    _proc(core_system, mounts)
    assert core_as("agent").call("host.metrics").root_dev == want


def test_disks_are_filesystems_with_data_once_per_device_root_first(core_system, core_as):
    for mnt in ("/srv/data", "/srv/bind", "/boot/firmware", "/var/lib/awg-agent"):
        core_system.dir(mnt)
    _proc(core_system, "/dev/sdb1 /srv/data ext4 rw 0 0\n/dev/sda1 / ext4 rw 0 0\n"
                       "/dev/sdb1 /srv/bind ext4 rw 0 0\n/dev/mmcblk0p1 /boot/firmware vfat rw 0 0\n"
                       "tmpfs /run tmpfs rw 0 0\n")
    got = core_as("agent").call("host.metrics")
    assert [d.mount for d in got.disks] == ["/", "/srv/data"], got.disks
    assert got.root is not None and got.root.mount == "/" and got.root.total >= got.root.used + got.root.avail, got.root
    assert got.data is not None and got.data.mount == "/", "каталог данных агента — на файловой системе корня"


def test_used_and_available_do_not_add_up_to_the_total_under_a_root_reserve(core_system, core_as, monkeypatch):
    """Свободное место — как у df: доступное без резерва суперпользователя. Отданное «всего
    минус занято» показало бы человеку место, которого процессы агента и бота не получат."""
    _proc(core_system, "/dev/sda1 / ext4 rw 0 0\n")
    real = os.statvfs
    root = str(core_system.root)

    def statvfs(path):
        if not os.fspath(path).startswith(root):
            return real(path)
        # 1000 блоков по 4096: свободно 300, из них 50 — резерв суперпользователя
        return os.statvfs_result((4096, 4096, 1000, 300, 250, 100, 50, 50, 0, 255))
    monkeypatch.setattr(os, "statvfs", statvfs)
    use = core_as("agent").call("host.metrics").root
    assert use is not None and (use.total, use.used, use.avail) == (1000 * 4096, 700 * 4096, 250 * 4096), use
    assert use.used + use.avail < use.total


def test_busy_cpu_time_is_everything_but_idle_and_iowait(core_system, core_as):
    _proc(core_system, "/dev/sda1 / ext4 rw 0 0\n", stat="cpu  10 5 10 70 5 0 0 0 0 0\nbtime 1763553600\n")
    cpu = core_as("agent").call("host.metrics").cpu
    assert cpu is not None and (cpu.busy, cpu.total) == (25, 100), cpu


# ── smart: «нечем смотреть» — не вердикт ─────────────────────────────────────
@pytest.mark.parametrize("code", [1, 2, 4, 2 | 8])
def test_a_command_line_device_or_smart_failure_is_no_verdict(core_system, core_as, code):
    """Биты 0–2 кода `smartctl` — смотреть нечем (в том числе устройство не открылось): `None`,
    даже если стоит и бит «диск сообщает об отказе»."""
    core_system.program("smartctl", out="Smartctl open device: /dev/sda failed: No such device\n", code=code)
    assert core_as("agent").call("host.smart", dev="/dev/sda") is None


# ── sshd у OMV ───────────────────────────────────────────────────────────────
OMV_CONFIG = "/etc/openmediavault/config.xml"


def test_on_omv_the_owner_is_omv_with_the_port_of_its_database(core_system, core_as):
    SshdWorld(core_system)
    core_system.file(OMV_CONFIG, "<config/>\n")
    core_system.program("omv-confdbadm", out='{"enable": true, "port": 2222}\n', args=["read", "conf.service.ssh"])
    got = core_as("agent").call("host.sshd_owner")
    assert (got.kind, got.port) == ("omv", 2222), got
    assert [core_system.logical(f) for f in got.files] == ["/etc/ssh/sshd_config"], got


def test_without_the_omv_config_its_database_does_not_make_an_owner(core_system, core_as):
    SshdWorld(core_system)
    core_system.program("omv-confdbadm", out='{"port": 2222}\n', args=["read", "conf.service.ssh"])
    assert core_as("agent").call("host.sshd_owner").kind == ""


def test_the_rules_of_the_omv_firewall_are_counted_from_its_database(core_gateway, core_system, core_as):
    core_system.program("omv-confdbadm", out='[{"uuid": "a"}, {"uuid": "b"}, {"uuid": "c"}]\n',
                        args=["read", "conf.system.network.iptables.rule"])
    assert core_as("agent").call("host.omv_firewall_rules") == 3


# ── port_busy: отказы той же формы, что у чтений программ ────────────────────
def test_port_busy_without_ss_is_unavailable_program(core_system, core_as):
    core_system.uninstall("ss")
    outcome.assert_refusal(core_as("agent").refused("host.port_busy", port=8080), "unavailable", "program",
                           program="ss")


def test_port_busy_that_ss_refuses_is_failed_exit_with_its_code(core_system, core_as):
    core_system.program("ss", code=1, err="Cannot open netlink socket: Permission denied\n")
    outcome.assert_refusal(core_as("agent").refused("host.port_busy", port=8080), "failed", "exit", program="ss",
                           code=1)


def test_port_busy_whose_ss_does_not_start_is_failed_spawn(core_system, core_as):
    core_system.unstartable("ss")
    outcome.assert_refusal(core_as("agent").refused("host.port_busy", port=8080), "failed", "spawn", program="ss")


def test_port_busy_whose_ss_does_not_answer_is_failed_timeout(core_system, core_as, core_scaled):
    core_scaled(sshd_mod.READ_S)
    core_system.program("ss", hang=True)
    outcome.assert_refusal(core_as("agent").refused("host.port_busy", port=8080), "failed", "timeout",
                           program="ss")
