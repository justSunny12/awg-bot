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

# сторож сети — общий с процессами ролей стенда экранов (`tests5/kit/netguard.py`); журнал попыток
# по прежнему имени читают фикстуры каталогов (`roles`, `bot/screens`) и тест сессии Telegram
from tests5.kit import netguard  # noqa: E402 — окружение задаётся раньше любого импорта кода

netguard.install()
_attempts = netguard.attempts


@pytest.fixture(autouse=True)
def _network_closed():
    """Попытка выйти в сеть — провал теста, даже если код поймал отказ и пошёл дальше."""
    netguard.take()
    yield
    tried = netguard.take()
    assert not tried, "тест пытался выйти в сеть: " + "; ".join(tried)


@pytest.fixture(autouse=True)
def _sh_scripts_via_interpreter(monkeypatch):
    """Скрипты поставки, извлечённые тестом в файл (`*.sh`), на macOS запускаются через `sh <файл>`:
    прямой запуск каждого нового файла проходит проверку первого запуска (`tests5.kit.shell.via_interpreter`).
    Подмены `subprocess.run` самих тестов это не трогает."""
    import subprocess
    import sys

    from tests5.kit.shell import via_interpreter
    if sys.platform != "darwin":
        return
    real = subprocess.run

    def run(*args, **kw):
        if args:
            args = (via_interpreter(args[0]), *args[1:])
        elif "args" in kw:
            kw["args"] = via_interpreter(kw["args"])
        return real(*args, **kw)
    monkeypatch.setattr(subprocess, "run", run)
