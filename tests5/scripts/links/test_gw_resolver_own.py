"""Резолвер VPN-транзита шлюза — свой экземпляр dnsmasq (install/routing-gw-setup.sh).

Обвязка ведёт только своё: юнит awg-gw-dns.service и каталог /etc/awg-gw/dns (главный
файл с однократными ключами, conf.d с дополнениями). Системные dnsmasq.service,
/etc/dnsmasq.d, /etc/default/dnsmasq и дополнения чужого юнита на шлюзе может вести OMV
или его плагин — скрипт их не пишет, не перезапускает и не выключает. Порт 53 на нашем
адресе держит чужой процесс — отказ с его именем, чужое не тронуто. После рестарта —
ожидание факта привязки; отказ проверки, рестарта или привязки возвращает прежнее своё.
Нужна только программа (dnsmasq-base), всегда помеченная установленной вручную.

Юнит обвязки с тем же текстом не переписывается: сама запись файла даёт systemd «changed
on disk» на каждом прогоне. Файл sysctl с ключом интерфейса локальной сети не пишется
(хватает all.rp_filter): ключ интерфейса может уронить «Применить» OMV.

Прогон — настоящий скрипт целиком под подставными программами (tests5/kit/shkit.py),
случаи — от случаев эталонов (tests5/kit/shcases/gw.py) с иным состоянием хоста; свойства
неизменённого случая читаются из его эталона (`shkit.etalon`) — прогон эталона уже идёт в `test_shsnap`.
"""
from __future__ import annotations

import dataclasses
import os
import re
import subprocess
from pathlib import Path

import pytest

from awgbot.core.link.gw_state import status_of
from tests5.kit.shcases import gw
from tests5.kit.shell import SH
from tests5.kit.shkit import Case, etalon, rule, run_case

pytestmark = pytest.mark.unit

SCRIPT = Path(__file__).resolve().parents[3] / "install" / "routing-gw-setup.sh"
DNS = f"{gw.GWE}/dns"
MAIN = f"{DNS}/dnsmasq.conf"
BASE = f"{DNS}/conf.d/awg-gw-base.conf"
DOH = f"{DNS}/conf.d/awg-gw-doh.conf"
UNIT = "/etc/systemd/system/awg-gw-dns.service"
LAN_SYSCTL = "/etc/sysctl.d/98-awg-gw-lan.conf"
RESTART = "systemctl restart awg-gw-dns.service"
PREV = {MAIN: "# прежний главный файл\n", BASE: "listen-address=127.0.0.1,192.168.1.10\n", UNIT: "[Service]\n"}


def _ss(*lines: str) -> dict:
    return rule("ss -Hlnup *", out="".join(f"UNCONN 0 0 {loc}:53 0.0.0.0:* users:((\"{name}\",pid={pid},fd=4))\n"
                                           for loc, name, pid in (ln.split() for ln in lines)))


BOUND = ("127.0.0.1 dnsmasq 4242", "192.168.1.10 dnsmasq 4242")


def _case(name: str, *, seed: dict | None = None, rules: tuple = (), **over) -> Case:
    base = next(c for c in gw.CASES if c.name == name)
    return dataclasses.replace(base, name=f"{name}.own", seed={**base.seed, **(seed or {})},
                               rules=(*rules, *base.rules), **over)


def _etalon(name: str) -> dict:
    """Снимок неизменённого случая эталонов — без своего прогона."""
    return etalon(next(c for c in gw.CASES if c.name == name))


def _cmds(snap: dict) -> list[str]:
    return [c["cmd"] for c in snap["calls"]]


def _status(snap: dict) -> dict:
    lines = snap["tree"]["<R>/etc/awg-gw/gateway.status"]["text"]
    return dict(ln.split("=", 1) for ln in lines if "=" in ln)


def _lines(snap: dict, path: str) -> list[str]:
    return snap["tree"][f"<R>{path}"]["text"]


def _system_dnsmasq(cmds: list[str]) -> list[str]:
    """Вызовы systemctl, называющие системную службу dnsmasq."""
    return [c for c in cmds if c.startswith("systemctl") and re.search(r"(?<![\w-])dnsmasq(\.service)?(?![\w.-])", c)]


