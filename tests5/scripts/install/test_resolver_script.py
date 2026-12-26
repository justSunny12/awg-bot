"""
install/awg-resolver-setup.sh — резолвер пользователей (свой экземпляр dnsmasq на <подсеть>.1):
прогоном целиком с подставными программами под временным корнем хоста (tests5/kit/shkit.py).

Цена ошибки: экземпляр — единственный DNS у пользователей с приватным адресом, ошибка здесь
оставляет людей без интернета; запись в каталог или юнит системного dnsmasq перенастраивает
чужую службу; однократный ключ, отданный на откуп чужим файлам, — экземпляр на 0.0.0.0 поверх
systemd-resolved (ровно так лёг сервер 06.11.2026, когда чужой файл с ключом исчез).
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests5.kit.shcases.resolver import (CONF, DIR, FOREIGN, MAIN, MAINPID, OWN_PID, S, UNIT, UP, bound, conf, line,
                                         sys_seed, system_dnsmasq, taken)
from tests5.kit.shkit import Case, rule, run_case

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "install" / S
OWN = (f"<R>{DIR}/", f"<R>{UNIT}")
LOCK = "<R>/run/awgbot-dns.lock"      # замок меняющих входов — свой файл в /run, не настройка хоста


def _run(tmp_path, name, argv, **kw):
    return run_case(Case(S, name, argv, **kw), tmp_path / name)


def _text(snap, path):
    node = snap["tree"].get(f"<R>{path}")
    return None if node is None else node["text"]


def _listen(snap):
    return [ln.split("=", 1)[1] for ln in _text(snap, CONF) or [] if ln.startswith("listen-address=")]


def _cmds(snap):
    return [c["cmd"] for c in snap["calls"]]


def _written(snap):
    """Файлы, которые прогон записал (не исходные случая) и каталоги, которые он завёл."""
    return sorted(k for k, v in snap["tree"].items() if v.get("text") != "seed")


def _foreign_service_calls(snap):
    return [c for c in _cmds(snap) if c.startswith("systemctl") and ("dnsmasq" in c.split() or "dnsmasq.service" in c)]


def _err(snap):
    return "\n".join(snap["stderr"])


DISABLE = "systemctl disable --now dnsmasq.service"


def test_install_writes_only_its_own_directory_and_unit_next_to_foreign_dnsmasq_files(tmp_path):
    snap = _run(tmp_path, "fresh", ("install", "10.8.1.1"), seed=dict(FOREIGN), rules=UP)
    assert snap["rc"] == 0, snap
    assert all(k.startswith(OWN) or k == LOCK for k in _written(snap)), _written(snap)
    assert all(_text(snap, p) == "seed" for p in FOREIGN), "чужой файл системного dnsmasq тронут"
    assert snap["gone"] == [], snap["gone"]
    assert _foreign_service_calls(snap) == [], "системная служба dnsmasq тронута"
    assert "systemctl restart awgbot-dns" in _cmds(snap) and "systemctl enable awgbot-dns" in _cmds(snap)
    assert _listen(snap) == ["10.8.1.1"]


@pytest.mark.parametrize("foreign", [
    {},
    {"/etc/dnsmasq.d/ubuntu-fan": "bind-interfaces\n"},
    {"/etc/dnsmasq.conf": "#bind-interfaces\ncache-size=150\n"},
    {"/etc/dnsmasq.d/docker": "bind-dynamic\ncache-size=0\n"},
], ids=["none", "fan", "main", "dynamic"])
def test_one_time_keys_are_always_in_the_main_file_whatever_foreign_files_hold(tmp_path, foreign):
    """Экземпляр чужих файлов не читает: однократные ключи — всегда свои, в главном файле, и
    больше нигде в своих файлах (повтор между своими файлами отверг бы `--test`)."""
    snap = _run(tmp_path, "keys", ("install", "10.8.1.1"), seed=dict(foreign), rules=UP)
    assert snap["rc"] == 0, snap
    main = _text(snap, MAIN)
    assert "bind-interfaces" in main and "cache-size=10000" in main, main
    assert f"conf-dir=<R>{DIR}/conf.d,*.conf" in main, "главный файл не читает свой каталог дополнений"
    ours = _text(snap, CONF)
    assert not [ln for ln in ours if ln == "bind-interfaces" or ln.startswith("cache-size")], ours
    assert "bind-dynamic" not in main + ours
    assert "no-resolv" in ours and "server=1.1.1.1" in ours and "stop-dns-rebind" in ours


def test_the_unit_runs_the_own_main_file_with_the_right_to_fill_sets_and_restarts_without_limit(tmp_path):
    snap = _run(tmp_path, "unit", ("install", "10.8.1.1"), rules=UP)
    unit = _text(snap, UNIT)
    [start] = [ln for ln in unit if ln.startswith("ExecStart=")]
    assert start.endswith(f"dnsmasq -k --conf-file=<R>{MAIN}"), start
    assert "AmbientCapabilities=CAP_NET_ADMIN" in unit, "без права наборы транзита остаются пустыми"
    assert "Restart=on-failure" in unit and "StartLimitIntervalSec=0" in unit, \
        "адрес .1 появляется позже старта — экземпляр поднимается сам без лимита"


def test_the_check_reads_the_own_main_file(tmp_path):
    snap = _run(tmp_path, "test", ("install", "10.8.1.1"), rules=UP)
    tests = [c.replace("'", "") for c in _cmds(snap) if c.startswith("dnsmasq --test")]
    assert tests == [f"dnsmasq --test --conf-file=<R>{MAIN}"], tests


def test_without_the_program_only_the_program_package_is_installed(tmp_path):
    snap = _run(tmp_path, "pkg", ("install", "10.8.1.1"), absent=("dnsmasq",), rules=UP)
    assert snap["rc"] == 0, snap
    apt = [c for c in _cmds(snap) if c.startswith("apt")]
    assert apt == ["apt-get install -y -q -o DPkg::Lock::Timeout=120 dnsmasq-base"], apt
    with_program = _run(tmp_path, "nopkg", ("install", "10.8.1.1"), rules=UP)
    assert not [c for c in _cmds(with_program) if c.startswith("apt-get")]


def test_the_program_on_the_host_is_marked_as_installed_by_hand(tmp_path):
    """На хостах прежних установок dnsmasq-base стоит зависимостью пакета dnsmasq: без пометки `apt purge dnsmasq`
    и `apt autoremove` унесли бы программу, и экземпляр упал бы на первом перезапуске."""
    snap = _run(tmp_path, "mark", ("install", "10.8.1.1"), rules=UP)
    assert snap["rc"] == 0, snap
    assert "apt-mark manual -o DPkg::Lock::Timeout=120 dnsmasq-base" in _cmds(snap), _cmds(snap)
    failed = _run(tmp_path, "markfail", ("install", "10.8.1.1"), rules=(rule("apt-mark *", rc=100), *UP))
    assert failed["rc"] == 0, "отказ пометки остановил установку при программе на месте"


@pytest.mark.parametrize("addr", ["10.8.1.1", "0.0.0.0", "*"])
def test_a_foreign_listener_on_our_address_is_refused_by_name_and_left_alone(tmp_path, addr):
    snap = _run(tmp_path, "taken", ("install", "10.8.1.1"), seed={CONF: conf("10.9.1.1")},
                rules=(taken(addr, "named"),))
    assert snap["rc"] == 1, snap
    err = "\n".join(snap["stderr"])
    assert "ОШИБКА[port_taken]" in err and "named" in err, err
    assert _text(snap, CONF) == "seed", "свой прежний конфиг не возвращён"
    assert not [c for c in _cmds(snap) if c.startswith(("systemctl restart", "systemctl stop", "kill"))], _cmds(snap)


def test_a_foreign_listener_on_a_first_install_leaves_no_own_files(tmp_path):
    snap = _run(tmp_path, "first", ("install", "10.8.1.1"), rules=(taken("0.0.0.0", "dnsmasq"),))
    assert snap["rc"] == 1 and "dnsmasq" in "\n".join(snap["stderr"]), snap
    assert not [k for k in snap["tree"] if k.startswith(OWN) and not k.endswith("/")], sorted(snap["tree"])
    assert _foreign_service_calls(snap) == [], "чужой dnsmasq на всех адресах тронут"


@pytest.mark.parametrize("other", [
    "",                                                     # только свой экземпляр
    line("127.0.0.53", ("systemd-resolved", 9)),            # чужой, но на чужом адресе
    line("[::]", ("named", 77)),                            # сокет только IPv6 привязке IPv4 не мешает
], ids=["own", "elsewhere", "v6-only"])
def test_a_listener_that_does_not_block_us_is_not_a_refusal(tmp_path, other):
    ss = rule("ss -Hlnup *", out=other + line("10.8.1.1", ("dnsmasq", OWN_PID)))
    snap = _run(tmp_path, "free", ("install", "10.8.1.1"), rules=(MAINPID, ss, *UP))
    assert snap["rc"] == 0, snap
    assert "ОШИБКА" not in _err(snap), _err(snap)


# ── снос системной службы dnsmasq ────────────────────────────────────────────

def test_the_system_dnsmasq_holding_our_port_is_disabled_and_said_and_the_install_goes_on(tmp_path):
    snap = _run(tmp_path, "sys", ("install", "10.8.1.1"), seed=sys_seed(), rules=system_dnsmasq())
    assert snap["rc"] == 0, snap
    cmds = _cmds(snap)
    assert DISABLE in cmds, cmds
    assert cmds.index(DISABLE) < cmds.index("systemctl restart awgbot-dns"), "свой экземпляр поднят до выключения"
    assert "ВНИМАНИЕ[dnsmasq_disabled]" in _err(snap), _err(snap)
    assert _listen(snap) == ["10.8.1.1"]


@pytest.mark.parametrize("cgroup", ["0::/user.slice/user-1000.slice/session-3.scope\n",
                                    "0::/machine.slice/libvirtd.service\n", None,
                                    "0::/lxc.payload.c1/system.slice/dnsmasq.service\n",
                                    "0::/machine.slice/systemd-nspawn@c1.service/payload/system.slice/dnsmasq.service\n"],
                         ids=["user", "libvirt", "gone", "lxc", "nspawn"])
def test_one_holder_outside_the_system_service_is_refused_and_nothing_is_disabled(tmp_path, cgroup):
    """Каждый процесс-держатель — в группе системной службы, иначе это чужой dnsmasq (по имени не судим)."""
    seed = {**sys_seed(812), **({"/proc/900/cgroup": cgroup} if cgroup else {}), CONF: conf("10.9.1.1")}
    snap = _run(tmp_path, "mixed", ("install", "10.8.1.1"), seed=seed, rules=system_dnsmasq("0.0.0.0", 812, 900))
    assert snap["rc"] == 1 and "ОШИБКА[port_taken]" in _err(snap) and "dnsmasq" in _err(snap), snap
    assert _foreign_service_calls(snap) == [], "чужой процесс — а служба тронута"
    assert _text(snap, CONF) == "seed", "свой прежний конфиг не возвращён"


@pytest.mark.parametrize("resolv", [
    "nameserver 127.0.0.1\n",
    "nameserver 10.8.1.1\n",
    "# без nameserver библиотека спрашивает 127.0.0.1\n",
    None,
], ids=["loopback", "its-address", "no-nameserver", "no-file"])
def test_the_system_dnsmasq_that_is_the_host_dns_is_not_disabled_but_refused(tmp_path, resolv):
    seed = {**sys_seed(resolv=resolv), CONF: conf("10.9.1.1")}
    snap = _run(tmp_path, "hostdns", ("install", "10.8.1.1"), seed=seed, rules=system_dnsmasq("10.8.1.1"))
    assert snap["rc"] == 1 and "ОШИБКА[dnsmasq_host_dns]" in _err(snap), snap
    assert _foreign_service_calls(snap) == [], "DNS самого сервера выключен"
    assert _text(snap, CONF) == "seed", "свой прежний конфиг не возвращён"
    assert "systemctl restart awgbot-dns" not in _cmds(snap)


HOST_ADDRS = ("1: lo    inet 127.0.0.1/8 scope host lo\\       valid_lft forever preferred_lft forever\n"
              "2: eth0    inet 192.0.2.10/24 brd 192.0.2.255 scope global eth0\\       valid_lft forever\n")


@pytest.mark.parametrize("ns, refused", [("192.0.2.10", True), ("198.51.100.7", False)], ids=["own", "foreign"])
def test_the_system_dnsmasq_on_all_addresses_is_the_host_dns_by_any_own_address_of_the_host(tmp_path, ns, refused):
    """Слушает все адреса — DNS хоста и тогда, когда resolv.conf называет его не петлёй, а собственным адресом."""
    seed = {**sys_seed(resolv=f"nameserver {ns}\n"), CONF: conf("10.9.1.1")}
    rules = (rule("ip -4 -o addr show*", out=HOST_ADDRS), *system_dnsmasq("0.0.0.0"))
    snap = _run(tmp_path, "hostaddr", ("install", "10.8.1.1"), seed=seed, rules=rules)
    if refused:
        assert snap["rc"] == 1 and "ОШИБКА[dnsmasq_host_dns]" in _err(snap), snap
        assert _foreign_service_calls(snap) == [] and _text(snap, CONF) == "seed", "DNS самого сервера выключен"
    else:
        assert snap["rc"] == 0 and DISABLE in _cmds(snap), snap


def test_a_cgroup_v1_line_of_the_system_service_counts(tmp_path):
    seed = {**sys_seed(), "/proc/812/cgroup": "12:pids:/system.slice/dnsmasq.service\n1:name=systemd:/system.slice/dnsmasq.service\n"}
    snap = _run(tmp_path, "v1", ("install", "10.8.1.1"), seed=seed, rules=system_dnsmasq())
    assert snap["rc"] == 0 and DISABLE in _cmds(snap), snap


def test_the_refusal_names_the_holder_outside_the_system_service(tmp_path):
    """Первая строка ss — системная служба, вторая — чужой процесс: назван тот, из-за кого отказ."""
    out = line("0.0.0.0", ("dnsmasq", 812)) + line("10.8.1.1", ("named", 77))
    snap = _run(tmp_path, "which", ("install", "10.8.1.1"), seed={**sys_seed(812), CONF: conf("10.9.1.1")},
                rules=(MAINPID, rule("ss -Hlnup *", out=out)))
    assert snap["rc"] == 1 and "ОШИБКА[port_taken]" in _err(snap) and "named" in _err(snap), _err(snap)
    assert _foreign_service_calls(snap) == []


@pytest.mark.parametrize("resolv, upstream, refused", [
    ("nameserver 127.0.0.53\n", "nameserver 127.0.0.1\n", True),
    ("nameserver 127.0.0.53\n", "nameserver 192.0.2.10\n", True),
    ("nameserver 127.0.0.53\n", "nameserver 198.51.100.7\n", False),
    ("nameserver 127.0.0.53\n", None, False),
    ("nameserver 127.0.0.54\n", None, False),
    ("nameserver 127.0.0.54\n", "nameserver 127.0.0.1\n", True),
], ids=["stub-loopback", "stub-own-address", "stub-foreign", "stub-no-file", "stub54", "stub54-loopback"])
def test_behind_the_resolved_stub_its_servers_are_judged_by_the_same_rules(tmp_path, resolv, upstream, refused):
    """Заглушка systemd-resolved спрашивает свои серверы: тот, что ведёт на системный dnsmasq, — DNS самого сервера."""
    seed = {**sys_seed(resolv=resolv), CONF: conf("10.9.1.1"),
            **({"/run/systemd/resolve/resolv.conf": upstream} if upstream else {})}
    rules = (rule("ip -4 -o addr show*", out=HOST_ADDRS), *system_dnsmasq("0.0.0.0"))
    snap = _run(tmp_path, "stub", ("install", "10.8.1.1"), seed=seed, rules=rules)
    if refused:
        assert snap["rc"] == 1 and "ОШИБКА[dnsmasq_host_dns]" in _err(snap), snap
        assert _foreign_service_calls(snap) == [], "DNS самого сервера выключен"
    else:
        assert snap["rc"] == 0 and DISABLE in _cmds(snap), snap


SYS_HELD = rule("ss -Hlnup *", out=line("0.0.0.0", ("dnsmasq", 812), ("dnsmasq", 813)), times=2)
BACK = ("systemctl enable dnsmasq.service", "systemctl start dnsmasq.service")


@pytest.mark.parametrize("fail", [
    (rule("ss -Hlnup *", out=line("0.0.0.0", ("named", 77))),),
    (rule("systemctl restart awgbot-dns", rc=1, times=1), bound("10.8.1.1")),
    (rule("systemctl is-active --quiet awgbot-dns", rc=3), bound("10.8.1.1")),
    (),
], ids=["still-held", "restart", "not-active", "not-bound"])
def test_any_refusal_after_disabling_brings_the_system_dnsmasq_back_and_says_no_warning(tmp_path, fail):
    """Снос — только вместе с удачей своего экземпляра: иначе пользователи без DNS, а служба не поднимется и после
    перезагрузки."""
    seed = {**sys_seed(), CONF: conf("10.9.1.1"), MAIN: "# прежний\n", UNIT: "# прежний\n"}
    snap = _run(tmp_path, "back", ("install", "10.8.1.1"), seed=seed, rules=(MAINPID, SYS_HELD, *fail))
    cmds = _cmds(snap)
    assert snap["rc"] == 1 and "ВНИМАНИЕ" not in _err(snap), snap
    assert DISABLE in cmds and all(c in cmds for c in BACK), cmds
    assert cmds.index(DISABLE) < cmds.index(BACK[0]) < cmds.index(BACK[1])
    restarts = [i for i, c in enumerate(cmds) if c == "systemctl restart awgbot-dns"]
    if restarts:                                  # свой поднимался на новых файлах — на прежних уже после службы
        assert cmds.index("systemctl stop awgbot-dns") < cmds.index(BACK[1]) < restarts[-1], cmds
    assert all(_text(snap, p) == "seed" for p in seed if p != "/proc/812/cgroup" and p != "/proc/813/cgroup"
               and p != "/etc/resolv.conf"), "свои прежние файлы не возвращены"


def test_the_system_dnsmasq_comes_back_as_it_was(tmp_path):
    """Была запущена, но не включена в автозагрузку — возвращается запущенной и не включённой."""
    was = (rule("systemctl is-enabled --quiet dnsmasq.service", rc=1),)
    snap = _run(tmp_path, "was", ("install", "10.8.1.1"), seed={**sys_seed(), CONF: conf("10.9.1.1")},
                rules=(*was, MAINPID, SYS_HELD))
    assert snap["rc"] == 1 and BACK[1] in _cmds(snap) and BACK[0] not in _cmds(snap), _cmds(snap)


def test_a_port_still_held_after_disabling_the_system_dnsmasq_is_refused(tmp_path):
    rules = system_dnsmasq(after=line("0.0.0.0", ("named", 77)))
    snap = _run(tmp_path, "still", ("install", "10.8.1.1"), seed={**sys_seed(), CONF: conf("10.9.1.1")}, rules=rules)
    assert snap["rc"] == 1 and "ОШИБКА[port_taken]" in _err(snap) and "named" in _err(snap), snap
    assert DISABLE in _cmds(snap) and "systemctl restart awgbot-dns" not in _cmds(snap)
    assert _text(snap, CONF) == "seed"


def test_the_plan_names_the_disabling_and_does_nothing(tmp_path):
    snap = _run(tmp_path, "plansys", ("plan", "10.8.1.1"), seed=sys_seed(), rules=system_dnsmasq())
    assert snap["rc"] == 0, snap
    assert any("would:" in ln and DISABLE in ln for ln in snap["stdout"]), snap["stdout"]
    assert DISABLE not in _cmds(snap) and _written(snap) == [], (_cmds(snap), _written(snap))


# ── ожидание факта ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("ss", [None, bound("10.9.1.1"), rule("ss -Hlnup *", out=line("10.8.1.1", ("dnsmasq", 5150)))],
                         ids=["nothing", "other-address", "other-process"])
def test_an_active_unit_that_did_not_take_the_address_is_rolled_back(tmp_path, ss):
    """Юнит Type=simple «активен» сразу, отказ привязки приходит позже: без ожидания факта скрипт ответил бы
    «готово» и стёр копии прежних файлов — DNS нет у всех."""
    seed = {CONF: conf("10.9.1.1"), MAIN: "# прежний\n", UNIT: "# прежний\n"}
    snap = _run(tmp_path, "unbound", ("install", "10.8.1.1"), seed=seed,
                rules=(MAINPID, rule("ss -Hlnup *", times=1), *((ss,) if ss else ())))   # до рестарта порт свободен
    assert snap["rc"] == 1 and "ОШИБКА[dnsmasq_down]" in _err(snap), snap
    assert all(_text(snap, p) == "seed" for p in seed), {p: _text(snap, p) for p in seed}
    assert _cmds(snap).count("systemctl restart awgbot-dns") == 2, "прежний экземпляр не поднят на прежних файлах"


def test_the_address_taken_by_the_own_main_process_is_ok(tmp_path):
    snap = _run(tmp_path, "boundok", ("add", "10.9.1.1"), seed={CONF: conf("10.8.1.1")},
                rules=(MAINPID, bound("10.8.1.1", "10.9.1.1"), *UP))
    assert snap["rc"] == 0 and _listen(snap) == ["10.8.1.1", "10.9.1.1"], snap


def test_install_is_idempotent(tmp_path):
    snap = _run(tmp_path, "again", ("install", "10.8.1.1"), pre=(("install", "10.8.1.1"),), rules=UP)
    assert snap["rc"] == 0 and _listen(snap) == ["10.8.1.1"], "повтор не дублирует адрес"


def test_add_and_remove_keep_the_list_and_refuse_to_empty_it(tmp_path):
    two = _run(tmp_path, "add", ("add", "10.9.1.1"), seed={CONF: conf("10.8.1.1")}, rules=UP)
    assert two["rc"] == 0 and _listen(two) == ["10.8.1.1", "10.9.1.1"]
    assert "10.8.1.1 10.9.1.1" in "\n".join(two["stdout"]), two["stdout"]
    one = _run(tmp_path, "remove", ("remove", "10.8.1.1"), seed={CONF: conf("10.8.1.1", "10.9.1.1")}, rules=UP)
    assert one["rc"] == 0 and _listen(one) == ["10.9.1.1"]
    last = _run(tmp_path, "last", ("remove", "10.8.1.1"), seed={CONF: conf("10.8.1.1")})
    assert last["rc"] == 1 and "ОШИБКА[last_addr]" in "\n".join(last["stderr"])
    assert _text(last, CONF) == "seed"


def test_add_without_a_config_installs(tmp_path):
    snap = _run(tmp_path, "addnew", ("add", "10.8.1.1"), rules=UP)
    assert snap["rc"] == 0 and _listen(snap) == ["10.8.1.1"] and _text(snap, MAIN) is not None


def test_status_reports_addresses_and_the_own_unit(tmp_path):
    none = _run(tmp_path, "st0", ("status",))
    assert none["rc"] == 1 and "ADDRS=" in none["stdout"]
    up = _run(tmp_path, "st1", ("status",), seed={CONF: conf("10.8.1.1")})
    assert up["rc"] == 0 and "ADDRS=10.8.1.1" in up["stdout"] and "ACTIVE=1" in up["stdout"]
    down = _run(tmp_path, "st2", ("status",), seed={CONF: conf("10.8.1.1")},
                rules=(rule("systemctl is-active --quiet awgbot-dns", rc=3),))
    assert down["rc"] == 1 and "ACTIVE=0" in down["stdout"]


def test_a_first_install_that_does_not_come_up_removes_its_files_and_unit(tmp_path):
    snap = _run(tmp_path, "down", ("install", "10.8.1.1"),
                rules=(rule("systemctl is-active --quiet awgbot-dns", rc=3),))
    assert snap["rc"] == 1 and "ОШИБКА[dnsmasq_down]" in "\n".join(snap["stderr"]), snap
    assert not [k for k in snap["tree"] if k.startswith(OWN) and not k.endswith("/")], sorted(snap["tree"])
    assert "systemctl disable --now awgbot-dns" in _cmds(snap), "юнит без конфига падал бы на каждой загрузке"


@pytest.mark.parametrize("how", ["test", "restart"])
def test_a_failed_check_or_restart_returns_the_previous_own_files(tmp_path, how):
    fail = (rule("dnsmasq --test *", rc=1, err="dnsmasq: illegal repeated keyword\n") if how == "test"
            else rule("systemctl restart awgbot-dns", rc=1, times=1))
    seed = {CONF: conf("10.8.1.1"), MAIN: "# прежний\n", UNIT: "# прежний\n"}
    snap = _run(tmp_path, "back", ("add", "10.9.1.1"), seed=seed, rules=(fail,))
    assert snap["rc"] == 1, snap
    assert all(_text(snap, p) == "seed" for p in seed), {p: _text(snap, p) for p in seed}
    if how == "test":
        assert "systemctl daemon-reload" in _cmds(snap) and _cmds(snap).count("systemctl restart awgbot-dns") == 1, \
            "с отвергнутым конфигом до рестарта дело дошло"


def test_plan_changes_nothing(tmp_path):
    snap = _run(tmp_path, "plan", ("plan", "10.8.1.1"), seed=dict(FOREIGN))
    assert snap["rc"] == 0 and any("would:" in ln for ln in snap["stdout"])
    assert _written(snap) == [], _written(snap)


@pytest.mark.parametrize("argv", [("install",), ("install", "nope"), ("add", "10.8.1"), ("bogus",), ("dropin",),
                                  ("ensure", "10.255.53")])
def test_bad_calls_are_refused(tmp_path, argv):
    assert _run(tmp_path, "bad", argv)["rc"] == 2


def test_script_is_executable_in_the_index():
    out = subprocess.run(["git", "ls-files", "-s", "install/awg-resolver-setup.sh"],
                         cwd=ROOT, capture_output=True, text=True).stdout
    assert out.startswith("100755"), out


def test_doh_lists_are_the_same_in_the_resolver_and_the_gateway():
    """Копии списка DoH расходились (nextdns только у шлюза): домен, не попавший в список резолвера
    сервера, уходил бы мимо наборов. Обвязка сервера своего списка больше не держит — адрес перехвата
    слушает тот же экземпляр с защитами резолвера."""
    import re as _re
    lists = {}
    for name in ("awg-resolver-setup.sh", "routing-host-setup.sh", "routing-gw-setup.sh"):
        text = (ROOT / "install" / name).read_text(encoding="utf-8")
        lists[name] = sorted(set(_re.findall(r"^address=/([^/]+)/$", text, _re.M)))
    assert lists["awg-resolver-setup.sh"] == lists["routing-gw-setup.sh"] and lists["awg-resolver-setup.sh"], lists
    assert lists["routing-host-setup.sh"] == [], "у обвязки сервера снова свой список DoH — второй владелец защит"


@pytest.mark.parametrize("how", ["bare", "dot-slash", "full"])
def test_the_port_part_is_found_however_the_script_is_named_from_its_directory(tmp_path, how):
    """Часть `lib/dnsport.sh` ищется рядом с самим скриптом, а не по `$0`: запуск голым именем из каталога поставки
    (`bash awg-resolver-setup.sh …` в терминале) падал на подключении части, не дойдя ни до одного режима."""
    import shutil
    home = tmp_path / "install"
    (home / "lib").mkdir(parents=True)
    shutil.copy(SCRIPT, home / S)
    shutil.copy(ROOT / "install" / "lib" / "dnsport.sh", home / "lib" / "dnsport.sh")
    name = {"bare": S, "dot-slash": f"./{S}", "full": str(home / S)}[how]
    r = subprocess.run(["bash", name, "--help"], cwd=home, capture_output=True, text=True, timeout=20,
                       env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 0 and r.stderr == "", (r.returncode, r.stderr)
    assert f"\n# {S} " in r.stdout, r.stdout[:200]
    r = subprocess.run(["bash", name, "nonsense"], cwd=home, capture_output=True, text=True, timeout=20,
                       env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 2 and "[resolver:ОШИБКА[usage]]" in r.stderr, (r.returncode, r.stderr)
