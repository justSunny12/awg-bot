"""
install/routing-link-setup.sh на ВПС: форма значений до любых действий.

Значения приходят из окружения (бот: строка слота в базе, настройки) и из
app.yaml, а идут в строки команд, в конфиги AWG обеих сторон линка и в
арифметику. Не по форме — отказ кодом 2 со строкой «… не по форме — ничего не
меняю», и ни одной программы, ни одного файла до отказа.

Цена ошибки: `LINK_PORT=$'443\\nPostUp = touch …'` — строка `PostUp` в конфиге
линка, `awg-quick up` исполняет её от root; `CLIENT_SUBNET=…;cmd` — команда в
`run "iptables … -s $CLIENT_SUBNET …"` от root при каждом реассерте юнита
`awg-link@`; путь с кавычкой или пробелом — то же в строках `run`.

Скрипт идёт целиком под sh (`id`, `awg`, `awg-quick`, `ip`, `iptables` —
подставные с журналом, как в соседних тестах скрипта линка); файлы и следы
исполнения — во временном каталоге теста.
"""
from __future__ import annotations

import subprocess

import pytest

from tests5.kit.shell import SH
from tests5.scripts.links.test_link_script_rekey import SCRIPT, _Vps

pytestmark = pytest.mark.unit


def _run(vps: _Vps, mode: str | None, **env) -> subprocess.CompletedProcess:
    base = {"PATH": f"{vps.bin}:/usr/bin:/bin", "LINK_IF": "awglink", "LINK_CIDR": "10.99.99.0/30",
            "LINK_PORT": "51821", "AWG_CONF_DIR": str(vps.conf_dir), "GW_CONF_OUT": str(vps.gw),
            "CLIENT_SUBNET": "10.8.1.0/24", "LINK_KEEPALIVE": "25-35",
            "ENDPOINT_HOST": "vps.example.org",
            "UNIT_TEMPLATE": str(vps.tmp / "awg-link@.service")}
    base.update(env)
    vps.log.write_text("", encoding="utf-8")
    return subprocess.run([SH, str(SCRIPT), *([mode] if mode else [])], capture_output=True, text=True,
                          env=base, cwd=vps.tmp)


@pytest.fixture()
def vps(tmp_path):
    return _Vps(tmp_path)


def _snapshot(vps) -> dict:
    return {p: p.read_bytes() for d in (vps.conf_dir, vps.root, vps.tmp) for p in d.iterdir() if p.is_file()
            and p != vps.log}


def _refused(vps, r, before):
    assert r.returncode == 3, f"код {r.returncode}\n{r.stdout}{r.stderr}"
    assert "не по форме — ничего не меняю" in r.stderr, r.stderr
    assert vps.calls() == [], f"до отказа запущены программы: {vps.calls()}"
    assert _snapshot(vps) == before, "до отказа тронуты файлы"
    assert not list(vps.tmp.glob("pwn*")), "значение исполнилось командой"


