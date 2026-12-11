"""
install/awg-resolver-setup.sh, входы `intercept [--takeover] <адрес перехвата…>` и `unintercept`: свой экземпляр для
обвязки условной маршрутизации без резолвера пользователей; два файла, каждый — только при своих адресах; снос
системной службы dnsmasq только по слову; один замок на меняющие входы; возврат системной службы при любом выходе
после её сноса (ловушка выхода) и коды выхода по сигналам. Прогоном целиком с подставными программами
(tests5/kit/shkit.py).

Цена ошибки: без экземпляра адрес перехвата никто не слушает — DNS нет у всех пользователей со старыми конфигами;
файл резолвера без адресов читается как «резолвер пользователей есть» (переезд ставит его на адрес окна); экземпляр
без единого адреса садится на все адреса хоста; снос на загрузке — чужая служба выключена, а строку об этом никто
не видел; два прогона разом теряют адрес друг друга.
"""
from __future__ import annotations

import re
import subprocess

import pytest

from tests5.kit.shcases.resolver import CONF, DIG, MAIN, MAINPID, S, UNIT, bound, conf, sys_seed, system_dnsmasq
from tests5.kit.shkit import INSTALL, Case, rule, run_case

pytestmark = pytest.mark.unit

ICPT = "/etc/awgbot-dns/conf.d/awgbot-intercept.conf"
LISTS = "/etc/awgbot-dns/conf.d/awgbot-routing.conf"
UP_ICPT = (MAINPID, bound("10.255.53.1"))
SYS_ON_ICPT = rule("ss -Hlnup *", out="UNCONN 0 0 10.255.53.1:53 0.0.0.0:* users:((\"dnsmasq\",pid=812,fd=5))\n",
                   times=2)


def _run(tmp_path, name, argv, **kw):
    return run_case(Case(S, name, argv, **kw), tmp_path / name)


def _text(snap, path):
    node = snap["tree"].get(f"<R>{path}")
    return None if node is None else node["text"]


def _cmds(snap):
    return [c["cmd"] for c in snap["calls"]]


def _err(snap):
    return "\n".join(snap["stderr"])


def _servers(lines):
    return [ln for ln in lines or () if ln.startswith("server=")]


def test_the_intercept_alone_has_its_own_file_with_the_upstreams_of_the_old_releases_and_no_resolver_file(tmp_path):
    snap = _run(tmp_path, "icpt", ("intercept", "10.255.53.1"), rules=UP_ICPT)
    assert snap["rc"] == 0 and "ОШИБКА" not in _err(snap), snap
    icpt = _text(snap, ICPT)
    assert "listen-address=10.255.53.1" in icpt and "no-resolv" in icpt and "stop-dns-rebind" in icpt, icpt
    assert _servers(icpt) == ["server=1.1.1.1", "server=9.9.9.9"], icpt
    assert _text(snap, CONF) is None, "файл резолвера без адресов пользователей заведён"
    assert _text(snap, MAIN) and _text(snap, UNIT), "главный файл и юнит экземпляра не заведены"
    assert "systemctl restart awgbot-dns" in _cmds(snap)
    assert not [k for k in snap["tree"] if "/etc/dnsmasq.d/" in k], "своё в каталоге системной службы"


def test_with_a_resolver_of_users_the_shared_lines_move_to_its_file_with_its_upstreams(tmp_path):
    first = _run(tmp_path, "first", ("intercept", "10.255.53.1"), rules=UP_ICPT)
    seed = {p: "\n".join(_text(first, p)) for p in (MAIN, UNIT, ICPT)}
    snap = _run(tmp_path, "inst", ("install", "10.8.1.1"), seed=seed,
                rules=(MAINPID, bound("10.8.1.1", "10.255.53.1"), DIG))
    assert snap["rc"] == 0, snap
    assert _servers(_text(snap, CONF)) == ["server=1.1.1.1", "server=1.0.0.1"], _text(snap, CONF)
    icpt = _text(snap, ICPT)
    assert "listen-address=10.255.53.1" in icpt and not _servers(icpt) and "no-resolv" not in icpt, icpt


