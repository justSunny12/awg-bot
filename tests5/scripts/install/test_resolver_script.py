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

from tests5.kit.shcases.resolver import CONF, DIG, DIR, FOREIGN, MAIN, S, UNIT, conf, taken
from tests5.kit.shkit import Case, rule, run_case

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "install" / S
OWN = (f"<R>{DIR}/", f"<R>{UNIT}")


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


def test_install_writes_only_its_own_directory_and_unit_next_to_foreign_dnsmasq_files(tmp_path):
    snap = _run(tmp_path, "fresh", ("install", "10.8.1.1"), seed=dict(FOREIGN), rules=(DIG,))
    assert snap["rc"] == 0, snap
    assert all(k.startswith(OWN) for k in _written(snap)), _written(snap)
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
    snap = _run(tmp_path, "keys", ("install", "10.8.1.1"), seed=dict(foreign), rules=(DIG,))
    assert snap["rc"] == 0, snap
    main = _text(snap, MAIN)
    assert "bind-interfaces" in main and "cache-size=10000" in main, main
    assert f"conf-dir=<R>{DIR}/conf.d,*.conf" in main, "главный файл не читает свой каталог дополнений"
    ours = _text(snap, CONF)
    assert not [ln for ln in ours if ln == "bind-interfaces" or ln.startswith("cache-size")], ours
    assert "bind-dynamic" not in main + ours
    assert "no-resolv" in ours and "server=1.1.1.1" in ours and "stop-dns-rebind" in ours


def test_the_unit_runs_the_own_main_file_with_the_right_to_fill_sets_and_restarts_without_limit(tmp_path):
    snap = _run(tmp_path, "unit", ("install", "10.8.1.1"), rules=(DIG,))
    unit = _text(snap, UNIT)
    [start] = [ln for ln in unit if ln.startswith("ExecStart=")]
    assert start.endswith(f"dnsmasq -k --conf-file=<R>{MAIN}"), start
    assert "AmbientCapabilities=CAP_NET_ADMIN" in unit, "без права наборы транзита остаются пустыми"
    assert "Restart=on-failure" in unit and "StartLimitIntervalSec=0" in unit, \
        "адрес .1 появляется позже старта — экземпляр поднимается сам без лимита"


def test_the_check_reads_the_own_main_file(tmp_path):
    snap = _run(tmp_path, "test", ("install", "10.8.1.1"), rules=(DIG,))
    tests = [c.replace("'", "") for c in _cmds(snap) if c.startswith("dnsmasq --test")]
    assert tests == [f"dnsmasq --test --conf-file=<R>{MAIN}"], tests


def test_without_the_program_only_the_program_package_is_installed(tmp_path):
    snap = _run(tmp_path, "pkg", ("install", "10.8.1.1"), absent=("dnsmasq",), rules=(DIG,))
    assert snap["rc"] == 0, snap
    apt = [c for c in _cmds(snap) if c.startswith("apt-get")]
    assert apt == ["apt-get install -y -q -o DPkg::Lock::Timeout=120 dnsmasq-base"], apt
    with_program = _run(tmp_path, "nopkg", ("install", "10.8.1.1"), rules=(DIG,))
    assert not [c for c in _cmds(with_program) if c.startswith("apt-get")]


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


@pytest.mark.parametrize("held", [
    ("10.8.1.1", "dnsmasq", 4242),          # свой экземпляр
    ("127.0.0.53", "systemd-resolved", 9),  # чужой, но на чужом адресе
], ids=["own", "elsewhere"])
def test_a_listener_that_does_not_block_us_is_not_a_refusal(tmp_path, held):
    addr, name, pid = held
    snap = _run(tmp_path, "free", ("install", "10.8.1.1"),
                rules=(taken(addr, name, pid), rule("systemctl show -p MainPID --value awgbot-dns", out="4242\n"),
                       DIG))
    assert snap["rc"] == 0, snap


def test_install_is_idempotent(tmp_path):
    snap = _run(tmp_path, "again", ("install", "10.8.1.1"), pre=(("install", "10.8.1.1"),), rules=(DIG,))
    assert snap["rc"] == 0 and _listen(snap) == ["10.8.1.1"], "повтор не дублирует адрес"


def test_add_and_remove_keep_the_list_and_refuse_to_empty_it(tmp_path):
    two = _run(tmp_path, "add", ("add", "10.9.1.1"), seed={CONF: conf("10.8.1.1")}, rules=(DIG,))
    assert two["rc"] == 0 and _listen(two) == ["10.8.1.1", "10.9.1.1"]
    assert "10.8.1.1 10.9.1.1" in "\n".join(two["stdout"]), two["stdout"]
    one = _run(tmp_path, "remove", ("remove", "10.8.1.1"), seed={CONF: conf("10.8.1.1", "10.9.1.1")})
    assert one["rc"] == 0 and _listen(one) == ["10.9.1.1"]
    last = _run(tmp_path, "last", ("remove", "10.8.1.1"), seed={CONF: conf("10.8.1.1")})
    assert last["rc"] == 1 and "ОШИБКА[last_addr]" in "\n".join(last["stderr"])
    assert _text(last, CONF) == "seed"


def test_add_without_a_config_installs(tmp_path):
    snap = _run(tmp_path, "addnew", ("add", "10.8.1.1"), rules=(DIG,))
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


@pytest.mark.parametrize("argv", [("install",), ("install", "nope"), ("add", "10.8.1"), ("bogus",), ("dropin",)])
def test_bad_calls_are_refused(tmp_path, argv):
    assert _run(tmp_path, "bad", argv)["rc"] == 2


def test_script_is_executable_in_the_index():
    out = subprocess.run(["git", "ls-files", "-s", "install/awg-resolver-setup.sh"],
                         cwd=ROOT, capture_output=True, text=True).stdout
    assert out.startswith("100755"), out


def test_doh_lists_are_the_same_in_all_three_scripts():
    """Три копии списка DoH расходились (nextdns только у шлюза): домен, не
    попавший в список резолвера сервера, уходил бы мимо наборов."""
    import re as _re
    lists = {}
    for name in ("awg-resolver-setup.sh", "routing-host-setup.sh", "routing-gw-setup.sh"):
        text = (ROOT / "install" / name).read_text(encoding="utf-8")
        lists[name] = sorted(set(_re.findall(r"^address=/([^/]+)/$", text, _re.M)))
    assert lists["awg-resolver-setup.sh"] == lists["routing-host-setup.sh"] == lists["routing-gw-setup.sh"], lists
