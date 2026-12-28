"""Функции, которые процесс роли исполняет по слову `test_role_remote.py` (`run "<этот модуль>:имя"`).

Отдельно от теста: роль импортирует модуль функции заново в каждом процессе, а модуль теста тянет за собой весь бот —
секунды импорта на каждый вызов первого раза.
"""
from __future__ import annotations

import logging
from typing import Any

from tests5.bot.screens.kit import proc_role

_held: list[Any] = []                # слушатели линка процесса роли: живут, пока жив процесс


def listen(addr: str, port: int) -> None:
    _held.append(proc_role.current().links.listen(addr, port))


def info(text: str) -> None:
    logging.getLogger("tests5.role").info(text)