def test_the_intercept_keeps_the_addresses_of_users_and_waits_for_all_of_them(tmp_path):
    snap = _run(tmp_path, "both", ("intercept", "10.255.53.1"), seed={CONF: conf("10.8.1.1")},
                rules=(MAINPID, bound("10.255.53.1")))           # адрес пользователей экземпляр не занял
    assert snap["rc"] == 1 and "ОШИБКА[dnsmasq_down]" in _err(snap), snap
    assert _text(snap, CONF) == "seed" and _text(snap, ICPT) is None, "прежнее не возвращено"


def _as_written(tmp_path):
    first = _run(tmp_path, "first", ("intercept", "10.255.53.1"), rules=UP_ICPT)
    return {p: "\n".join(_text(first, p)) for p in (MAIN, UNIT, ICPT)}


def test_the_intercept_without_a_change_on_a_bound_instance_does_not_restart(tmp_path):
    snap = _run(tmp_path, "same", ("intercept", "10.255.53.1"), seed=_as_written(tmp_path), rules=UP_ICPT)
    assert snap["rc"] == 0 and "systemctl restart awgbot-dns" not in _cmds(snap), _cmds(snap)
    assert not [c for c in _cmds(snap) if c.startswith(("apt-mark", "apt-get"))], "пакет трогается на каждом прогоне"


def test_the_intercept_restarts_an_unchanged_instance_that_does_not_hold_its_address(tmp_path):
    snap = _run(tmp_path, "loose", ("intercept", "10.255.53.1"), seed=_as_written(tmp_path),
                rules=(MAINPID, rule("ss -Hlnup *", times=2), bound("10.255.53.1")))
    assert snap["rc"] == 0 and _cmds(snap).count("systemctl restart awgbot-dns") == 1, _cmds(snap)


def test_the_intercept_installs_the_program_only_when_it_is_missing(tmp_path):
    snap = _run(tmp_path, "noprog", ("intercept", "10.255.53.1"), absent=("dnsmasq",), rules=UP_ICPT)
    assert [c for c in _cmds(snap) if c.startswith("apt-get install")], _cmds(snap)


@pytest.mark.parametrize("argv", [("intercept", "10.255.53.1"), ("install", "--no-takeover", "10.8.1.1")],
                         ids=["intercept", "install-no-takeover"])
def test_without_the_word_the_system_dnsmasq_is_not_disabled_and_the_run_is_refused(tmp_path, argv):
    held = SYS_ON_ICPT if argv[0] == "intercept" else system_dnsmasq()[1]
    snap = _run(tmp_path, "noword", argv, seed=sys_seed(812, 813), rules=(MAINPID, held, bound("10.255.53.1")))
    assert snap["rc"] == 1 and "ОШИБКА[dnsmasq_system]" in _err(snap), snap
    assert not [c for c in _cmds(snap) if "dnsmasq.service" in c and not c.startswith("systemctl is-")], _cmds(snap)
    assert _text(snap, ICPT) is None and _text(snap, CONF) is None, "свои файлы не сняты после отказа"


def test_with_the_word_the_intercept_disables_the_system_dnsmasq_and_says_so(tmp_path):
    snap = _run(tmp_path, "sys", ("intercept", "--takeover", "10.255.53.1"), seed=sys_seed(812),
                rules=(MAINPID, SYS_ON_ICPT, bound("10.255.53.1")))
    assert snap["rc"] == 0 and "systemctl disable --now dnsmasq.service" in _cmds(snap), snap
    assert "ВНИМАНИЕ[dnsmasq_disabled]" in _err(snap)


def test_unintercept_with_users_drops_the_file_and_restarts_once_without_the_program(tmp_path):
    seed = {MAIN: "# прежний\n", UNIT: "# прежний\n", CONF: conf("10.8.1.1"), ICPT: "listen-address=10.255.53.1\n"}
    snap = _run(tmp_path, "un", ("unintercept",), seed=seed, absent=("dnsmasq",), rules=(MAINPID, bound("10.8.1.1")))
    assert snap["rc"] == 0 and _text(snap, ICPT) is None and _text(snap, CONF) == "seed", snap
    cmds = _cmds(snap)
    assert cmds.count("systemctl restart awgbot-dns") == 1, cmds
    assert not [c for c in cmds if c.startswith(("apt-", "dnsmasq")) or "dnsmasq.service" in c], cmds


