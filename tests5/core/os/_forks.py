"""Обработчик подставной программы с дочерним процессом: программа заводит потомка в своей группе, называет его
номер в файле `state["pid"]` и висит, не выходя (её обязаны снять по сроку вместе с потомком). Грузится в процессе
подставной программы — только стандартная библиотека."""
from __future__ import annotations

import os
import time
from typing import Any

HANG_S = 120.0                          # дольше любого сжатого срока: снимают её, а не она выходит


def fork_and_hang(args: list[str], stdin: bytes, state: Any) -> tuple[str, str, int]:
    del args, stdin
    child = os.fork()
    if child == 0:                      # потомок: держит унаследованные потоки вывода и спит
        time.sleep(HANG_S)
        os._exit(0)
    with open(state["pid"] + ".tmp", "w", encoding="ascii") as f:
        f.write(str(child))
    os.replace(state["pid"] + ".tmp", state["pid"])
    time.sleep(HANG_S)
    return "", "", 0
