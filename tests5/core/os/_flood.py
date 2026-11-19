"""Обработчик подставной программы, которая пишет без конца: вывод больше предела службы хоста,
затем молчит, не выходя (её обязаны снять). Грузится в процессе подставной программы — только
стандартная библиотека."""
from __future__ import annotations

import sys
import time
from typing import Any

FLOOD = 2 << 20                         # байт вывода — с запасом над пределом, который ставит тест


def flood(args: list[str], stdin: bytes, state: Any) -> tuple[str, str, int]:
    del args, stdin, state
    sys.stdout.write("x" * FLOOD)
    sys.stdout.flush()
    time.sleep(300)
    return "", "", 0
