"""_unit.py — юнит части бота глазами адаптера: включён ли он на автозагрузку, и журнал неудач повтора итога.

Повтор итога положенного токена идёт каждым приветом бота и каждым тактом, пока итог не однозначен: строка журнала о
неудаче — раз на череду неудач одного вида с той же причиной (новая причина — новая строка), однозначный ответ
череду кончает.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.channels.telegram._host import Host, Refused, Unsure

log = logging.getLogger("awgbot.agent.telegram")

_UNSURE: Final[dict[Unsure, str]] = {"silent": "systemd не ответил", "strange": "слово systemd вне перечня"}


class Sense:
    def __init__(self, host: Host) -> None:
        self._host: Final = host
        self._said: dict[str, str] = {}                # вид неудачи → причина, уже сказанная журналу в этой череде

    def enabled(self) -> bool | None:
        """Включён ли юнит части бота; не узнать — `None` (не «нет»), строка журнала — раз на череду."""
        try:
            got = self._host.adapter_enabled()
        except Refused as e:
            why = f"служба хоста: {e}"
        else:
            if isinstance(got, bool):
                self._said.pop("state", None)
                return got
            why = _UNSURE[got]
        self.once("state", why, "адаптер Telegram: включён ли юнит части бота — не узнать (%s); итог и запись "
                  "адаптера ждут", why)
        return None

    def once(self, kind: str, why: str, msg: str, *args: object) -> None:
        """Предупреждение — раз на череду неудач вида `kind` с причиной `why`."""
        if self._said.get(kind) != why:
            self._said[kind] = why
            log.warning(msg, *args)

    def done(self, kind: str) -> None:
        """Череда неудач вида `kind` кончилась: следующая неудача — снова строка журнала."""
        self._said.pop(kind, None)


__all__ = ["Sense"]
