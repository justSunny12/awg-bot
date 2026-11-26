"""own_gw.py — канал конфигурации своих шлюзов словам кворума о клоне: исполнитель шва `qback_needs.OwnGw` над
службой слотов.

Исключений наружу нет никогда: шов зовёт сторона кандидата своей линии посреди цикла шагов машины, и исключение
оборвало бы цикл до сверки. Отказ службы слотов (слота нет, слово не по форме) — «не на связи»: молча `False`, круг
машины повторит. Любой другой сбой — тоже `False` и строка журнала кодом `owngw_failed` (операция, слот, код отказа
либо имя типа; тела слова в строке нет) раз на эпизод: эпизод у каждой пары «операция, слот» свой, закрывает его
её следующий успех — сбой одного слота при удаче другого даёт одну строку, а не строку каждым кругом. Отказ службы
эпизода не открывает и не закрывает.

Служба слотов читает базу: из транзакции шов не зовётся, сам транзакций не открывает. Замок один, малый и листовой —
отметки эпизодов; служба зовётся вне его.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Final, cast

from awgbot.agent.reserve.quorum.probe_peers import err
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import SlotId
from awgbot.agent.wire.gwchan.kinds import Json, Kind
from awgbot.agent.wire.pair.guest import GwWord
from awgbot.agent.wire.quorum import words
from awgbot.agent.wire.quorum.words import QWord
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.reserve")

# код строки журнала — первым аргументом записи
LOG_FAILED: Final = "owngw_failed"


class SlotsGw:
    def __init__(self, slots: slots_api.Api) -> None:
        self._slots: Final = slots
        self._lock: Final = threading.Lock()             # только отметки эпизодов: службы под замком нет
        self._told: Final[set[tuple[str, int]]] = set()  # пары «операция, слот», чей сбой уже назван

    def alive(self, slot: int) -> bool:
        return self._call("alive", slot, lambda: bool(self._slots.channel_alive(SlotId(slot))))

    def say(self, slot: int, word: GwWord) -> bool:
        def send() -> bool:
            # сюда приходят только слова кворума (`qtake`, `qask`); иное упало бы на кодировании — та же строка
            # `owngw_failed`
            kind = cast(Kind, str(getattr(word, "KIND")))
            body = cast("dict[str, Json]", words.encode(cast(QWord, word)))
            return bool(self._slots.say(SlotId(slot), kind, body))
        return self._call("say", slot, send)

    def _call(self, op: str, slot: int, do: Callable[[], bool]) -> bool:
        try:
            got = do()
        except ApiError:
            return False                                 # слота нет либо слово не по форме: шлюз «не на связи»
        except Exception as e:                           # noqa: BLE001 — цикл шагов стороны сбой шва не обрывает
            with self._lock:
                first = (op, slot) not in self._told
                self._told.add((op, slot))
            if first:
                log.warning("%s op=%s slot=%s err=%s", LOG_FAILED, op, slot, err(e))
            return False
        with self._lock:
            self._told.discard((op, slot))
        return got


__all__ = ["LOG_FAILED", "SlotsGw"]
