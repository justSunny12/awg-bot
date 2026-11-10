"""core: факты о хосте (`core/host/facts.py`) — вердикт SMART (`smartctl`),
слово питания платы (`vcgencmd`), модуль ядра AWG (`modinfo`) — и уборка
прежних сборок модуля ядра скриптом поставки.

Хост — подставной (`FakeHost`): программы — его ответы, видно каждую команду,
её срок и окружение.

Цена ошибки:
- отказ или срок программы принят за ответ — «диск здоров», «питание в норме»,
  «модуля нет»: панель шлюза молчит ровно там, где смотреть перестали;
- вердикт SMART взят по слову в выводе — здоровому диску рисуют FAIL;
- имя устройства от соседа ушло программе ключом или путём наверх;
- вывод не по форме принят за слово питания или версию модуля;
- скрипт уборки запущен не из каталога поставки или с чужим манифестом;
- отказ скрипта уборки стал отказом операции — финал переезда решил бы, что
  служба хоста недоступна, хотя скрипт просто отказался убирать.
"""
from __future__ import annotations

import pytest

from awgbot.common import timeouts
from awgbot.core.host import api as host_api
from awgbot.core.host import facts as F
from awgbot.core.host.facts import Facts
from awgbot.core.host.model import AwgModule, Script
from awgbot.core.os.host import Done
from awgbot.core.os.programs import PROGRAMS
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import kind_of, ops_of, time_ms
from awgbot.proto.transport.inproc import InProc
from tests.corekit import SCRIPTS, FakeHost, HostFacts, core_over

pytestmark = pytest.mark.unit

TIMEOUT = {"why": "timeout", "tail": ""}
SMARTCTL = ("smartctl", "-H")
VCGENCMD = ("vcgencmd", "get_throttled")
MODINFO = ("modinfo", "amneziawg")
PRUNE = (SCRIPTS + "awg-kernel-install.sh", "prune")
MODINFO_OUT = ("filename:       /lib/modules/6.12.47/updates/dkms/amneziawg.ko.xz\n"
               "alias:          rtnl-link-amneziawg\n"
               "version:        3.1.20260812\n"
               "author:         Jason A. Donenfeld <Jason@zx2c4.com>\n"
               "description:    WireGuard secure network tunnel\n"
               "srcversion:     0A1B2C3D4E5F60718293A4B5\n"
               "depends:        udp_tunnel,ip6_udp_tunnel\n"
               "parm:           version:int\n")


class _M:
    def __init__(self, scripts=SCRIPTS):
        self.host = FakeHost(scripts=(SCRIPTS,))
        self.kit = HostFacts(self.host)
        self.facts = Facts(self.host, scripts=scripts)

    def last(self):
        return [e for e in self.host.events if e.kind == "run"][-1]


@pytest.fixture()
def m():
    return _M()


# ── договор и перечень программ ──────────────────────────────────────────────

def test_the_contract_marks_reads_and_the_action_and_the_terms_fit_the_classes():
    ops = ops_of(host_api.Api, "host")
    assert {"smart", "throttled", "awg_module", "awg_prune"} <= set(ops)
    assert {n: kind_of(ops[n]) for n in ("smart", "throttled", "awg_module", "awg_prune")} == {
        "smart": "read", "throttled": "read", "awg_module": "read", "awg_prune": "act"}
    assert {"smartctl", "vcgencmd", "modinfo"} <= PROGRAMS
    assert (F.SMART_S, F.MODINFO_S) == (15.0, 10.0), "сроки программ — прежние"
    assert time_ms(ops["smart"]) > F.SMART_S * 1000 and time_ms(ops["awg_module"]) > F.MODINFO_S * 1000
    assert time_ms(ops["throttled"]) == timeouts.CLASS_MS["read"] > F.READ_S * 1000, "программа — внутри класса чтения"
    assert time_ms(ops["awg_prune"]) == timeouts.CLASS_MS["script"] and F.PRUNE_S == 110.0


# ── SMART ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("code, want", [(0, "OK"), (8, "FAIL"), (1, None), (2, None), (4, None), (3, None),
                                        (32, "OK"), (64, "OK"), (40, "FAIL"), (10, None), (255, None)])
