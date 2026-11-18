"""invite.py — приглашение в пару серверов `AWGP1.<base64url>` (кадр, сумма, выпуск, хост, обфускация — общий с
командой подключения шлюза: `wire/token.py`).

В приглашении — только то, без чего не поднять линк пары под карантином: выпуск и линия пригласившего (ранний отказ
«нужен выпуск X»), номер приглашения, срок, собственный адрес и порт линка пары пригласившего, адрес принимающей
стороны в /30, открытый ключ пригласившего, закрытый ключ принимающей стороны, базовая обфускация линка, поколение
AWG. Без кода сопряжения приглашение бесполезно. Двоичная запись несёт и линию совместимости (4 байта: X, Y, Z, P).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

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


# not_token — не приглашение; sum — сумма не сошлась (повреждено); form — поля не по форме
InviteFault = Literal["not_token", "sum", "form"]


class InviteError(ValueError):
    def __init__(self, code: InviteFault) -> None: ...


def encode(inv: Invite) -> str: ...


def decode(text: str) -> Invite:
    """Отказ — `InviteError`. Линию не сверяет: «нужен выпуск X» решает принимающий по `Invite.line`."""


def find(text: str) -> str | None:
    """Строка приглашения в тексте сообщения; нет — `None`."""


__all__ = ["Invite", "InviteError", "InviteFault", "PREFIX", "decode", "encode", "find"]