def _under(snap: dict, prefix: str) -> list[str]:
    return [p for p in snap["tree"] if p.startswith(f"<R>{prefix}")]


# ── включение ────────────────────────────────────────────────────────────────

def test_enabling_writes_only_its_own_dir_and_unit():
    snap = _etalon("apply.lan")
    assert snap["rc"] == 0, snap["stderr"]
    cmds = _cmds(snap)
    assert not _system_dnsmasq(cmds), cmds
    assert "systemctl enable awg-gw-dns.service" in cmds and RESTART in cmds, cmds
    assert not _under(snap, "/etc/dnsmasq.d/"), "запись в каталог системного dnsmasq"
    assert not [p for p in snap["tree"] if "dnsmasq.service.d" in p], "дополнение чужого юнита"
    for path in (MAIN, BASE, DOH, f"{DNS}/conf.d/awg-gw-vpn-user.conf", UNIT):
        assert f"<R>{path}" in snap["tree"], path
    main = _lines(snap, MAIN)
    assert "bind-dynamic" in main and "bind-interfaces" not in main, main
    assert f"conf-dir=<R>{DNS}/conf.d,*.conf" in main, main
    assert not [ln for ln in _lines(snap, BASE) if ln.startswith(("bind-", "cache-size"))], "однократный ключ вне главного файла"
    unit = _lines(snap, UNIT)
    assert any(ln.startswith("ExecStart=") and ln.endswith(f" -k --conf-file=<R>{MAIN}") for ln in unit), unit
    assert {"Restart=on-failure", "StartLimitIntervalSec=0"} <= set(unit), unit
    assert any(ln.startswith("After=") and "awg-quick@awg0.service" in ln for ln in unit), unit
    assert _status(snap)["LAN_ERROR"] == ""
    assert "LAN_HOLDER" not in _status(snap), "строки чужого слушателя без отказа «порт занят»"


def test_the_uplink_hook_rereads_its_own_unit():
    snap = _etalon("apply.lan")
    hook = _lines(snap, "/etc/systemd/system/awg-quick@awg0.service.d/awg-gw.conf")
    assert "ExecStartPost=-/bin/systemctl --no-block try-restart awg-gw-dns.service" in hook, hook


def test_a_host_with_only_the_program_turns_transit_on(tmp_path):
    """Плагин OMV kvm ставит только dnsmasq-base: системного юнита dnsmasq нет вовсе."""
    absent = (rule("systemctl * dnsmasq.service", rc=5, err="Unit dnsmasq.service not found.\n"),
              rule("systemctl * dnsmasq", rc=5, err="Unit dnsmasq.service not found.\n"))
    snap = run_case(_case("apply.lan", rules=absent), tmp_path)
    assert snap["rc"] == 0 and _status(snap)["LAN_ERROR"] == "", snap["stdout"]
    assert RESTART in _cmds(snap)


def test_the_program_package_is_marked_as_installed_by_hand():
    snap = _etalon("apply.lan")
    assert "apt-mark manual dnsmasq-base" in _cmds(snap), _cmds(snap)


STATES = "/var/lib/apt/extended_states"


@pytest.mark.parametrize("states", [{STATES: "Package: dnsmasq-base\nArchitecture: amd64\nAuto-Installed: 0\n"},
                                    {STATES: "Package: dnsutils\nAuto-Installed: 1\n\nPackage: dnsmasq-base\n"},
                                    None], ids=["flag-0", "no-flag", "no-file"])
def test_an_already_manual_package_is_not_marked_again(tmp_path, states):
    case = _case("apply.lan", seed=states)
    if states is None:
        case = dataclasses.replace(case, seed={k: v for k, v in case.seed.items() if k != STATES})
    snap = run_case(case, tmp_path)
    assert not [c for c in _cmds(snap) if c.startswith("apt-mark")], _cmds(snap)
    assert not [c for c in _cmds(snap) if c.startswith("dpkg-query")], "база dpkg читается без флага «авто»"
    assert _status(snap)["LAN_ERROR"] == ""