def test_smart_verdict_is_read_from_the_exit_code_bits(m, code, want):
    """Биты 0–2 — смотреть нечем (в том числе вместе с битом отказа: устройство
    не открылось — вердикту верить нельзя); бит 3 — диск сообщает отказ."""
    m.host.on(SMARTCTL, Done(code, "SMART overall-health self-assessment test result: FAILED!\n", "open failed\n"))
    assert m.facts.smart("/dev/sda") == want
    assert (m.last().argv, m.last().timeout) == ((*SMARTCTL, "/dev/sda"), F.SMART_S)


def test_smart_without_the_program_is_not_looked_at(m):
    assert m.facts.smart("/dev/nvme0n1") is None, "smartctl не стоит — это свойство хоста, а не отказ"


@pytest.mark.parametrize("answer", [
    ApiError("failed", {"cmd": "smartctl", **TIMEOUT}),
    ApiError("failed", {"cmd": "smartctl", "why": "spawn", "os": "EACCES"}),
    ApiError("failed", {"cmd": "smartctl", "code": -9, "tail": ""})])
def test_smart_term_or_refusal_of_the_program_is_a_refusal_not_a_verdict(m, answer):
    m.host.on(SMARTCTL, answer)
    with pytest.raises(ApiError) as ei:
        m.facts.smart("/dev/sda")
    assert ei.value is answer


@pytest.mark.parametrize("dev", ["/dev/sda", "/dev/nvme0n1", "/dev/mmcblk0", "/dev/vda", "/dev/md0", "/dev/dm-",
                                 "/dev/mapper/vg-root", "/dev/disk/by-id"])
def test_smart_takes_block_device_names(m, dev):
    m.kit.smart = 0
    assert m.facts.smart(dev) == "OK" and m.last().argv[-1] == dev


@pytest.mark.parametrize("bad", ["sda", "/dev/", "/dev", "/dev/-x", "/dev/sda -x", "/dev/../etc/shadow", "/dev/a/../b",
                                 "/dev/a/b/c", "/etc/shadow", "-H", "/dev/sda\n", "/dev/sd a", "/dev/" + "a" * 33,
                                 "/dev/sda;reboot", "/dev/sda/", "//dev/sda", "", None, 5, b"/dev/sda"])
def test_a_device_out_of_shape_reaches_no_program(m, bad):
    with pytest.raises(ApiError) as ei:
        m.facts.smart(bad)
    assert (ei.value.name, ei.value.data.get("path"), ei.value.data.get("why")) == ("invalid", "dev", "shape")
    assert m.host.events == []


# ── питание платы ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("out, want", [("throttled=0x0\n", 0), ("throttled=0x50005\n", 0x50005),
                                       ("throttled=50005", 0x50005), ("  throttled=0xE0008\r\n", 0xE0008)])
def test_throttled_word_is_parsed(m, out, want):
    m.kit.throttled = out
    assert m.facts.throttled() == want
    assert (m.last().argv, m.last().timeout) == (VCGENCMD, F.READ_S)


def test_throttled_without_the_program_is_nothing_to_ask(m):
    assert m.facts.throttled() is None


@pytest.mark.parametrize("out", ["", "error=1 error_msg=\"Command not registered\"\n", "throttled=\n", "throttled=0xZZ\n",
                                 "throttled=0x123456789\n", "throttled=0x0\nthrottled=0x1\n", "0x50005\n",
                                 "throttled=-0x1\n", "temp=42.0'C\n"])
def test_throttled_output_out_of_shape_is_a_refusal_not_a_word(m, out):
    """Не то слово не должно стать «питание в норме» (0) или случайными битами."""
    m.kit.throttled = out
    with pytest.raises(ApiError) as ei:
        m.facts.throttled()
    assert (ei.value.name, ei.value.data) == ("failed", {"cmd": "vcgencmd", "why": "output"})


@pytest.mark.parametrize("answer, why", [
    (Done(255, "", "VCHI initialization failed\n"), None),
    (ApiError("failed", {"cmd": "vcgencmd", **TIMEOUT}), "timeout"),
    (ApiError("failed", {"cmd": "vcgencmd", "why": "spawn", "os": "EACCES"}), "spawn")])
