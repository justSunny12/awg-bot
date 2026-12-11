"""Снятие установки на сервере (`awg-bot uninstall`, хвост `cmd_post_uninstall`) снимает пиры-зонды и второй адрес
ответчика (169.254.88.0/24) только в конфигах продукта каталога AWG из настроек — тем же правилом «своего», что у
возврата и сноса установщиком. Чужой конфиг с адресом из той же сети не переписывается.

Цена ошибки: туннель администратора с адресом из 169.254.88.0/24 в том же каталоге — снятие бота молча вырезает
из его конфига пиры и адрес, туннель ломается после первого перезапуска.
"""
from __future__ import annotations

import pytest

from tests5.kit.shell import put_core_env
from tests5.scripts._parts import _Host, _post

pytestmark = pytest.mark.unit

PROBE = ("[Interface]\nPrivateKey = DUMMY\nAddress = 192.0.2.1/24\nAddress = 169.254.88.1/32\n\n"
         "[Peer]\nPublicKey = DUMMY-A\nAllowedIPs = 192.0.2.2/32\n\n"
         "[Peer]\nPublicKey = DUMMY-P\nAllowedIPs = 169.254.88.2/32\n")


def _plant(h: _Host, rel: str) -> tuple:
    """Конфиги в каталоге `rel` под корнем теста; каталог — в настройках установки."""
    own = h.put(f"{rel}/awg0.conf", PROBE)
    foreign = h.put(f"{rel}/admin0.conf", PROBE.replace("DUMMY-P", "DUMMY-ADMIN"))
    put_core_env(h.tmp / "etc-awg-bot", "server", AWG_CORE_AWG_DIR=str(own.parent))
    h.put("/var/lib/awg-core/iface/awg0.json", "{}")
    return own, foreign


def test_the_probes_go_from_the_own_config_and_the_foreign_config_stays_byte_for_byte(tmp_path):
    h = _Host(tmp_path)
    own, foreign = _plant(h, "/srv/awgconf")            # не каталог по умолчанию: из настроек
    before = foreign.read_bytes()
    r = _post(h, zone=None)
    assert r.returncode == 0, r.stdout + r.stderr
    text = own.read_text(encoding="utf-8")
    assert "169.254.88." not in text and "192.0.2.2/32" in text, text
    assert foreign.read_bytes() == before
    dels = [c for c in h.calls() if c.startswith("ip addr del")]
    assert not [c for c in dels if "admin0" in c], h.calls()


def test_a_directory_out_of_shape_in_the_settings_leaves_every_config_alone(tmp_path):
    h = _Host(tmp_path)
    put_core_env(h.tmp / "etc-awg-bot", "server", AWG_CORE_AWG_DIR="/etc")
    own = h.put("/host/etc/amnezia/amneziawg/awg0.conf", PROBE)    # каталог по умолчанию под корнем теста
    h.put("/var/lib/awg-core/iface/awg0.json", "{}")
    r = _post(h, zone=None)
    assert r.returncode == 0, r.stdout + r.stderr
    assert own.read_text(encoding="utf-8") == PROBE
    assert [ln for ln in r.stdout.splitlines() if ln.startswith("WARN") and "не по форме" in ln], r.stdout
