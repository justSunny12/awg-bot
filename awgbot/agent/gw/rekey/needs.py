"""needs.py — порты модуля gw.rekey: что он ждёт от других модулей.

Исполнение каждого порта названо в его докстроке; привязка `Bind` — в сборке.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.gw.rekey.model import Box
from awgbot.agent.wire.gwchan.doc import LinkConf


class JoinSide(Protocol):
    """Сессия сопряжения. Порт: расшифрованный конфиг нужен приёму приглашения сразу. «Линк на постоянных ключах
    закреплён» порту не сообщается — такт `gw.join.finish` будится коммитом `gw.rekey`."""

    def open(self, box: Box) -> LinkConf | None:
        """Конфиг новых ключей из ящика под ключом сопряжения; не расшифровался или ключа нет — `None`."""