def test_throttled_refusal_or_term_of_the_program_is_a_refusal(m, answer, why):
    m.host.on(VCGENCMD, answer)
    with pytest.raises(ApiError) as ei:
        m.facts.throttled()
    assert (ei.value.name, ei.value.data.get("cmd"), ei.value.data.get("why")) == ("failed", "vcgencmd", why)


# ── модуль ядра AWG ──────────────────────────────────────────────────────────

def test_module_version_and_srcversion_come_from_modinfo(m):
    m.host.on(MODINFO, Done(0, MODINFO_OUT, ""))
    assert m.facts.awg_module() == AwgModule("3.1.20260812", "0A1B2C3D4E5F60718293A4B5")
    assert (m.last().argv, m.last().timeout) == (MODINFO, F.MODINFO_S)


def test_module_param_named_version_is_not_the_version(m):
    """`parm: version:int` и подобные строки — не версия: ключ строки — до первого двоеточия."""
    m.host.on(MODINFO, Done(0, "parm:           version:int\nsrcversion:     ABCDEF\n", ""))
    assert m.facts.awg_module() == AwgModule("", "ABCDEF"), "модуль без version — только srcversion"
    m.host.on(MODINFO, Done(0, "version:        1.0.0\nversion:        9.9.9\n", ""))
    assert m.facts.awg_module() == AwgModule("1.0.0", ""), "первая строка каждого вида"


def test_module_not_found_is_an_answer_with_empty_strings(m):
    assert m.facts.awg_module() == AwgModule("", ""), "modinfo модуля не нашёл (код 1) — модуля нет"


@pytest.mark.parametrize("out", ["", "что-то не про модуль\n", "filename: /x\nlicense: GPL\n",
                                 "version:        3.1 beta\n", "version:        <b>1</b>\nsrcversion:     ABC\n",
                                 "srcversion:     не-хеш\n", "version:        " + "1" * 65 + "\n",
                                 "version:\nsrcversion:\n"])
def test_module_output_out_of_shape_is_a_refusal(m, out):
    m.host.on(MODINFO, Done(0, out, ""))
    if out == "version:\nsrcversion:\n":                 # строки есть, значения пусты — это «модуля нет», а не мусор
        assert m.facts.awg_module() == AwgModule("", "")
        return
    with pytest.raises(ApiError) as ei:
        m.facts.awg_module()
    assert (ei.value.name, ei.value.data) == ("failed", {"cmd": "modinfo", "why": "output"})


@pytest.mark.parametrize("answer, name", [
    (ApiError("failed", {"cmd": "modinfo", **TIMEOUT}), "failed"),
    (ApiError("failed", {"cmd": "modinfo", "why": "spawn", "os": "EACCES"}), "failed"),
    (ApiError("unavailable", {"cmd": "modinfo"}), "unavailable")])
def test_module_term_or_missing_program_is_a_refusal_not_an_absent_module(m, answer, name):
    """Без `modinfo` про модуль не узнать — это не «модуля нет»."""
    m.host.on(MODINFO, answer)
    with pytest.raises(ApiError) as ei:
        m.facts.awg_module()
    assert ei.value.name == name


# ── уборка прежних сборок ────────────────────────────────────────────────────

def test_prune_runs_the_delivery_script_with_the_delivery_manifest(m):
    m.host.on(PRUNE, Done(0, "\x1b[0;32m[awg]\x1b[0m прежних сборок убрано: 2; остаётся v3.1.20260906\n",
                          "  $ dkms remove -m amneziawg -v 3.1.20260812 --all\n  $ depmod -a\n"))
    got = m.facts.awg_prune()
    assert got == Script(True, "[awg] прежних сборок убрано: 2; остаётся v3.1.20260906",
                         "[awg] прежних сборок убрано: 2; остаётся v3.1.20260906\n"
                         "$ dkms remove -m amneziawg -v 3.1.20260812 --all\n  $ depmod -a")
    run = m.last()
    assert (run.argv, run.timeout, run.env, run.stdin) == (PRUNE, F.PRUNE_S, {"AWG_LOCK": SCRIPTS + "awg.lock"}, None)


