"""Обработчик подставного `systemctl` для тестов адаптера. Грузится в процессе подставной
программы — только стандартная библиотека: модуль теста тянет pytest и обвязку, а их импорт под
нагрузкой дольше сжатого срока программы."""
from __future__ import annotations

import os
from typing import Any


def restart_breaks_the_mark(args: list[str], stdin: bytes, state: Any) -> tuple[str, str, int]:
    """`systemctl restart`, который отказывает, а отметку выключенного юнита подменяет каталогом: её уборка
    отказывает тоже."""
    del args, stdin
    os.remove(state)
    os.mkdir(state)
    return "", "Failed to restart unit\n", 1