def test_a_program_from_another_package_is_kept_and_its_owner_marked(tmp_path):
    """Программа dnsmasq из другого пакета: пакет по имени поверх неё не ставится, помечается владелец."""
    own = (rule("dpkg-query -S *", out="dnsmasq-base-lua:amd64: /usr/sbin/dnsmasq\n"),)
    snap = run_case(_case("apply.lan", rules=own,
                          seed={STATES: "Package: dnsmasq-base-lua\nArchitecture: amd64\nAuto-Installed: 1\n"}),
                    tmp_path)
    cmds = _cmds(snap)
    assert not [c for c in cmds if c.startswith("apt-get")], cmds
    assert [c for c in cmds if c.startswith("apt-mark")] == ["apt-mark manual dnsmasq-base-lua"], cmds
    assert _status(snap)["LAN_ERROR"] == ""


def test_only_the_missing_dig_is_installed(tmp_path):
    snap = run_case(_case("apply.lan", absent=("dig",)), tmp_path)
    apt = [c for c in _cmds(snap) if c.startswith("apt-get install")]
    assert len(apt) == 1 and apt[0].endswith(" dnsutils") and "dnsmasq-base" not in apt[0], apt
    assert "apt-mark manual dnsmasq-base" in _cmds(snap), "владелец стоящей программы не помечен"


def test_a_missing_program_installs_the_program_package_only():
    snap = _etalon("apply.lan-apt")
    apt = [c for c in _cmds(snap) if c.startswith("apt-get install")]
    assert any(c.endswith(" dnsmasq-base dnsutils") for c in apt), apt
    assert not [c for c in apt if re.search(r"\sdnsmasq(\s|$)", c)], "ставится пакет системной службы"
    assert _status(snap)["LAN_ERROR"] == ""


def test_no_sysctl_file_with_an_interface_key_and_the_former_one_goes(tmp_path):
    snap = run_case(_case("apply.lan", seed={LAN_SYSCTL: "net.ipv4.conf.eth0.rp_filter = 2\n"}), tmp_path)
    assert f"<R>{LAN_SYSCTL}" in snap["gone"], snap["gone"]
    for path in _under(snap, "/etc/sysctl.d/"):
        text = snap["tree"][path]["text"]
        assert not [ln for ln in text if "conf.eth0." in ln], (path, text)
    assert not [c for c in _cmds(snap) if c.startswith("sysctl") and "conf.eth0." in c], _cmds(snap)


# ── чужой слушатель порта 53 ─────────────────────────────────────────────────

def test_a_foreign_listener_on_our_address_is_named_and_left_alone(tmp_path):
    foreign = (rule("systemctl show -p MainPID --value awg-gw-dns.service", out="4242\n"),
               _ss("127.0.0.1 dnsmasq 4242", "192.168.1.10 pihole-FTL 77"))
    snap = run_case(_case("apply.lan", seed=PREV, rules=foreign), tmp_path)
    assert _status(snap)["LAN_ERROR"] == "lan_port53"
    said = [ln for ln in snap["stdout"] if "ОШИБКА[lan_port53]" in ln]
    assert said and "pihole-FTL" in said[0] and "192.168.1.10" in said[0], snap["stdout"]
    st = _status(snap)
    assert (st["LAN_HOLDER"], st["LAN_HOLDER_ADDR"]) == ("pihole-FTL", "192.168.1.10"), st
    got = status_of("\n".join(_lines(snap, "/etc/awg-gw/gateway.status")), True)
    assert (got.lan_holder, got.lan_holder_addr) == ("pihole-FTL", "192.168.1.10"), got
    cmds = _cmds(snap)
    assert RESTART not in cmds and not [c for c in cmds if re.search(r"\b(stop|kill|disable|mask)\b", c)], cmds
    assert not [c for c in cmds if c.startswith(("kill", "pkill", "fuser"))], cmds
    for path in PREV:
        assert snap["tree"][f"<R>{path}"]["text"] == "seed", f"своё не вернулось к прежнему: {path}"


@pytest.mark.parametrize("loc, busy", [("0.0.0.0", True), ("*", True), ("127.0.0.1", True), ("[::]", False),
                                       ("127.0.0.53%lo", False), ("127.0.0.54", False)])
