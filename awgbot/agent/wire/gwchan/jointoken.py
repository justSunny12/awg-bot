"""jointoken.py — токен команды подключения шлюза (`AWGJ1.<base64url>`): сервер выпускает, шлюз
(установщик шлюза `--join` через `tools/join.py`, разбор на bash — тот же установщик) разбирает.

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

import ipaddress
import struct
from dataclasses import dataclass
from typing import Final

from awgbot.agent.wire import token as tw
from awgbot.agent.wire.token import Obf, TokenError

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
    if not tw.host_ok(tok.host):
        raise TokenError("host")
    if len(tok.vps_pub) != 32 or len(tok.gw_priv) != 32:
        raise TokenError("key")
    try:
        jid = bytes.fromhex(tok.join_id)
        addr = ipaddress.IPv4Address(tok.gw_addr).packed
    except ValueError as e:
        raise TokenError("damaged") from e
    if len(jid) != 8:
        raise TokenError("damaged")
    try:
        body = (struct.pack(">BB", tw.FORMAT, int(tok.slot)) + tw.version_bytes(tok.version) + jid
                + struct.pack(">I", int(tok.expires)) + tw.pack_host(tok.host)
                + struct.pack(">HH", int(tok.link_port), int(tok.channel_port))
                + addr + tok.vps_pub + tok.gw_priv + tw.pack_obf(tok.obf))
    except struct.error as e:
        raise TokenError("damaged") from e
    return tw.wrap(PREFIX, body)


def decode(text: str) -> JoinToken:
    """Строку — в токен; отказ — `wire.token.TokenError` (`not_ours`, `damaged`, `newer`)."""
    body = tw.unwrap(PREFIX, text, min_body=MIN_BODY)
    try:
        slot = body[1]
        version = tw.version_str(body[2:6])
        join_id = body[6:14].hex()
        (expires,) = struct.unpack(">I", body[14:18])
        host, p = tw.unpack_host(body, 18)
        link_port, channel_port = struct.unpack(">HH", body[p:p + 4])
        p += 4
        gw_addr = str(ipaddress.IPv4Address(body[p:p + 4]))
        p += 4
        vps_pub, gw_priv = body[p:p + 32], body[p + 32:p + 64]
        p += 64
        obf, p = tw.unpack_obf(body, p)
    except (IndexError, struct.error, UnicodeDecodeError, ValueError) as e:
        if isinstance(e, TokenError):
            raise
        raise TokenError("damaged") from e
    if p != len(body) or len(vps_pub) != 32 or len(gw_priv) != 32 or not tw.host_ok(host) or not slot:
        raise TokenError("damaged")
    return JoinToken(slot=slot, version=version, join_id=join_id, expires=expires, host=host, link_port=link_port,
                     channel_port=channel_port, gw_addr=gw_addr, vps_pub=vps_pub, gw_priv=gw_priv, obf=obf)


def find(text: str) -> str:
    """Первый токен в тексте (команда подключения целиком); нет — пусто."""
    return tw.find(PREFIX, text)


def cidr(tok: JoinToken) -> str:
    """/30 линка по адресу шлюза в токене."""
    return str(ipaddress.ip_network(f"{tok.gw_addr}/30", strict=False))