def test_unintercept_refuses_to_disable_the_system_dnsmasq(tmp_path):
    seed = {**sys_seed(812), MAIN: "# прежний\n", UNIT: "# прежний\n", CONF: conf("10.8.1.1"),
            ICPT: "listen-address=10.255.53.1\n"}
    held = rule("ss -Hlnup *", out="UNCONN 0 0 10.8.1.1:53 0.0.0.0:* users:((\"dnsmasq\",pid=812,fd=5))\n", times=2)
    snap = _run(tmp_path, "unsys", ("unintercept",), seed=seed, rules=(MAINPID, held))
    assert snap["rc"] == 1 and "ОШИБКА[dnsmasq_system]" in _err(snap), snap
    assert "systemctl disable --now dnsmasq.service" not in _cmds(snap)
    assert _text(snap, ICPT) in ("seed", ["listen-address=10.255.53.1", ""]), "файл перехвата не возвращён"


def test_unintercept_with_users_and_no_intercept_changes_nothing(tmp_path):
    snap = _run(tmp_path, "same", ("unintercept",), seed={CONF: conf("10.8.1.1")})
    assert snap["rc"] == 0 and not [c for c in _cmds(snap) if c.startswith("systemctl")], _cmds(snap)


def test_unintercept_without_users_stops_the_instance_and_drops_its_files_but_keeps_the_lists(tmp_path):
    seed = {MAIN: "# прежний\n", UNIT: "# прежний\n", ICPT: "listen-address=10.255.53.1\n", LISTS: "# lists\n"}
    snap = _run(tmp_path, "gone", ("unintercept",), seed=seed, absent=("dnsmasq",))
    assert snap["rc"] == 0, snap
    assert [_text(snap, p) for p in (MAIN, UNIT, ICPT)] == [None, None, None] and _text(snap, LISTS) == "seed"
    cmds = _cmds(snap)
    assert "systemctl disable --now awgbot-dns" in cmds and "systemctl restart awgbot-dns" not in cmds, cmds
    assert not [c for c in cmds if c.startswith("apt-")], "снятие перехвата ставит программу"


def test_unintercept_on_a_bare_host_does_nothing(tmp_path):
    snap = _run(tmp_path, "bare", ("unintercept",))
    assert snap["rc"] == 0 and not [c for c in _cmds(snap) if c.startswith("systemctl")], _cmds(snap)


@pytest.mark.parametrize("argv", [("install", "10.8.1.1"), ("add", "10.9.1.1"), ("remove", "10.9.1.1"),
                                  ("intercept", "10.255.53.1"), ("unintercept",)],
                         ids=["install", "add", "remove", "intercept", "unintercept"])
def test_every_changing_entry_takes_the_one_lock_before_touching_anything(tmp_path, argv):
    seed = {CONF: conf("10.8.1.1", "10.9.1.1"), ICPT: "listen-address=10.255.53.1\n"}
    snap = _run(tmp_path, "lock", argv, seed=seed, rules=(MAINPID, bound("10.8.1.1", "10.9.1.1", "10.255.53.1"), DIG))
    cmds = [c for c in _cmds(snap) if c not in ("id -u",)]
    assert cmds and cmds[0] == "flock -w 120 9", cmds


@pytest.mark.parametrize("argv", [("install", "10.8.1.1"), ("intercept", "10.255.53.1"), ("unintercept",)],
                         ids=["install", "intercept", "unintercept"])
def test_a_busy_lock_refuses_and_changes_nothing(tmp_path, argv):
    seed = {CONF: conf("10.9.1.1"), ICPT: "listen-address=10.255.53.1\n"}
    snap = _run(tmp_path, "busy", argv, seed=seed, rules=(rule("flock -w 120 9", rc=1),))
    assert snap["rc"] == 1 and "ОШИБКА[locked]" in _err(snap), snap
    assert _text(snap, CONF) == "seed" and _text(snap, ICPT) == "seed"
    assert [c for c in _cmds(snap) if c != "id -u"] == ["flock -w 120 9"], _cmds(snap)


