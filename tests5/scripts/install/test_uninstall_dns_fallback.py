"""Снятие обвязки сервера мимо её скрипта (копии нет или она отказала): таблица перехвата DNS
`inet awg_bot_dns` и dummy резолвера `awgdns0` снимаются так же, как прочие таблицы продукта, — и в
`awg-bot uninstall`, и в сносе установщиком; с dummy уходит и конфиг dnsmasq обвязки, который слушает его
адрес. Скрипт отработал — в `uninstall` их судьбу решил он (dummy, чей адрес вшит в конфиги пользователей,
он оставляет), запасной шаг их не трогает; снос установщиком стирает и конфиги пользователей — dummy и конфиг
dnsmasq при нём уходят без условия.

Цена ошибки: перехват :53 пользователей вёл бы на адрес, где резолвера уже нет, — интерфейсы с
пользователями по замыслу остаются, а DNS у них пропадает; конфиг dnsmasq, слушающий снятый адрес, не дал бы
dnsmasq встать на перезапуске — с ним лёг бы и чужой DNS хоста.
"""
from __future__ import annotations

import pytest

from tests5.scripts._parts import _Host, _wipe
from tests5.scripts.install.test_uninstall_units import UNIT_DIR, _post

pytestmark = pytest.mark.unit

SCRIPT = "/usr/local/sbin/routing-host-setup.sh"
# адрес перехвата лежит в каталоге своего экземпляра — он уходит с экземпляром целиком
FALLBACK = ("nft delete table inet awg_bot_dns", "ip link del awgdns0")


@pytest.mark.parametrize("script", [None, "exit 1\n"], ids=["no-script", "script-fails"])
def test_uninstall_without_the_script_takes_the_dns_interception_down(tmp_path, script):
    h = _Host(tmp_path)
    h.put(UNIT_DIR + "awg-bot-routing.service", "[Unit]\n")
    if script is not None:
        h.put(SCRIPT, script, exe=True)
    r = _post(h, "server", yes=True)
    assert r.returncode == 0, r.stdout + r.stderr
    for call in FALLBACK:
        assert call in h.calls(), h.calls()


def test_uninstall_leaves_them_to_the_script_that_did_its_job(tmp_path):
    h = _Host(tmp_path)
    h.put(UNIT_DIR + "awg-bot-routing.service", "[Unit]\n")
    h.put(SCRIPT, "exit 0\n", exe=True)
    r = _post(h, "server", yes=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not [c for c in h.calls() if c in FALLBACK], h.calls()


def test_uninstall_refused_by_the_human_takes_nothing(tmp_path):
    h = _Host(tmp_path)
    h.put(UNIT_DIR + "awg-bot-routing.service", "[Unit]\n")
    _post(h, "server", yes=False)
    assert not [c for c in h.calls() if c in FALLBACK], h.calls()


@pytest.mark.parametrize("script", [None, "exit 1\n"], ids=["no-script", "script-fails"])
def test_the_wiping_installer_without_the_script_takes_them_down_too(tmp_path, script):
    h = _Host(tmp_path)
    if script is not None:
        h.put(SCRIPT, script, exe=True)
    r = _wipe(h)
    assert r.returncode == 0, r.stdout + r.stderr
    for call in FALLBACK:
        assert call in h.calls(), h.calls()


def test_the_wiping_installer_takes_the_dummy_down_even_after_the_script_did_its_job(tmp_path):
    """Отработавший скрипт оставляет dummy и конфиг dnsmasq при нём, когда адреса DNS конфигов не узнать, —
    а конфиги пользователей снос стирает следом: dummy остался бы на хосте насовсем. Перехват — дело скрипта."""
    h = _Host(tmp_path)
    h.put(SCRIPT, "exit 0\n", exe=True)
    r = _wipe(h)
    assert r.returncode == 0, r.stdout + r.stderr
    calls = h.calls()
    assert "ip link del awgdns0" in calls, calls
    assert "nft delete table inet awg_bot_dns" not in calls, calls
