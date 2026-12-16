"""Снятие установки на сервере (`awg-bot uninstall`, хвост `cmd_post_uninstall`) конфиги интерфейсов каталога AWG
из настроек не переписывает — ни свои, ни чужие: интерфейсы с пользователями остаются как есть, адреса с них не
снимаются. Каталог в настройках не по форме — строка об этом, и линки до шлюзов в нём не трогаются.

Цена ошибки: снятие бота вырезает из конфига интерфейса пиры и адреса по признаку сети — туннель, который
администратор держит в том же каталоге, ломается после первого перезапуска.
"""
from __future__ import annotations

import pytest

from tests5.kit.shell import put_core_env
from tests5.scripts._parts import _Host, _post

pytestmark = pytest.mark.unit

CONF = ("[Interface]\nPrivateKey = DUMMY\nAddress = 192.0.2.1/24\nAddress = 169.254.88.1/32\n\n"
        "[Peer]\nPublicKey = DUMMY-A\nAllowedIPs = 192.0.2.2/32\n\n"
        "[Peer]\nPublicKey = DUMMY-P\nAllowedIPs = 169.254.88.2/32\n")


def test_the_configs_of_the_awg_directory_stay_byte_for_byte(tmp_path):
    h = _Host(tmp_path)
    own = h.put("/srv/awgconf/awg0.conf", CONF)            # не каталог по умолчанию: из настроек
    foreign = h.put("/srv/awgconf/admin0.conf", CONF.replace("DUMMY-P", "DUMMY-ADMIN"))
    put_core_env(h.tmp / "etc-awg-bot", "server", AWG_CORE_AWG_DIR=str(own.parent))
    h.put("/var/lib/awg-core/iface/awg0.json", "{}")
    r = _post(h)
    assert r.returncode == 0, r.stdout + r.stderr
    assert own.read_text(encoding="utf-8") == CONF
    assert foreign.read_text(encoding="utf-8") == CONF.replace("DUMMY-P", "DUMMY-ADMIN")
    assert not [c for c in h.calls() if c.startswith(("ip addr del", "awg set"))], h.calls()


def test_a_directory_out_of_shape_in_the_settings_leaves_every_config_alone(tmp_path):
    h = _Host(tmp_path)
    put_core_env(h.tmp / "etc-awg-bot", "server", AWG_CORE_AWG_DIR="/etc")
    own = h.put("/host/etc/amnezia/amneziawg/awg0.conf", CONF)    # каталог по умолчанию под корнем теста
    h.put("/var/lib/awg-core/iface/awg0.json", "{}")
    r = _post(h)
    assert r.returncode == 0, r.stdout + r.stderr
    assert own.read_text(encoding="utf-8") == CONF
    assert [ln for ln in r.stdout.splitlines() if ln.startswith("WARN") and "не по форме" in ln], r.stdout
