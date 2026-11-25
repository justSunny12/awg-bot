"""routes.py — таблица слов кворума стороны сервера: тип слова → обработчики в порядке регистрации, до первого «взял».

Таблиц две: слова канала пары (`on` / `pair`) и слова своих шлюзов (`on_gw` / `gw`; обработчику первым аргументом —
слот). Сторона лидера называет свои обработчики при сборке, сторона кандидата — свои в той же таблице, в любой момент:
перечень лежит под замком, раздача идёт по его снимку, а обработчики зовутся вне замка (обработчик вправе
регистрировать другие). Слово, которое не взял никто, — строка журнала с видом слова; тела слова в строке нет.
Исключение обработчика уходит вызывающему как есть: следующим обработчикам слово не идёт.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Final, TypeVar

from awgbot.agent.reserve.quorum.serve_model import GwTake, PairTake

log = logging.getLogger("awgbot.agent.reserve")

W = TypeVar("W")


def _kind(word: object) -> str:
    return str(getattr(type(word), "KIND", type(word).__name__))


class Routes:
    def __init__(self) -> None:
        self._lock: Final = threading.Lock()             # только перечни: обработчики зовутся вне замка
        self._pair: Final[dict[type, list[PairTake]]] = {}
        self._gw: Final[dict[type, list[GwTake]]] = {}

    def on(self, kind: type[W], take: Callable[[W], bool]) -> None:
        """Обработчик слова канала пары типа `kind`; встаёт за названными раньше."""
        with self._lock:
            self._pair.setdefault(kind, []).append(take)

    def on_gw(self, kind: type[W], take: Callable[[int, W], bool]) -> None:
        """Обработчик слова своего шлюза типа `kind` (первым аргументом — слот)."""
        with self._lock:
            self._gw.setdefault(kind, []).append(take)

    def pair(self, word: object) -> bool:
        """Слово канала пары — обработчикам его типа до первого «взял»; ответ — взял ли кто-нибудь."""
        with self._lock:
            takes = tuple(self._pair.get(type(word), ()))
        for take in takes:
            if take(word):
                return True
        log.warning("%s kind=%s", "qword_unrouted", _kind(word))
        return False

    def gw(self, slot: int, word: object) -> bool:
        """Слово шлюза `slot` — обработчикам его типа до первого «взял»; ответ — взял ли кто-нибудь."""
        with self._lock:
            takes = tuple(self._gw.get(type(word), ()))
        for take in takes:
            if take(slot, word):
                return True
        log.warning("%s slot=%s kind=%s", "gwword_unrouted", slot, _kind(word))
        return False


__all__ = ["Routes"]
