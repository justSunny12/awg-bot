"""Обработчики подставного `systemd-run` установки: что юнит делает с отметкой установщика.

Грузятся в процессе подставной программы, а срок `systemd-run` тесты сжимают (`core_scaled`):
только стандартная библиотека — импорт pytest и обвязки под нагрузкой дольше сжатого срока, и
тест падал бы отказом срока, которого не проверяет."""
from __future__ import annotations

import os

INSTALLER = "/usr/local/bin/awg-bot"
LOCKING = ("__update", "__update_revert", "restore")     # команды установщика, что берут замок установки


def takes_lock(args: list[str], stdin: bytes, state: dict[str, str]) -> tuple[str, str, int]:
    """Обработчик подставного `systemd-run`: установщик в юните первым делом берёт замок
    установки — отметка с живым номером процесса (`state["pid"]`, его `/proc` под корнем).
    Служебные команды без замка (`__update_commit`, `__update_guard`) отметки не пишут."""
    words = [args[i + 1] for i, a in enumerate(args[:-1]) if a.endswith(INSTALLER)]
    if words and words[0] in LOCKING:
        os.makedirs(state["proc"], exist_ok=True)
        tmp = state["mark"] + ".tmp"
        with open(tmp, "w", encoding="ascii") as f:
            f.write(f"{state['pid']}\n")
        os.replace(tmp, state["mark"])
    return "", "", 0


def unreadable_mark(args: list[str], stdin: bytes, state: dict[str, str]) -> tuple[str, str, int]:
    """Юнит поставлен, а на месте отметки — то, что не читается (каталог)."""
    os.makedirs(state["mark"], exist_ok=True)
    return "", "", 0
