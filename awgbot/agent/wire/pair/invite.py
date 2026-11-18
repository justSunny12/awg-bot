"""invite.py — приглашение в пару серверов `AWGP1.<base64url>` (кадр, сумма, выпуск, хост, обфускация — общий с
командой подключения шлюза: `wire/token.py`).

В приглашении — только то, без чего не поднять линк пары под карантином: выпуск и линия пригласившего (ранний отказ
«нужен выпуск X»), номер приглашения, срок, собственный адрес и порт линка пары пригласившего, адрес принимающей
стороны в /30, открытый ключ пригласившего, закрытый ключ принимающей стороны, базовая обфускация линка, поколение
AWG. Без кода сопряжения приглашение бесполезно. Двоичная запись несёт и линию совместимости (4 байта: X, Y, Z, P).
"""
from __future__ import annotations

import ipaddress
import struct
from dataclasses import dataclass
from typing import Final, Literal

from awgbot.agent.wire import token as tw
from awgbot.agent.wire.token import Obf

PREFIX: Final = "AWGP1."


@dataclass(frozen=True)
class Invite:
    version: str                          # выпуск пригласившего
    line: str                             # его линия совместимости
    pair_id: str                          # 16 hex
    expires: int                          # unix
    host: str                             # собственный адрес пригласившего
    pair_port: int
    peer_addr: str                        # адрес принимающей стороны в /30
    inviter_pub: bytes                    # 32 байта
    peer_priv: bytes                      # 32 байта — секрет
    obf: Obf
    awg_gen: int


# not_token — не приглашение (другой префикс); sum — кадр повреждён: сумма не сошлась, base64 или длина кадра не
# те (`token.unwrap` — `damaged`); form — другая версия формата кадра или кадр цел, а поля внутри не по форме
InviteFault = Literal["not_token", "sum", "form"]


class InviteError(ValueError):
    def __init__(self, code: InviteFault) -> None:
        super().__init__(code)
        self.code: InviteFault = code


def encode(inv: Invite) -> str:
    try:
        pid = bytes.fromhex(inv.pair_id)
        if len(pid) != 8 or len(inv.inviter_pub) != 32 or len(inv.peer_priv) != 32:
            raise InviteError("form")
        body = (struct.pack(">B", tw.FORMAT) + tw.version_bytes(inv.version) + tw.version_bytes(inv.line) + pid
                + struct.pack(">I", int(inv.expires)) + tw.pack_host(inv.host) + struct.pack(">H", int(inv.pair_port))
                + ipaddress.IPv4Address(inv.peer_addr).packed + inv.inviter_pub + inv.peer_priv + tw.pack_obf(inv.obf)
                + struct.pack(">B", int(inv.awg_gen)))
    except (tw.TokenError, ValueError, struct.error) as e:
        if isinstance(e, InviteError):
            raise
        raise InviteError("form") from e
    return tw.wrap(PREFIX, body)


def decode(text: str) -> Invite:
    """Отказ — `InviteError`. Линию не сверяет: «нужен выпуск X» решает принимающий по `Invite.line`."""
    try:
        body = tw.unwrap(PREFIX, text, min_body=_FIXED + 1)
    except tw.TokenError as e:
        raise InviteError("not_token" if e.why == "not_ours" else "sum" if e.why == "damaged" else "form") from None
    try:
        version = tw.version_str(body[1:5])
        line = tw.version_str(body[5:9])
        pair_id = body[9:17].hex()
        (expires,) = struct.unpack(">I", body[17:21])
        host, p = tw.unpack_host(body, 21)
        (pair_port,) = struct.unpack(">H", body[p:p + 2])
        p += 2
        peer_addr = str(ipaddress.IPv4Address(body[p:p + 4]))
        p += 4
        inviter_pub, peer_priv = body[p:p + 32], body[p + 32:p + 64]
        p += 64
        obf, p = tw.unpack_obf(body, p)
        awg_gen = body[p]
        p += 1
    except (IndexError, struct.error, ValueError) as e:
        raise InviteError("form") from e
    if p != len(body) or len(inviter_pub) != 32 or len(peer_priv) != 32 or not tw.host_ok(host):
        raise InviteError("form")
    return Invite(version=version, line=line, pair_id=pair_id, expires=expires, host=host, pair_port=pair_port,
                  peer_addr=peer_addr, inviter_pub=inviter_pub, peer_priv=peer_priv, obf=obf, awg_gen=awg_gen)


def find(text: str) -> str | None:
    """Строка приглашения в тексте сообщения; нет — `None`."""
    found = tw.find(PREFIX, text)
    return found or None


# версия формата, выпуск, линия, номер, срок, длина хоста, порт, адрес, два ключа, обфускация, поколение — без хоста и суммы
_FIXED: Final = 1 + 4 + 4 + 8 + 4 + 1 + 2 + 4 + 32 + 32 + tw.OBF_LEN + 1


__all__ = ["Invite", "InviteError", "InviteFault", "PREFIX", "decode", "encode", "find"]
