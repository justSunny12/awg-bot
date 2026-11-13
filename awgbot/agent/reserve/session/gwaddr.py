"""
gwaddr.py — часть пакета reserve (см. __init__): адрес второго сервера по линку пары —
подсказка его шлюзам.

Второй сервер сменил публичный адрес — его шлюзы стучатся на прежний: линк слота мёртв, а
документ с новым адресом едет только внутри линка. Этот сервер новый адрес видит: вторая
сторона сама достучалась по линку пары, и ядро показывает, откуда пришли её пакеты
(адрес пира ядро меняет только по пакетам, прошедшим ключи линка). Такт гостевого канала
читает пира линка пары раз в `READ_S` ± 40 % (локальное чтение службы хоста, не запрос в
сеть) и, если рукопожатие свежее, называет адрес шлюзам второй стороны словом `addr{ip}`:

- по смене адреса — всем её шлюзам на гостевом канале, знающим слово (возможность `addr1`);
- первым словом новой сессии шлюза — рядом с `state`;
- повтором раз в `REPEAT_S` ± 40 %, пока адрес свежий: слово внутри туннеля закрывает шлюз,
  перезагрузившийся без новой сессии.

Одного свежего наблюдения достаточно: подсказку проверяет шлюз своими ключами, а ждать
второго такта — проиграть гонку с кворумом. Нужен ли шлюзу адрес, этот сервер не судит:
решает шлюз по свежести своего линка. Рукопожатие не свежее или пир не прочитан — ни слова.

Память — этого объекта (последний прочитанный и последний разосланный адрес, сроки): после
перезапуска процесса адрес просто назовётся заново.
"""
from __future__ import annotations

import logging
import time
from typing import Callable, Final, Iterable

from awgbot.common import backoff
from awgbot.common import srvaddr as rule

log = logging.getLogger("awgbot.services")

READ_S: Final = 15                # как часто читать пира линка пары
REPEAT_S: Final = 600             # повтор подсказки, пока адрес свежий

Peer = tuple[str, int | None, int]            # (адрес:порт, рукопожатие, rx) пира линка пары со слов ядра


class Hints:
    """Адрес второй стороны по линку пары и что из него уже сказано её шлюзам."""

    def __init__(self, *, wall: Callable[[], float] = time.time, mono: Callable[[], float] = time.monotonic,
                 jitter: Callable[[float], float] = backoff.jitter) -> None:
        self._wall: Final = wall
        self._mono: Final = mono
        self._jitter: Final = jitter
        self.addr = ""                           # свежий адрес второй стороны по последнему чтению; пусто — не вижу
        self._sent = ""
        self._read_due: float | None = None
        self._repeat_due = 0.0

    def reset(self) -> None:
        """Пары больше нет: её адрес и сказанное о нём — прочь."""
        self.addr, self._sent, self._read_due, self._repeat_due = "", "", None, 0.0

    def tick(self, read: Callable[[], Peer | None], slots: Iterable[int]) -> list[tuple[object, ...]]:
        """Такт гостевого канала: прочитать пира, когда пора; слова `addr` шлюзам `slots` (на связи
        и знают слово) — по смене свежего адреса и по сроку повтора."""
        now = self._mono()
        if self._read_due is not None and now < self._read_due:
            return []
        self._read_due = now + self._jitter(READ_S)
        peer = read()
        self.addr = "" if peer is None else rule.fresh_host(peer[0], peer[1], self._wall())
        if not self.addr or (self.addr == self._sent and now < self._repeat_due):
            return []
        if self.addr != self._sent:
            log.info("резерв: адрес второго сервера по линку пары — %s: подсказка его шлюзам", self.addr)
        self._sent, self._repeat_due = self.addr, now + self._jitter(REPEAT_S)
        return [("gw", int(s), "addr", {"ip": self.addr}) for s in slots]

    def first(self, slot: int, caps: Iterable[object]) -> list[tuple[object, ...]]:
        """Первое слово новой сессии шлюза: свежий адрес, если он есть и шлюз знает слово."""
        if not self.addr or rule.CAP not in caps:
            return []
        return [("gw", int(slot), "addr", {"ip": self.addr})]
