"""Keepalive стороны сервера AWG на линках слотов: шаблон конфига в
install/routing-link-setup.sh.

Шлюзу нужен взгляд на сервер за секунды, поэтому сторона сервера
в `[Peer]` несёт `PersistentKeepalive` тем же диапазоном, что у пользователей
(`client_config.keepalive_seconds`). Скрипт линка гоняется целиком под sh с
подставными awg/ip/systemctl (как в соседних тестах скрипта линка).

Цена ошибки: строки нет — шлюз узнаёт о падении сервера минутами позже;
строка не в `[Peer]` — awg-quick отвергает
конфиг и линк не поднимается после рестарта; кривой диапазон из настроек в
конфиге — то же.
"""
from __future__ import annotations

import pytest

from tests5.scripts.links.test_link_script_join import _Vps

pytestmark = pytest.mark.unit


def _peer_section(text: str) -> list[str]:
    lines = text.splitlines()
    i = lines.index("[Peer]")
    return [ln for ln in lines[i + 1:] if ln.strip() and not ln.startswith("#")]


# ── шаблон: новый линк ───────────────────────────────────────────────────────

@pytest.mark.parametrize("mode, env", [("--apply", {}), ("--join-stage", {"JOIN_ID": "0123456789abcdef"})])
def test_a_new_link_conf_of_the_server_side_keeps_alive_with_the_given_range(tmp_path, mode, env):
    vps = _Vps(tmp_path, live=False)
    r = vps.run(mode, LINK_KEEPALIVE="20-40", **env)
    assert r.returncode == 0, r.stdout + r.stderr
    peer = _peer_section(vps.conf.read_text(encoding="utf-8"))
    assert "PersistentKeepalive = 20-40" in peer, f"в [Peer] стороны сервера нет keepalive: {peer}"
    assert sum(ln.startswith("PersistentKeepalive") for ln in vps.conf.read_text(encoding="utf-8").splitlines()) == 1


@pytest.mark.parametrize("value", ["", "много"], ids=["none", "broken"])
def test_without_a_range_or_with_a_broken_one_the_server_side_takes_the_default(tmp_path, value):
    vps = _Vps(tmp_path, live=False)
    r = vps.run("--apply", LINK_KEEPALIVE=value)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "PersistentKeepalive = 25-35" in _peer_section(vps.conf.read_text(encoding="utf-8"))
