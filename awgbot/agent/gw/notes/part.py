"""part.py — часть канала `gw.notes`: уведомления администратору шлюза едут серверу (только шлюз).

Часть — подписчик очереди событий шлюза с именем `server`. Ждущие строки администратору (`notify.eventq.forward`:
по порядку номеров, без сводки и без правила «диалог открыт») уходят серверу словами `note` — только в обычной
сессии (её открытие часть видит по `opened`, сессия сопряжения его не зовёт), по порядку, не больше `WINDOW` без
ответа. Сервер отвечает каждому `note_ack` с эхом ключа (`n`, `at`):
- `ok` — исход строки `delivered` от подписчика `server` (`notify.eventq.ack`): строка подтверждена, действие «после
  доставки» владельца исполнено в той же транзакции;
- `form` — `failed_other`: строка снята, исполнено действие «не доставить»; очередь идёт дальше;
- `full` (и отказ с незнакомой причиной) — строка ждёт, новых слов дальше не шлётся; ушедшие раньше ответа сервер
  может принять вперёд неё (порядок у сервера не гарантирован); повтор с неё — на ближайшем `ok`, в новой сессии
  или через `HOLD_S` со сдвигом.
Сервер отвечает на каждое разобранное слово и в порядке прихода: ответ на слово, ушедшее позже, при неотвеченном
раннем значит, что раннее сервер отбросил по форме провода, — раннее снимается `failed_other` со строкой журнала
(иначе оно держало бы окно до новой сессии). Отсюда условие на формы: ответ `note_ack`, который шлюз отбросил бы
по форме провода (формы разошлись бы у выпусков одной линии), оборачивается неверным исходом — строку, которую сервер
записал, шлюз снял бы как отброшенную; формы ответа в пределах линии не меняются.
Записанное в сокет слово доставкой не считается. Ответ, чей ключ не совпал с ушедшим в этой сессии словом, ничего не
подтверждает; исход строке называется один раз. Новая сессия — всё неподтверждённое заново с начала (сервер узнаёт
ключ и второй строки не кладёт): так переживаются обрыв между приёмом сервера и ответом и перезапуск агента. Строка,
чьё слово не собралось (поля не по форме провода), — `failed_other` со строкой журнала: в слово она не уложится
никогда. Своей базы нет: что ушло и ждёт ответа — память процесса.

Побудка: открытие сессии и ответ сервера — отправка сразу (поток сессии и обработчик её слов); новые строки очереди
ждёт свой поток `gw-notes` (`forward` с номером последней виденной, не дольше `WAIT_S`; ближе срок повтора после
`full` — до него), заводится первым открытием сессии и живёт до остановки процесса (`Halt` будит ожидание). Ход
потока отправляет, только если пришли строки или вышел срок повтора: в покое — одно чтение очереди на ход.
"""
from __future__ import annotations

import random
import threading
import time
from typing import Callable, Final, Mapping

from awgbot.agent.gw.channel import api as channel_api, needs as channel_needs
from awgbot.agent.gw.channel.model import Server
from awgbot.agent.gw.notes.model import NAME
from awgbot.agent.gw.notes.pump import Pump
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.wiring import Halt
from awgbot.agent.notify.eventq import api as eventq_api
from awgbot.agent.wire.gwchan.kinds import Body, HelloPart, Json, Kind
from awgbot.proto.types import Port


class Part:
    """Исполнение порта `gw.channel.Part`. `monotonic` — часы срока повтора после «полно», `jitter(a, b)` — его
    сдвиг в секундах (тестам — свои)."""

    def __init__(self, *, eventq: eventq_api.Api, channel: channel_api.Api, clock: Clock, halt: Halt,
                 monotonic: Callable[[], float] = time.monotonic,
                 jitter: Callable[[float, float], float] = random.uniform) -> None:
        self._pump: Final = Pump(eventq=eventq, channel=channel, clock=clock, monotonic=monotonic, jitter=jitter)
        self._halt: Final = halt
        self._lock: Final = threading.Lock()
        self._thread: threading.Thread | None = None

    def name(self) -> str:
        return NAME

    def hello(self) -> Mapping[HelloPart, Json]:
        return {}

    def words(self) -> Mapping[Kind, channel_needs.Handler]:
        return {"note_ack": self._pump.answer}

    def opened(self, server: Server) -> None:
        with self._lock:
            if self._thread is None and not self._halt.is_set():
                self._thread = threading.Thread(target=self._pump.loop, args=(self._halt,), name="gw-notes",
                                                daemon=True)
                self._thread.start()
        self._pump.opened()

    def closed(self) -> None:
        self._pump.closed()

    def port(self) -> Port | None:
        return None


__all__ = ["Part"]
