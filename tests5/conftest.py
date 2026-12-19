"""Общая обстановка тестов `tests5/`: ключ подписи выпусков недоступен, сеть закрыта.

Сеть. Тест, дошедший до соединения наружу, на машине без сети ждёт таймаута, а с сетью — зависит от
чужой стороны; поэтому соединение по IPv4/IPv6 куда-либо, кроме петли, — немедленный `OSError` и
провал теста (`tests5/kit/netguard.py`). Unix-сокеты и петля открыты (служба хоста и сокет агента в
тестах — локальные).
"""
from __future__ import annotations

import os

import pytest

os.environ["AWG_RELEASE_NO_KEYCHAIN"] = "1"
os.environ.setdefault("AWG_BUILD_UNSIGNED", "1")

# сторож сети — общий с процессами ролей стенда экранов (`tests5/kit/netguard.py`)
from tests5.kit import netguard  # noqa: E402 — окружение задаётся раньше любого импорта кода

netguard.install()


@pytest.fixture(autouse=True)
def _network_closed():
    """Попытка выйти в сеть — провал теста, даже если код поймал отказ и пошёл дальше."""
    netguard.take()
    yield
    tried = netguard.take()
    assert not tried, "тест пытался выйти в сеть: " + "; ".join(tried)


def _mac_tools():
    """macOS: bash 5, flock, dash и GNU tar из brew — как на хостах поставки (`tests5.kit.shell.MacTools`, `SH`). Нет —
    прогон останавливается с подсказкой: на bash 3.2 и без flock тесты проверяли бы не то, что поедет на хост, а
    системный dash изредка падает сам (`tests5.kit.shell`, шапка раздела macOS)."""
    import atexit
    import sys

    from tests5.kit import shell
    from tests5.kit.shell import MacTools, brew_tool
    if sys.platform != "darwin":
        return None
    bash, flock = brew_tool("bash"), brew_tool("flock")
    if not (bash and flock and brew_tool("dash") and brew_tool("gtar")):
        pytest.exit("на macOS тестам нужны bash 5, flock, dash и GNU tar из brew: brew install bash flock dash-shell gnu-tar",
                    returncode=4)
    tools = MacTools(bash, flock)
    atexit.register(tools.close)
    shell.MAC = tools
    os.environ["PATH"] = tools.path(os.environ.get("PATH", "/usr/bin:/bin"))
    return tools


MAC = _mac_tools()


@pytest.fixture(autouse=True)
def _mac_launches(monkeypatch):
    """Запуски bash тестом на macOS — bash 5 и flock из brew (правило — `tests5.kit.shell.MacTools`).
    Окружение без PATH наследует уже правленый PATH процесса."""
    import subprocess
    if MAC is None:
        return
    real = subprocess.Popen

    class Popen(real):
        def __init__(self, args, *a, **kw):
            args, bash = MAC.argv(args)
            env = kw.get("env")
            if bash and env is not None and "PATH" in env:
                kw["env"] = {**env, "PATH": MAC.path(env["PATH"])}
            super().__init__(args, *a, **kw)
    monkeypatch.setattr(subprocess, "Popen", Popen)