def test_which_listeners_stand_in_the_way(tmp_path, loc, busy):
    rules = (rule("systemctl show -p MainPID --value awg-gw-dns.service", out="4242\n"),
             _ss(*BOUND, f"{loc} other 99"))
    snap = run_case(_case("apply.lan", rules=rules), tmp_path)
    assert (_status(snap)["LAN_ERROR"] == "lan_port53") is busy, snap["stdout"]


def test_a_listener_whose_main_pid_is_not_first_in_the_line_is_ours(tmp_path):
    """Дети dnsmasq держат те же сокеты: первым pid строки ss может стоять не главный процесс."""
    shared = ('UNCONN 0 0 {a}:53 0.0.0.0:* users:(("dnsmasq",pid=4300,fd=5),("dnsmasq",pid=4242,fd=4))\n')
    rules = (rule("systemctl show -p MainPID --value awg-gw-dns.service", out="4242\n"),
             rule("ss -Hlnup *", out=shared.format(a="127.0.0.1") + shared.format(a="192.168.1.10")))
    snap = run_case(_case("apply.lan", rules=rules), tmp_path)
    assert _status(snap)["LAN_ERROR"] == "", snap["stdout"]
    assert "sleep 0.2" not in _cmds(snap), "свой экземпляр не узнан привязанным"


# ── ожидание факта привязки ──────────────────────────────────────────────────

UNBOUND = (rule("systemctl show -p MainPID --value awg-gw-dns.service", out="4242\n"),
           _ss("127.0.0.1 dnsmasq 4242"))


def test_an_active_unit_that_did_not_take_our_address_is_rolled_back(tmp_path):
    snap = run_case(_case("apply.lan", seed=PREV, rules=UNBOUND), tmp_path)
    assert _status(snap)["LAN_ERROR"] == "dnsmasq_down", snap["stdout"]
    cmds = _cmds(snap)
    assert cmds.count(RESTART) == 2, "экземпляр не поднят на прежних файлах"
    assert "sleep 0.2" in cmds, "факта не ждали"
    for path in PREV:
        assert snap["tree"][f"<R>{path}"]["text"] == "seed", f"своё не вернулось к прежнему: {path}"
    assert not _under(snap, f"{DNS}/conf.d/awg-gw-vpn-user.conf"), "новый список остался в каталоге"
    assert "<R>/var/lib/awg-gw/restore/awg-gw-vpn-user.conf" in snap["tree"], "личный список стёрт, а не отложен"
    assert not [p for p in snap["tree"] if "dns-prev." in p], "копии прежних не убраны"


def test_a_port_taken_by_another_while_waiting_is_refused_as_busy(tmp_path):
    """После рестарта наш адрес занял чужой — отказ «порт занят» с его именем, прежнее своё назад."""
    rules = (rule("systemctl show -p MainPID --value awg-gw-dns.service", out="4242\n"),
             _ss("127.0.0.1 dnsmasq 4242") | {"times": 1},
             _ss("127.0.0.1 dnsmasq 4242", "192.168.1.10 pihole-FTL 77"))
    snap = run_case(_case("apply.lan", seed=PREV, rules=rules), tmp_path)
    assert _status(snap)["LAN_ERROR"] == "lan_port53", snap["stdout"]
    said = [ln for ln in snap["stdout"] if "ОШИБКА[lan_port53]" in ln]
    assert said and "pihole-FTL" in said[0], snap["stdout"]
    assert _cmds(snap).count(RESTART) == 2, "экземпляр не поднят на прежних файлах"
    for path in PREV:
        assert snap["tree"][f"<R>{path}"]["text"] == "seed", f"своё не вернулось к прежнему: {path}"


TEST_FAILS = rule("dnsmasq --test *", rc=1, err="\ndnsmasq: bad option at line 3 of conf-marker\nsecond line\n")


