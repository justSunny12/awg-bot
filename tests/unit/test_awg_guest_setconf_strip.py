"""Перезапуск клона гостевым экземпляром режет конфиг для `awg setconf` общим срезом.

`restart_server` у гостя собирает файл для setconf тем же срезом расширений
awg-quick, что применение конфига (`quickstrip.strip_quick`), а не своим правилом
(четыре ключа с учётом регистра). На образцах конфигов клона то, что прочтёт
`awg setconf` (строки без пробелов и комментариев, пустые не в счёт), у прежнего
правила и у общего среза одно и то же; отличаются только строки, которых setconf не
принимает (хуки awg-quick, SaveConfig, ключи awg-quick в другом регистре), — общий
срез их снимает. Нечитаемый конфиг — setconf прежним путём на сам конфиг.

Цена ошибки: перезапуск клона с хуком или SaveConfig в конфиге основы — setconf
отвергает файл, клон остаётся опущенным, пользователи на резерве без VPN.
"""
from __future__ import annotations

import re

import pytest

from awgbot.common import config
from awgbot.infra import awg
from awgbot.infra.awg.quickstrip import strip_quick
from tests.zonekit import ZoneRuns

pytestmark = pytest.mark.unit

BASE = ("[Interface]\nAddress = 10.8.1.1/24\nListenPort = 45877\nPrivateKey = DUMMY-priv\nMTU = 1376\n"
        "DNS = 10.8.1.1\nTable = off\nJc = 4\nJmin = 40\nJmax = 70\nS1 = 52\nS2 = 110\nH1 = 1-100\nH2 = 200-300\n"
        "H3 = 400-500\nH4 = 600-700\nI1 = <b 0xDUMMY>\n\n"
        "# DUMMY пользователь\n[Peer]\nPublicKey = DUMMY-pub-1\nPresharedKey = DUMMY-psk\nAllowedIPs = 10.8.1.2/32\n\n"
        "[Peer]\nPublicKey = DUMMY-pub-2\nAllowedIPs = 10.8.1.3/32, 10.8.1.4/32\n")
SAMPLES = {
    "plain": BASE,
    "no-final-newline": BASE.rstrip("\n"),
    "indented": BASE.replace("\nListenPort", "\n  ListenPort").replace("Address =", "\tAddress ="),
    "crlf": BASE.replace("\n", "\r\n"),
    "comments": BASE.replace("ListenPort = 45877", "ListenPort = 45877 # порт"),
    "tight": BASE.replace(" = ", "="),
}
HOOKED = {
    "hooks": BASE.replace("Table = off\n", "Table = off\nPostUp = DUMMY up\nPreDown = DUMMY down\nSaveConfig = false\n"),
    "lowercase": BASE.replace("MTU = 1376", "mtu = 1376").replace("Address =", "address ="),
}
# что `awg setconf` не принимает: ключи awg-quick в любом регистре
NOT_SETCONF = {"address", "mtu", "dns", "table", "preup", "predown", "postup", "postdown", "saveconfig"}


def _former(text: str) -> str:
    """Прежнее правило перезапуска клона: четыре ключа с учётом регистра, в любой секции."""
    kept = [ln for ln in text.splitlines() if not re.match(r"^\s*(Address|MTU|DNS|Table)\s*=", ln)]
    return "\n".join(kept) + "\n"


def _read(text: str) -> list[str]:
    """Что из файла читает `awg setconf`: строка без комментария и без пробельных знаков, пустые — мимо."""
    out = []
    for line in text.split("\n"):
        line = "".join(line.split("#", 1)[0].split())
        if line:
            out.append(line)
    return out


@pytest.mark.parametrize("name", sorted(SAMPLES))
def test_on_clone_configs_setconf_reads_the_same(name):
    text = SAMPLES[name]
    assert _read(strip_quick(text)) == _read(_former(text))


@pytest.mark.parametrize("name", sorted(HOOKED))
def test_the_only_difference_is_lines_setconf_rejects(name):
    text = HOOKED[name]
    new, old = _read(strip_quick(text)), _read(_former(text))
    extra = [ln for ln in old if ln not in new]
    assert extra and [ln for ln in new if ln not in old] == []
    assert all(ln.split("=", 1)[0].lower() in NOT_SETCONF for ln in extra), extra


@pytest.mark.parametrize("name", sorted({**SAMPLES, **HOOKED}))
def test_the_guest_restart_writes_the_common_strip(monkeypatch, tmp_path, name):
    conf = tmp_path / "awg0.conf"
    conf.write_bytes(({**SAMPLES, **HOOKED}[name]).encode("utf-8"))
    monkeypatch.setattr(config, "AWG_INTERFACE", "awg0")
    monkeypatch.setattr(config, "AWG_DIR", str(tmp_path))
    monkeypatch.setattr(config, "CONF_PATH", str(conf))
    zone = ZoneRuns(monkeypatch)
    awg.restart_server()
    setconf = tmp_path / "awg0.setconf"
    with open(conf, encoding="utf-8") as f:                 # тем же чтением, что перезапуск
        assert setconf.read_text(encoding="utf-8") == strip_quick(f.read())
    assert [a[:2] for a in zone.argv()] == [("ip", "link"), ("awg", "setconf"), ("ip", "link")]
    assert zone.argv()[1][3] == str(setconf)


def test_an_unreadable_conf_still_goes_to_setconf_itself(monkeypatch, tmp_path):
    conf = tmp_path / "awg0.conf"
    monkeypatch.setattr(config, "AWG_INTERFACE", "awg0")
    monkeypatch.setattr(config, "AWG_DIR", str(tmp_path))
    monkeypatch.setattr(config, "CONF_PATH", str(conf))
    zone = ZoneRuns(monkeypatch)
    awg.restart_server()
    assert zone.argv()[1] == ("awg", "setconf", "awg0", str(conf))
