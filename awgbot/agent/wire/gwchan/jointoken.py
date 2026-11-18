"""jointoken.py — токен команды подключения шлюза (`AWGJ1.<base64url>`): сервер выпускает, шлюз
(`awg-bot join`, установщик) разбирает.

В токене — только то, без чего не поднять линк слота и не поставить нужный выпуск. Ни PSK, ни I1, ни
описателя администратора, ни токена бота шлюза: это едет каналом после верного кода. Двоичная запись
(big-endian) не меняется с 4.2.0 — её по тем же смещениям читает установщик на bash
(`install/awg-bot-install.sh`, `join_parse`, сумма — `b2sum -l 32`); правка формата — правка обоих разборов:

    1  версия формата (1)               1  номер слота
    4  выпуск X, Y, Z, P                8  номер заявки сопряжения
    4  срок, unix                       1+ хост сервера: длина и ≤ 63 байт [A-Za-z0-9.-]
    2  порт линка                       2  порт канала
    4  адрес шлюза в /30 линка
   32  открытый ключ стороны сервера   32  закрытый ключ шлюзовой стороны
    3  Jc, Jmin, Jmax                   4  S1–S4
   32  H1–H4 (границы, uint32)          4  сумма BLAKE2b (4 байта) — кадр `wire/token.py`
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from awgbot.agent.wire.token import Obf

PREFIX: Final = "AWGJ1."
MIN_BODY: Final = 2 + 4 + 8 + 4 + 1             # до хоста включая его длину


@dataclass(frozen=True)
class JoinToken:
    slot: int
    version: str                                 # «5.0.0» или «5.0.0.1»
    join_id: str                                 # 16 hex
    expires: int                                 # unix
    host: str
    link_port: int
    channel_port: int
    gw_addr: str                                 # адрес шлюза в /30 линка
    vps_pub: bytes                               # 32 байта
    gw_priv: bytes                               # 32 байта — секрет: команда подключения целиком секрет
    obf: Obf


def encode(tok: JoinToken) -> str:
    """Токен строкой; поле не по форме — `wire.token.TokenError` с кодом."""
    ...


def decode(text: str) -> JoinToken:
    """Строку — в токен; отказ — `wire.token.TokenError` (`not_ours`, `damaged`, `newer`)."""
    ...


def find(text: str) -> str:
    """Первый токен в тексте (команда подключения целиком); нет — пусто."""
    ...


def cidr(tok: JoinToken) -> str:
    """/30 линка по адресу шлюза в токене."""
    ...