def test_a_config_refused_by_the_test_restores_the_former_files(tmp_path):
    snap = run_case(_case("apply.lan", seed=PREV, rules=(TEST_FAILS,)), tmp_path)
    assert _status(snap)["LAN_ERROR"] == "dnsmasq_test", snap["stdout"]
    said = [ln for ln in snap["stdout"] if "ОШИБКА[dnsmasq_test]" in ln]
    assert said and "conf-marker" in said[0] and "second line" not in said[0], snap["stdout"]
    assert "journalctl" not in said[0], "ссылка на журнал, где отказа проверки нет"
    assert RESTART not in _cmds(snap)
    for path in PREV:
        assert snap["tree"][f"<R>{path}"]["text"] == "seed", f"своё не вернулось к прежнему: {path}"
    assert "<R>/var/lib/awg-gw/restore/awg-gw-vpn-user.conf" in snap["tree"], "личный список стёрт, а не отложен"
    assert not _under(snap, f"{DNS}/conf.d/awg-gw-vpn-user.conf"), "новый список остался в каталоге"


def test_a_failed_restart_restores_the_former_files_and_restarts_on_them(tmp_path):
    snap = run_case(_case("apply.lan", seed=PREV, rules=(rule(RESTART, rc=1, times=1),)), tmp_path)
    assert _status(snap)["LAN_ERROR"] == "dnsmasq_down", snap["stdout"]
    assert _cmds(snap).count(RESTART) == 2, "экземпляр не поднят на прежних файлах"
    for path in PREV:
        assert snap["tree"][f"<R>{path}"]["text"] == "seed", f"своё не вернулось к прежнему: {path}"


@pytest.mark.parametrize("rules, code", [(UNBOUND, "dnsmasq_down"), ((rule(RESTART, rc=1),), "dnsmasq_down"),
                                         ((TEST_FAILS,), "dnsmasq_test")], ids=["bind", "restart", "test"])
def test_a_first_enable_that_failed_leaves_nothing_of_its_own(tmp_path, rules, code):
    snap = run_case(_case("apply.lan", rules=rules), tmp_path)
    assert _status(snap)["LAN_ERROR"] == code
    assert "systemctl disable --now awg-gw-dns.service" in _cmds(snap)
    assert not _under(snap, DNS) and f"<R>{UNIT}" not in snap["tree"], _under(snap, DNS)


# ── выключение и снятие ──────────────────────────────────────────────────────

def test_disabling_stops_its_own_unit_and_keeps_foreign_files():
    snap = _etalon("apply.lan-off")
    assert snap["rc"] == 0, snap["stderr"]
    cmds = _cmds(snap)
    assert "systemctl disable --now awg-gw-dns.service" in cmds and not _system_dnsmasq(cmds), cmds
    for path in (MAIN, BASE, UNIT, LAN_SYSCTL):
        assert f"<R>{path}" in snap["gone"], path
    assert not _under(snap, DNS), _under(snap, DNS)
    assert snap["tree"]["<R>/etc/dnsmasq.d/omv.conf"]["text"] == "seed", "чужой файл тронут"
    assert "<R>/var/lib/awg-gw/restore/awg-gw-ru-user.conf" in snap["tree"]


def test_disabling_names_what_it_could_not_remove(tmp_path):
    snap = run_case(_case("apply.lan-off", seed={f"{DNS}/conf.d/mine.conf": "log-queries\n"},
                          rules=(rule("systemctl disable --now awg-gw-dns.service", rc=1),)), tmp_path)
    assert snap["rc"] == 0, snap["stderr"]
    left = _summary(snap, "НЕ снято:")
    assert left and "awg-gw-dns.service" in left[0] and "conf.d/mine.conf" in left[0], snap["stdout"]
    assert snap["tree"][f"<R>{DNS}/conf.d/mine.conf"]["text"] == "seed" and f"<R>{UNIT}" in snap["tree"]
    assert not _summary(snap, "Снято не всё"), "итог обвязки — только при её снятии"


