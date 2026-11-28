"""serves.py — исполнения портов: почтальон очереди событий (`notify.eventq.Mailer`) над ящиком и
свой порт `Egress` сервера.

Письмо по событию пробуется, только когда есть смысл слать: у установки с интерфейсом — включены
аварии на e-mail и ящик настроен (`fallback_on`); у шлюза без бота (`nobot`) письмо — основной канал,
переключателя он не спрашивает, но ящик нужен и там («ящик не настроен» — строкой журнала раз на
событие); и в любом случае — прямой выход наружу есть (`Egress.ready`, у шлюза — живая проба). Не
ушло — `False`: очередь снимает отметку письма и попробует по следующему поводу.
"""
from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from typing import Final

from awgbot.agent.kernel.wiring import Bind
from awgbot.agent.notify.mail._words import Words
from awgbot.agent.notify.mail.api import Api
from awgbot.agent.notify.mail.needs import Egress
from awgbot.agent.notify.mail.model import Body, Subject
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.mail")

TOLD_MAX: Final = 256                   # событий, о которых «ящик не настроен» уже сказано


class Always:
    """`Egress` сервера: прямой выход наружу есть всегда — письмо пробуется."""

    def ready(self) -> bool:
        return True


class Mailer:
    """`notify.eventq.Mailer` над договором ящика; `egress` — место своего порта модуля, `words` —
    поставщик слов писем (тот же, что у сборки модуля)."""

    def __init__(self, api: Api, egress: Bind[Egress], words: Words) -> None:
        self._api: Final = api
        self._egress: Final = egress
        self._words: Final = words
        self._lock: Final = threading.Lock()
        self._told: OrderedDict[tuple[str, str], None] = OrderedDict()

    def alert(self, text: str, queued_at: str, nobot: bool) -> bool:
        if not nobot and not self._api.fallback_on():
            return False
        if self._api.box() is None:
            if nobot:
                self._no_box(text, queued_at)
            return False
        if not self._egress.get().ready():
            return False                                 # выхода наружу нет — следующим поводом
        try:
            return self._api.send("alert", Subject(self._words.alert_subject(nobot)[:200]),
                                  Body(self._words.alert_body(text, queued_at)), [])
        except ApiError as e:
            log.warning("письмо по событию не ушло: %s", e.data.get("check") or e.name)
            return False

    def _no_box(self, text: str, queued_at: str) -> None:
        key = (text, queued_at)
        with self._lock:
            if key in self._told:
                return
            self._told[key] = None
            while len(self._told) > TOLD_MAX:
                self._told.popitem(last=False)
        log.warning("ящик не настроен — событие ждёт в очереди")


__all__ = ["Always", "Mailer"]