def test_prune_refused_by_the_script_is_an_answer_with_its_words(m):
    """Скрипт отказался (работает модуль прежних исходников) — `ok=False` с его
    словами: операция состоялась, решает вызывающий."""
    said = "\x1b[0;31m[awg:ОШИБКА]\x1b[0m работает модуль прежних исходников — сначала reload (или перезагрузка), потом prune\n"
    m.host.on(PRUNE, Done(1, "", said))
    got = m.facts.awg_prune()
    assert (got.ok, got.how) == (False, "")
    assert got.out == "[awg:ОШИБКА] работает модуль прежних исходников — сначала reload (или перезагрузка), потом prune"


def test_prune_out_of_time_is_an_answer_too(m):
    m.host.on(PRUNE, ApiError("failed", {"cmd": "awg-kernel-install.sh", **TIMEOUT}))
    assert m.facts.awg_prune() == Script(False, "timeout", "скрипт уборки сборок не отработал за 110 с")


@pytest.mark.parametrize("answer, name", [
    (ApiError("unavailable", {"cmd": "awg-kernel-install.sh"}), "unavailable"),
    (ApiError("failed", {"cmd": "awg-kernel-install.sh", "why": "spawn", "os": "EACCES"}), "failed")])
def test_prune_script_missing_or_not_started_is_a_refusal(m, answer, name):
    m.host.on(PRUNE, answer)
    with pytest.raises(ApiError) as ei:
        m.facts.awg_prune()
    assert ei.value.name == name


def test_prune_without_the_delivery_directory_is_unavailable():
    m = _M(scripts=None)
    with pytest.raises(ApiError) as ei:
        m.facts.awg_prune()
    assert (ei.value.name, ei.value.data) == ("unavailable", {"why": "scripts"})
    assert m.host.events == []


def test_prune_long_output_is_cut_to_the_tail_and_carries_no_keys(m):
    key = "A" * 43 + "="
    m.host.on(PRUNE, Done(0, "x" * 5000 + f"\nPrivateKey = {key}\n[awg] прежних сборок убрано: 0; остаётся v1\n", ""))
    got = m.facts.awg_prune()
    assert got.ok and len(got.out) <= F.OUT_MAX and len(got.how) <= F.HOW_MAX
    assert key not in got.out and got.out.endswith("остаётся v1")


# ── провод ───────────────────────────────────────────────────────────────────

def _link(tmp_path, host, client="agent"):
    built = core_over(host, str(tmp_path / "desired"), scripts=SCRIPTS)
    ip = InProc(built.dispatcher, client=client, part=client, via="core")
    ip.hello()
    return ip


def test_the_facts_travel_the_wire(tmp_path):
    host = FakeHost(scripts=(SCRIPTS,))
    kit = HostFacts(host)
    kit.module, kit.smart, kit.throttled = ("3.1.20260812", "ABCDEF0123"), 8, "throttled=0x50005\n"
    host.on(PRUNE, Done(0, "[awg] прежних сборок убрано: 1; остаётся v3.1.20260906\n", ""))
    api = remote(host_api.Api, "host", _link(tmp_path, host))
    assert api.smart("/dev/sda") == "FAIL" and api.throttled() == 0x50005
    assert api.awg_module() == AwgModule("3.1.20260812", "ABCDEF0123")
    assert api.awg_prune() == Script(True, "[awg] прежних сборок убрано: 1; остаётся v3.1.20260906",
                                     "[awg] прежних сборок убрано: 1; остаётся v3.1.20260906")
    kit.smart = kit.throttled = kit.module = None
    assert api.smart("/dev/sda") is None and api.throttled() is None and api.awg_module() == AwgModule("", "")
    with pytest.raises(ValueError):
        api.smart("/dev/" + "a" * 80)                    # длиннее предела договора — отказ до соединения
    with pytest.raises(RemoteError) as ei:
        api.smart("/dev/../etc/shadow")
    assert (ei.value.name, ei.value.data.get("path")) == ("invalid", "dev")
    host.on(MODINFO, ApiError("failed", {"cmd": "modinfo", **TIMEOUT}))
    with pytest.raises(RemoteError) as ei:
        api.awg_module()
    assert (ei.value.name, ei.value.data.get("cmd"), ei.value.data.get("why")) == ("failed", "modinfo", "timeout")
