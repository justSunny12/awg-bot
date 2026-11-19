"""gwaddr.py — адрес второго сервера по линку пары — подсказка его шлюзам на гостевом канале.

Второй сервер сменил публичный адрес — его шлюзы стучатся на прежний: линк слота мёртв, а документ с новым адресом
едет только внутри линка. Этот сервер новый адрес видит: вторая сторона сама достучалась по линку пары, и ядро
показывает, откуда пришли её пакеты (адрес пира ядро меняет только по пакетам, прошедшим ключи линка). Такт
`reserve.endpoint` читает пира линка пары (локальное чтение, не запрос в сеть) и, если рукопожатие свежее (правила —
`common/srvaddr.py`), называет адрес шлюзам второй стороны словом `addr{ip}`:

- по смене адреса — всем её шлюзам на гостевом канале;
- первым словом новой сессии шлюза — рядом с `state`;
- повтором раз в `ADDR_REPEAT_S` ± 40 %, пока адрес свежий: слово внутри туннеля закрывает шлюз, перезагрузившийся
  без новой сессии.

Одного свежего наблюдения достаточно: подсказку проверяет шлюз своими ключами, а ждать второго такта — проиграть гонку
с кворумом. Рукопожатие не свежее или пир не прочитан — ни слова. Память — этого объекта: после перезапуска процесса
адрес просто назовётся заново.
"""
from __future__ import annotations

import threading
from typing import Callable

from awgbot.agent.reserve.session.model import ADDR_REPEAT_S
from awgbot.common import srvaddr
from awgbot.proto.types import Addr4

JITTER = 0.4


class Hints:
    def __init__(self, mono: Callable[[], float], jitter: Callable[[float, float], float]) -> None:
        self._mono = mono
        self._jitter = jitter
        self._lock = threading.Lock()
        self._addr: Addr4 | None = None
        self._sent: Addr4 | None = None
        self._repeat_due = 0.0

    def addr(self) -> Addr4 | None:
        """Свежий адрес второй стороны по последнему чтению; не вижу — `None`."""
        with self._lock:
            return self._addr

    def reset(self) -> None:
        """Пары больше нет: её адрес и сказанное о нём — прочь."""
        with self._lock:
            self._addr, self._sent, self._repeat_due = None, None, 0.0

    def tick(self, endpoint: str, handshake: int | None, now: float) -> Addr4 | None:
        """Наблюдение такта: адрес, который пора сказать всем её шлюзам на связи (смена или срок повтора); нечего —
        `None`."""
        host = srvaddr.fresh_host(endpoint, handshake, now)
        mono = self._mono()
        with self._lock:
            self._addr = Addr4(host) if host else None
            if not host or (host == self._sent and mono < self._repeat_due):
                return None
            self._sent, self._repeat_due = Addr4(host), mono + self._jitter(ADDR_REPEAT_S, JITTER)
            return Addr4(host)


__all__ = ["Hints", "JITTER"]