def test_a_first_enable_whose_unit_did_not_stop_keeps_the_unit_file(tmp_path):
    """Файл юнита — только после удачного выключения: иначе процесс уже не остановить."""
    rules = (*UNBOUND, rule("systemctl disable --now awg-gw-dns.service", rc=1))
    snap = run_case(_case("apply.lan", rules=rules), tmp_path)
    assert _status(snap)["LAN_ERROR"] == "dnsmasq_down"
    assert f"<R>{UNIT}" in snap["tree"], "файл невыключенного юнита снят"
    left = _summary(snap, "НЕ снято:")
    assert left and "awg-gw-dns.service" in left[0], snap["stdout"]
    assert not _under(snap, DNS), _under(snap, DNS)


def test_disabling_keeps_the_unit_file_only_when_the_unit_did_not_stop(tmp_path):
    kept = run_case(_case("apply.lan-off", rules=(rule("systemctl disable --now awg-gw-dns.service", rc=1),)),
                    tmp_path / "kept")
    gone = _etalon("apply.lan-off")
    assert f"<R>{UNIT}" in kept["tree"] and f"<R>{UNIT}" in gone["gone"]


# Второй прогон с теми же файлами: правок нет, юнит не активен, рестарт отказал — возвращать нечего.
SAME_FILES = (rule("systemctl is-active --quiet awg-gw-dns.service", rc=3),
              rule(RESTART, times=1), rule(RESTART, rc=1, times=1))


@pytest.mark.parametrize("seed, returned", [(None, False), (PREV, True)], ids=["nothing-changed", "changed"])
def test_former_files_are_called_returned_only_when_there_was_something_to_return(tmp_path, seed, returned):
    if seed is None:
        case = dataclasses.replace(_case("apply.lan", rules=SAME_FILES), pre=(_case("apply.lan").argv,))
    else:
        case = _case("apply.lan", seed=seed, rules=(rule(RESTART, rc=1, times=1),))
    snap = run_case(case, tmp_path)
    assert _status(snap)["LAN_ERROR"] == "dnsmasq_down", snap["stdout"]
    if seed is None:
        assert _cmds(snap).count(RESTART) == 2, "второй прогон не дошёл до рестарта"
    said = [ln for ln in snap["stdout"] if "возвращены" in ln]
    assert bool(said) is returned, snap["stdout"]


def _rollback(tmp_path: Path, *, extra: dict | None = None, rules: tuple = ()) -> dict:
    own = {MAIN: "bind-interfaces\n", BASE: "listen-address=127.0.0.1\n", UNIT: "[Service]\n", **(extra or {})}
    return run_case(_case("rollback", seed=own, rules=rules), tmp_path)


def _summary(snap: dict, word: str) -> list[str]:
    return [ln for ln in snap["stdout"] if word in ln]


def test_rollback_removes_its_own_unit_and_dir(tmp_path):
    snap = _rollback(tmp_path)
    assert snap["rc"] == 0, snap["stderr"]
    assert "systemctl disable --now awg-gw-dns.service" in _cmds(snap)
    assert not _under(snap, DNS) and f"<R>{UNIT}" not in snap["tree"]
    assert _summary(snap, "awg-gw-dns.service") and _summary(snap, f"<R>{DNS}"), snap["stdout"]


def test_rollback_names_what_it_could_not_remove(tmp_path):
    ok = _rollback(tmp_path / "ok")
    left = _rollback(tmp_path / "left", extra={f"{DNS}/conf.d/mine.conf": "log-queries\n"},
                     rules=(rule("systemctl disable --now awg-gw-dns.service", rc=1),))
    assert left["rc"] == 0, left["stderr"]
    assert left["tree"][f"<R>{DNS}/conf.d/mine.conf"]["text"] == "seed", "чужое в своём каталоге удалено"
    assert f"<R>{UNIT}" in left["tree"], "файл невыключенного юнита снят"
    named = _summary(left, "conf.d/mine.conf")
    assert named and f"<R>{DNS}" in named[0], left["stdout"]
    unit_left = [ln for ln in _summary(left, "НЕ снято:") if "awg-gw-dns.service" in ln]
    assert unit_left, left["stdout"]
    assert not _summary(ok, "НЕ снято:") and [ln for ln in _summary(ok, "снято:") if "awg-gw-dns.service" in ln], ok["stdout"]


# ── в тексте скрипта ─────────────────────────────────────────────────────────

