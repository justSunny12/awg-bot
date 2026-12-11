"""
install/routing-host-setup.sh и свой экземпляр резолвера: адрес перехвата слушает `awgbot-dns` (файл в своём
каталоге дополнений, вход `ensure` скрипта резолвера), системную службу dnsmasq обвязка не включает, не
перезапускает и не требует. Прогоном целиком (tests5/kit/shkit.py) и по эталонам `shsnap/routing-host-setup`.

Цена ошибки: юнит обвязки идёт на каждой загрузке — включённая им системная служба dnsmasq, снесённая по случаю
сноса, встаёт за тот же адрес, что свой экземпляр (гонка на загрузке, DNS пользователей «через раз»); адрес
перехвата в каталоге системной службы никто не слушает — DNS нет у всех со старыми конфигами.
"""
from __future__ import annotations

import dataclasses
import json
import re

import pytest

from tests5.kit.shcases import host as H
from tests5.kit.shkit import INSTALL, SNAP, rule, run_case

pytestmark = pytest.mark.unit

_SYSTEM = re.compile(r"\bdnsmasq\.service\b|\bsystemctl\b[^\n]*\bdnsmasq\b(?![-.\w])")


def _case(name):
    [c] = [c for c in H.CASES if c.name == name]
    return c


def test_the_script_never_names_the_system_dnsmasq_service():
    code = [ln for ln in (INSTALL / H.S).read_text(encoding="utf-8").splitlines() if not ln.lstrip().startswith("#")]
    found = [ln for ln in code if _SYSTEM.search(ln)]
    assert found == [], found


def test_no_etalon_of_the_script_calls_the_system_dnsmasq_service():
    """Сам скрипт и скрипт резолвера, которого он зовёт: ни одного вызова системной службы, кроме случая сноса."""
    for p in sorted((SNAP / "routing-host-setup").glob("*.json")):
        snap = json.loads(p.read_text(encoding="utf-8"))
        # взгляд, какой служба была до сноса (is-enabled/is-active), — чтение, не действие
        bad = [c["cmd"] for c in snap["calls"] if _SYSTEM.search(c["cmd"])
               and not c["cmd"].startswith(("systemctl is-enabled", "systemctl is-active"))]
        if p.stem == "apply.system-dnsmasq":     # снос — только по слову развёртывания
            assert bad == ["systemctl disable --now dnsmasq.service"], bad
        else:
            assert bad == [], (p.name, bad)


def test_without_a_resolver_of_users_the_intercept_address_lands_in_the_own_conf_dir(tmp_path):
    snap = run_case(_case("apply.dummy"), tmp_path)
    assert snap["rc"] == 0, snap["stderr"]
    assert "listen-address=10.255.53.1" in snap["tree"]["<R>" + H.INTERCEPT]["text"]
    assert "<R>/etc/awgbot-dns/dnsmasq.conf" in snap["tree"] and "<R>/etc/systemd/system/awgbot-dns.service" in snap["tree"]
    assert not [k for k in snap["tree"] if k.startswith("<R>/etc/dnsmasq.d/") or "dnsmasq.service.d" in k]
    assert "systemctl restart awgbot-dns" in [c["cmd"] for c in snap["calls"]]


def test_with_a_resolver_of_users_there_is_no_intercept_file(tmp_path):
    snap = run_case(_case("apply.resolver"), tmp_path)
    assert snap["rc"] == 0 and "<R>" + H.INTERCEPT not in snap["tree"], snap


def test_rollback_drops_the_intercept_file_and_stops_an_instance_with_nothing_to_listen(tmp_path):
    snap = run_case(_case("rollback"), tmp_path)
    assert snap["rc"] == 0 and "<R>" + H.INTERCEPT in snap["gone"], snap
    assert "systemctl disable --now awgbot-dns" in [c["cmd"] for c in snap["calls"]]


def test_the_intercept_alone_has_the_upstreams_of_the_old_releases_and_no_resolver_file(tmp_path):
    snap = run_case(_case("apply.dummy"), tmp_path)
    text = snap["tree"]["<R>" + H.INTERCEPT]["text"]
    assert [ln for ln in text if ln.startswith("server=")] == ["server=1.1.1.1", "server=9.9.9.9"], text
    assert "<R>" + H.RESOLVER not in snap["tree"], "файл резолвера без адресов пользователей заведён"


def _resolver_calls(snap):
    return [ln for ln in snap["stdout"] if "awg-resolver-setup.sh" in ln]


def test_without_the_word_the_apply_does_not_disable_the_system_dnsmasq_and_fails(tmp_path):
    snap = run_case(_case("apply.system-dnsmasq-no-word"), tmp_path)
    cmds = [c["cmd"] for c in snap["calls"]]
    assert snap["rc"] != 0 and "systemctl disable --now dnsmasq.service" not in cmds, snap
    assert "ОШИБКА[dnsmasq_system]" in "\n".join(snap["stderr"]), snap["stderr"]
    assert not [ln for ln in _resolver_calls(snap) if "--takeover" in ln], _resolver_calls(snap)


def test_the_word_goes_to_the_resolver_script_only_from_the_environment_of_the_apply(tmp_path):
    snap = run_case(_case("apply.system-dnsmasq"), tmp_path)
    assert [ln for ln in _resolver_calls(snap) if "intercept --takeover 10.255.53.1" in ln], _resolver_calls(snap)
    unit = run_case(_case("install-unit"), tmp_path / "unit")
    text = "\n".join(unit["tree"]["<R>" + H.UNIT]["text"])
    assert "DNS_TAKEOVER" not in text and "--takeover" not in text, text


def test_with_a_resolver_of_users_the_apply_drops_the_intercept_without_installing_anything(tmp_path):
    snap = run_case(_case("apply.resolver"), tmp_path)
    calls = _resolver_calls(snap)
    assert [ln for ln in calls if ln.rstrip().endswith("unintercept")] and not [ln for ln in calls if " intercept" in ln]


def test_a_failed_unintercept_in_the_rollback_is_not_swallowed_and_keeps_the_dummy(tmp_path):
    """Снятие адреса перехвата отказало — файл перехвата возвращён и называет адрес dummy: dummy остаётся, откат
    кончается кодом 1, прочее снято."""
    base = _case("rollback")
    seed = {**base.seed, H.RESOLVER: "listen-address=10.8.1.1\nno-resolv\n"}
    case = dataclasses.replace(base, name="rollback.unintercept-fails", seed=seed,
                               rules=(*base.rules, rule("systemctl restart awgbot-dns", rc=1, times=1)))
    snap = run_case(case, tmp_path)
    cmds = [c["cmd"] for c in snap["calls"]]
    assert snap["rc"] == 1, snap
    assert "<R>" + H.INTERCEPT in snap["tree"] and "ip link del awgdns0" not in cmds, cmds
    assert "systemctl disable --now awg-bot-routing.service" in cmds, "остальное в откате не снято"