BAD = [
    ("LINK_PORT", "443\nPostUp = touch pwn"),
    ("LINK_PORT", "0"),
    ("LINK_PORT", "70000"),
    ("LINK_PORT", "-1"),
    ("LINK_PORT", "443;touch pwn"),
    ("LINK_CIDR", "10.99.99.0/30\nPreUp = touch pwn"),
    ("LINK_CIDR", "x[$(touch pwn)]"),
    ("LINK_CIDR", "10.99.99.0"),
    ("LINK_CIDR", "10.99.99.0/33"),
    ("LINK_CIDR", "300.99.99.0/30"),
    ("CLIENT_SUBNET", "10.8.1.0/24;touch pwn"),
    ("CLIENT_SUBNET", "10.8.1.0/24 -j ACCEPT"),
    ("LINK_VPS_ADDR", "10.99.99.1;touch pwn"),
    ("LINK_VPS_ADDR", "10.99.99.1\nPostUp = id"),
    ("LINK_GW_ADDR", "10.99.99.2\nPostUp = id"),
    ("LINK_GW_ADDR", "10.99.99.256"),
    ("ENDPOINT_HOST", "vps.example.org;touch pwn"),
    ("ENDPOINT_HOST", "-oProxyCommand=x"),
    ("ENDPOINT_HOST", "vps example"),
    ("ENDPOINT_HOST", "vps.example.org\nPostUp = id"),
    ("ROUTING_TABLE", "100;touch pwn"),
    ("ROUTING_TABLE", "x"),
    ("ROUTING_TABLE", "99999999999"),
    ("AWG_CONF_DIR", "/etc/amnezia/x';touch pwn;'"),
    ("AWG_CONF_DIR", "/etc/amnezia/../x"),
    ("AWG_CONF_DIR", "/etc/amnezia/a b"),
    ("AWG_CONF_DIR", "etc/amnezia"),
    ("GW_CONF_OUT", "/root/gw.conf;touch pwn"),
    ("GW_CONF_OUT", "/root/$(touch pwn)"),
    ("UNIT_TEMPLATE", "/etc/systemd/system/awg link@.service"),
    ("UNIT_TEMPLATE", '/etc/systemd/system/"x"'),
    ("LINK_IF", ";;;"),
    ("LINK_IF", "-awglink"),
]


@pytest.mark.parametrize("mode", [None, "--apply", "--reassert"], ids=["plan", "apply", "reassert"])
@pytest.mark.parametrize("key, value", BAD, ids=[f"{k}-{i}" for i, (k, _) in enumerate(BAD)])
def test_a_value_out_of_shape_is_exit_2_before_anything(vps, mode, key, value):
    before = _snapshot(vps)
    _refused(vps, _run(vps, mode, **{key: value}), before)


@pytest.mark.parametrize("mode", ["--apply", "--rekey", "--join-stage", "--rekey-stage"])
def test_without_the_client_subnet_the_modes_writing_the_gateway_side_refuse(vps, mode):
    """Подсеть пользователей идёт в AllowedIPs шлюзовой стороны: своего умолчания у скрипта нет."""
    before = _snapshot(vps)
    r = _run(vps, mode, CLIENT_SUBNET="", JOIN_ID="0123456789abcdef")
    assert r.returncode == 3, f"код {r.returncode}\n{r.stdout}{r.stderr}"
    assert "CLIENT_SUBNET" in r.stderr, r.stderr
    assert vps.calls() == [], f"до отказа запущены программы: {vps.calls()}"
    assert _snapshot(vps) == before, "до отказа тронуты файлы"


@pytest.mark.parametrize("mode", [None, "--reassert", "--down", "--rollback", "--adopt"])
def test_without_the_client_subnet_the_other_modes_do_not_refuse(vps, mode):
    """Юнит линка, откат и приём конфига зовут скрипт без подсети пользователей."""
    r = _run(vps, mode, CLIENT_SUBNET="")
    assert r.returncode != 3 and "CLIENT_SUBNET" not in r.stderr, r.stdout + r.stderr


GOOD = [
    {},
    {"LINK_PORT": "1"}, {"LINK_PORT": "65535"},
    {"LINK_CIDR": "10.99.99.4/30", "LINK_IF": "awglink2"},
    {"CLIENT_SUBNET": "192.168.77.0/24"},
    {"ENDPOINT_HOST": "203.0.113.5"}, {"ENDPOINT_HOST": "a-b.example.org"},
    {"ROUTING_TABLE": "4294967295"}, {"ROUTING_TABLE": ""},
    {"LINK_IF": "awg.link-2_x"},
]


@pytest.mark.parametrize("env", GOOD, ids=[",".join(f"{k}={v}" for k, v in e.items()) or "defaults" for e in GOOD])
def test_values_in_shape_still_go_through_the_plan(vps, env):
    r = _run(vps, None, **env)
    assert r.returncode == 0, f"{env} отвергнуто: {r.stdout}{r.stderr}"
    assert "не по форме" not in r.stderr, r.stderr