def test_the_script_code_never_touches_the_system_dnsmasq():
    code = [ln for ln in SCRIPT.read_text(encoding="utf-8").splitlines() if not ln.lstrip().startswith("#")]
    assert not [ln for ln in code if re.search(r"systemctl\b.*(?<![\w-])dnsmasq(\.service)?(?![\w.-])", ln)]
    assert not [ln for ln in code if re.search(r"/etc/dnsmasq\.d|dnsmasq\.service\.d|/etc/default/dnsmasq", ln)]


# ── юнит обвязки ─────────────────────────────────────────────────────────────

OLD_NS = 1_000_000_000 * 10**9        # давний mtime: перезапись видна и на грубых часах ФС


def _unit_block(script: str) -> str:
    start = script.index('_unit_old="$(cat "$UNIT"')
    tail = 'run systemctl daemon-reload\nfi\n# и у того же текста: файл прежнего выпуска мог остаться 0644 (права mtime не меняют)\nchmod 0600 "$UNIT"\n'
    return script[start:script.index(tail, start) + len(tail)]


def _write_unit(tmp_path: Path, **env) -> list[str]:
    log = tmp_path / "calls.log"
    log.write_text("", encoding="utf-8")
    prog = (f'set -e\nsay() {{ :; }}\nrun() {{ echo "$*" >> "{log}"; }}\n'
            + _unit_block(SCRIPT.read_text(encoding="utf-8")))
    full = {"UNIT": str(tmp_path / "awg-link-gw.service"), "SELF": "/usr/local/sbin/routing-gw-setup.sh",
            "CLIENT_SUBNET": "10.8.1.0/24", "LINK_IF": "awglink", "ADMIN_IPS": "10.8.1.2",
            "GATEWAY_PUBKEY": "DUMMY", "GATEWAY_PREV_PUBKEY": "", "LAN_MODE": "0", "LAN_SUBNETS": "",
            "RESOLVER": "", "PEER_LAN_NETS": "", "LINK_CHANNEL_PORT": "8787",
            "FW_ENV": "/etc/awg-gw/firewall.env", "HOST_CONF_DIR": "/etc/amnezia/amneziawg", **env}
    r = subprocess.run([SH, "-c", prog], capture_output=True, text=True, timeout=30,
                       env={"PATH": "/usr/bin:/bin", **full})
    assert r.returncode == 0, r.stderr
    return log.read_text(encoding="utf-8").splitlines()


def test_the_same_unit_text_is_not_rewritten(tmp_path):
    unit = tmp_path / "awg-link-gw.service"
    assert _write_unit(tmp_path) == ["systemctl daemon-reload"]
    assert unit.stat().st_mode & 0o777 == 0o600
    os.utime(unit, ns=(OLD_NS, OLD_NS))
    before = unit.read_bytes()
    assert _write_unit(tmp_path) == [], "тот же текст — перечитывание юнитов не нужно"
    assert unit.stat().st_mtime_ns == OLD_NS, "юнит переписан тем же текстом"
    assert unit.read_bytes() == before


def test_the_same_unit_text_still_gets_strict_rights(tmp_path):
    unit = tmp_path / "awg-link-gw.service"
    _write_unit(tmp_path)
    unit.chmod(0o644)
    os.utime(unit, ns=(OLD_NS, OLD_NS))
    assert _write_unit(tmp_path) == []
    assert unit.stat().st_mode & 0o777 == 0o600 and unit.stat().st_mtime_ns == OLD_NS


def test_a_changed_unit_text_is_written_and_reloaded(tmp_path):
    unit = tmp_path / "awg-link-gw.service"
    _write_unit(tmp_path)
    unit.chmod(0o644)
    os.utime(unit, ns=(OLD_NS, OLD_NS))
    assert _write_unit(tmp_path, LAN_MODE="1") == ["systemctl daemon-reload"]
    assert unit.stat().st_mtime_ns != OLD_NS
    assert "Environment=LAN_MODE=1\n" in unit.read_text(encoding="utf-8")
    assert unit.read_text(encoding="utf-8").endswith("WantedBy=multi-user.target\n")
    assert unit.stat().st_mode & 0o777 == 0o600
