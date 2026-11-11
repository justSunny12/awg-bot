"""Приём пакета второй стороны на резерве: часть VPN — только IPv4, настройки
гостя — только разделы и ключи белых списков.

Отсев у отправителя — его слово, а не проверка приёма: пакет собирала вторая
сторона пары. Цена ошибки: адрес IPv6 с «зоной» (`fd00::5%x\\nPostUp = id`)
проходит `ipaddress`, и строка уходит в конфиг клона многострочной —
открытие резерва срывается в аварию, когда чинить поздно; разделы `updates`,
`backup`, `network` или пути в настройках гостя — гость, который ходит не туда
и пишет не туда (он заперт в песочнице, но настройки — его поведение).
"""
from __future__ import annotations

from pathlib import Path

import yaml

import pytest

from awgbot.infra import rsvzone
from awgbot.infra.rsvproc.guestconf import _guest_app_yaml
from awgbot.util.rsvpkg import vpn
from tests.unit.test_rsvpkg_vpn import P1, _foreign

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("over", [
    {"addr": "fd00::1/64", "peers": [{"pub": P1, "psk": "", "ip": "fd00::5%x\nPostUp = id"}]},
    {"addr": "fd00::1/64", "peers": [{"pub": P1, "psk": "", "ip": "fd00::5"}]},
    {"addr": "fd00::1%x\nPostUp = id/64"},
    {"peers": [{"pub": P1, "psk": "", "ip": "10.8.1.2%x"}]},
], ids=["v6-peer-zone", "v6-plain", "v6-iface-zone", "v4-zone"])
def test_a_vpn_part_with_ipv6_or_a_zone_is_refused(over):
    with pytest.raises(vpn.VpnPartError):
        vpn.check(_foreign(**over))


def test_a_v4_part_still_passes_and_builds_one_line_per_key():
    part = vpn.check(_foreign())
    conf = vpn.clone_conf(part["ifaces"][0])
    assert "PostUp" not in conf and conf.count("AllowedIPs = ") == 2, conf


# ── app.yaml гостя ───────────────────────────────────────────────────────────
def _app(bot_app: dict, app_guest: dict | None = None) -> dict:
    return yaml.safe_load(_guest_app_yaml({"app": bot_app}, app_guest or {}, "awg0", "Asia/Yekaterinburg"))


def test_sections_outside_the_list_do_not_reach_the_guest():
    """Раздел вне `APP_SECTIONS` (`updates`, `backup`, `network`, `gateway`) из
    пакета в настройки гостя не попадает — ни целиком, ни ключом."""
    got = _app({"updates": {"repo": "DUMMY/elsewhere"}, "backup": {"chat": 1}, "gateway": {"conf_dir": "x"},
                "network": {"self_host": "evil.example.org"}, "client_config": {"dns1": "10.8.1.1"}})
    assert not {"updates", "backup", "gateway"} & set(got), got
    assert "self_host" not in (got.get("network") or {}), got
    assert got["client_config"] == {"dns1": "10.8.1.1"}, got


def test_paths_and_forbidden_keys_inside_allowed_sections_are_dropped():
    """Пути и запрещённые ключи вычищаются и внутри разрешённых разделов;
    свои пути гостя (конфиг резолвера, каталог AWG) ставит сам приём."""
    got = _app({"routing": {"dnsmasq_conf": "/etc/x", "dnsmasq_service": "sshd", "lists_url": "/etc/passwd",
                            "enabled": True, "deep": {"conf_dir": "/x", "keep": 1}},
                "client_config": {"dns1": "/etc/shadow", "dns2": "10.8.1.1"}})
    assert got["routing"]["dnsmasq_conf"] == str(rsvzone.RUN_DIR / "dnsmasq-rf.conf"), got["routing"]
    # без суффикса: проверка юнита в зоне дописывает «.service» сама — и выходит имя юнита из скрипта зоны
    assert got["routing"]["dnsmasq_service"] == "awg-bot-guest-dns", got["routing"]
    script = (Path(rsvzone.__file__).resolve().parents[2] / "install" / "reserve-zone-setup.sh").read_text(encoding="utf-8")
    assert f'DNS_UNIT="/etc/systemd/system/{got["routing"]["dnsmasq_service"]}.service"' in script
    assert "lists_url" not in got["routing"] and got["routing"]["enabled"] is True, got["routing"]
    assert got["routing"]["deep"] == {"keep": 1}, got["routing"]
    assert got["client_config"] == {"dns2": "10.8.1.1"}, got["client_config"]
    assert got["awg"]["conf_dir"] == str(rsvzone.RUN_DIR / "awg") and got["awg"]["interface"] == "awg0"


def test_guest_keys_come_only_from_their_list():
    """`app_guest` — только ключи `APP_GUEST_KEYS` и только скаляры без путей:
    `network.self_host`, `awg.conf_dir`, путь вместо адреса и чужой раздел —
    мимо."""
    got = _app({}, {"network": {"server_host": "vpn.example.org", "self_host": "evil.example.org",
                                "subnet_cidr": "/etc/x", "server_port": 443, "subnet_prefix": ["10.8.1"]},
                    "awg": {"protocol_id": 2, "conf_dir": "/etc/modprobe.d"},
                    "updates": {"repo": "DUMMY/elsewhere"}, "reserve": {"quorum": 3}})
    assert got["network"] == {"server_host": "vpn.example.org", "server_port": 443}, got["network"]
    assert got["awg"]["protocol_id"] == 2 and got["awg"]["conf_dir"] == str(rsvzone.RUN_DIR / "awg"), got["awg"]
    assert "updates" not in got and "reserve" not in got, got


def test_a_package_without_a_proper_app_part_gives_the_guest_defaults_only():
    got = yaml.safe_load(_guest_app_yaml({"app": "updates: x"}, {}, "awg0", ""))
    assert set(got) == {"guest", "role", "awg", "routing"}, got