def test_status_and_plan_take_no_lock(tmp_path):
    for argv in (("status",), ("plan", "10.8.1.1")):
        snap = _run(tmp_path, argv[0], argv, seed={CONF: conf("10.8.1.1")})
        assert not [c for c in _cmds(snap) if c.startswith("flock")], (argv, _cmds(snap))


def test_a_failed_first_install_keeps_an_instance_that_serves_a_file_foreign_to_the_call(tmp_path):
    """Откат первой установки резолвера пользователей гасит экземпляр, только если ему нечего слушать: адрес
    перехвата в чужом для этого вызова файле — экземпляр поднимается на прежних файлах."""
    seed = {MAIN: "# прежний\n", UNIT: "# прежний\n", ICPT: "listen-address=10.255.53.1\n", LISTS: "# lists\n"}
    snap = _run(tmp_path, "keep", ("install", "10.8.1.1"), seed=seed,
                rules=(rule("systemctl is-active --quiet awgbot-dns", rc=3),))
    assert snap["rc"] == 1 and "ОШИБКА[dnsmasq_down]" in _err(snap), snap
    assert "systemctl disable --now awgbot-dns" not in _cmds(snap), _cmds(snap)
    assert _cmds(snap).count("systemctl restart awgbot-dns") == 2, "экземпляр не поднят на прежних файлах"
    assert all(_text(snap, p) == "seed" for p in seed) and _text(snap, CONF) is None


def test_a_failed_first_install_with_only_the_lists_beside_stops_the_instance(tmp_path):
    snap = _run(tmp_path, "lists", ("install", "10.8.1.1"), seed={LISTS: "# lists\n"},
                rules=(rule("systemctl is-active --quiet awgbot-dns", rc=3),))
    assert snap["rc"] == 1 and "systemctl disable --now awgbot-dns" in _cmds(snap), _cmds(snap)
    assert _text(snap, LISTS) == "seed" and _text(snap, MAIN) is None


@pytest.mark.parametrize("fail", ["daemon-reload", "restart"])
def test_any_exit_after_disabling_the_system_dnsmasq_brings_it_back(tmp_path, fail):
    """Выход мимо undo после сноса (программа отказала под set -e) — ловушка выхода возвращает службу и свои файлы."""
    if fail == "daemon-reload":
        bad = rule("systemctl daemon-reload", rc=1, times=1)
    else:   # отказ рестарта — путь undo, тот же итог
        bad = rule("systemctl restart awgbot-dns", rc=143, times=1)
    seed = {**sys_seed(), CONF: conf("10.9.1.1"), MAIN: "# прежний\n", UNIT: "# прежний\n"}
    snap = _run(tmp_path, "trap", ("install", "10.8.1.1"), seed=seed, rules=(bad, *system_dnsmasq()))
    cmds = _cmds(snap)
    assert snap["rc"] != 0 and "systemctl disable --now dnsmasq.service" in cmds, snap
    assert "systemctl enable dnsmasq.service" in cmds and "systemctl start dnsmasq.service" in cmds, cmds
    assert all(_text(snap, p) == "seed" for p in (CONF, MAIN, UNIT)), {p: _text(snap, p) for p in (CONF, MAIN, UNIT)}


@pytest.mark.parametrize("sig, code", [("HUP", 129), ("INT", 130), ("TERM", 143)])
def test_a_signal_exits_with_its_own_code(sig, code):
    """Ловушки сигналов скрипта — те же строки, что в нём: код выхода — 128 + номер сигнала."""
    traps = [ln for ln in (INSTALL / S).read_text(encoding="utf-8").splitlines()
             if re.match(r"trap 'exit [0-9]+' [A-Z]+$", ln)]
    proc = subprocess.run(["bash", "-c", "\n".join(traps) + f"\nkill -{sig} $$\nsleep 5\nexit 0"],
                          capture_output=True, timeout=10, check=False)
    assert proc.returncode == code, (traps, proc.returncode)
