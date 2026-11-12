"""Пути и имена прежнего слоя AWG — аргументами и путями, не текстом сценария.

Оболочки у гостя нет: файлы пишутся и читаются кодом, программы зоны
исполнитель запускает списком аргументов. Проверяется на временном каталоге
настоящими запусками: путь с `$(…)`, обратными кавычками, кавычкой или «;» в
имени остаётся путём — команда из него не исполняется, файл с таким именем
пишется и читается.

Цена ошибки: путь из настроек (каталог конфигов, имя интерфейса, путь PSK),
подставленный в текст сценария даже в двойных кавычках, — подстановка команды
от root; кавычки от `$(…)` не защищают.
"""
from __future__ import annotations

import base64
import os

import pytest

from awgbot.common import config
from awgbot.infra import awg
from awgbot.infra.awg import iface_zone
from tests.conftest import fake_cmd

pytestmark = pytest.mark.unit

# имя файла — без «/»: команды в нём относительные и сработали бы в текущем каталоге теста
NASTY = ['x$(touch pwn)y', 'x`touch pwn`y', 'x";touch pwn;"y', "x';touch pwn;'y", "x $(touch pwn) y"]


@pytest.fixture
def here(tmp_path, monkeypatch):
    """Текущий каталог — временный: исполнившаяся команда `touch pwn` оставила бы след в нём."""
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _pwned(here) -> bool:
    return (here / "pwn").exists()


@pytest.mark.parametrize("name", NASTY)
def test_write_file_keeps_a_nasty_path_a_path(here, name):
    path = here / f"{name}.conf"
    awg.write_file(str(path), "[Interface]\n")
    assert not _pwned(here), f"путь {name!r} исполнился командой"
    assert path.read_text(encoding="utf-8") == "[Interface]\n", "файл с таким именем не записан"


@pytest.mark.parametrize("name", NASTY)
def test_the_zone_executor_passes_values_as_arguments(here, monkeypatch, name):
    """Исполнитель зоны: значение доходит до программы аргументом как есть —
    байт в байт, без разбора оболочкой (оболочки среди программ зоны нет)."""
    from awgbot.infra import zonexec
    bin_dir = here / "bin"; bin_dir.mkdir()
    fake_cmd(bin_dir / "ip", 'printf "%s" "$3"\n')
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setattr(config, "GUEST", True)
    out = zonexec.run(["ip", "link", "show", name], timeout=10).stdout.decode()
    assert out == name and not _pwned(here), out
    assert "sh" not in zonexec.PROGRAMS and "bash" not in zonexec.PROGRAMS


@pytest.mark.parametrize("name", NASTY)
def test_guest_server_params_read_files_with_nasty_paths(here, monkeypatch, name):
    """Путь гостя (`iface_zone.read_server_params`) — конфиг и PSK по путям с
    `$(…)`/кавычками: параметры прочитаны, команда не исполнена."""
    conf_dir = here / name
    conf_dir.mkdir()
    priv = base64.b64encode(b"\x01" * 32).decode()
    (conf_dir / "awg0.conf").write_text(f"[Interface]\nPrivateKey = {priv}\nListenPort = 43125\nJc = 4\n",
                                        encoding="utf-8")
    psk = conf_dir / f"psk{name}.key"
    psk.write_text("DUMMYPSK=\n", encoding="utf-8")
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(config, "AWG_INTERFACE", "awg0")
    monkeypatch.setattr(config, "AWG_DIR", str(conf_dir))
    monkeypatch.setattr(config, "CONF_PATH", str(conf_dir / "awg0.conf"))
    monkeypatch.setattr(config, "PSK_PATH", str(psk))
    monkeypatch.setattr(awg, "pubkey_of", lambda p: "DUMMY-PUB")
    awg.invalidate_server_params()
    try:
        got = iface_zone.read_server_params(True)
    finally:
        awg.invalidate_server_params()
    assert not _pwned(here), f"путь {name!r} исполнился командой"
    assert (got["listen_port"], got["psk"], got["obfuscation"]["Jc"]) == (43125, "DUMMYPSK=", "4"), got


@pytest.mark.parametrize("name", NASTY)
def test_apply_config_with_a_nasty_conf_dir(here, monkeypatch, name):
    """`apply_config`: каталог конфигов и путь конфига — аргументами; временный
    файл — в каталоге конфигов и убран; `awg syncconf` получает имя интерфейса
    и этот файл."""
    conf_dir = here / name
    conf_dir.mkdir()
    (conf_dir / "awg0.conf").write_text("[Interface]\nListenPort = 1\n", encoding="utf-8")
    bin_dir = here / "bin"; bin_dir.mkdir()
    log = here / "calls.log"
    fake_cmd(bin_dir / "awg-quick", '[ "$1" = strip ] && cat "$2"\n')
    fake_cmd(bin_dir / "awg", f'printf "%s|%s|%s\\n" "$1" "$2" "$(cat "$3")" >> "{log}"\n')
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(config, "AWG_INTERFACE", "awg0")
    monkeypatch.setattr(config, "AWG_DIR", str(conf_dir))
    monkeypatch.setattr(config, "CONF_PATH", str(conf_dir / "awg0.conf"))
    awg.apply_config()
    assert not _pwned(here), f"путь {name!r} исполнился командой"
    assert log.read_text(encoding="utf-8") == "syncconf|awg0|[Interface]\nListenPort = 1\n", log.read_text()
    assert [p.name for p in conf_dir.iterdir()] == ["awg0.conf"], "временный файл с ключом остался"
