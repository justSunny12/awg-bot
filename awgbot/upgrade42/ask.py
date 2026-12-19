"""python -m awgbot.upgrade42.ask АДРЕС [ИМЯ] — отвечает ли резолвер; зовёт шаг проверки установщика. Код 0 — да, 1 — нет.

Без имени спрашивается версия самого резолвера (CHAOS TXT `version.bind`): dnsmasq отвечает на неё сам, в сеть не ходит, и
сбой провайдера исправный перенос не отменит. Занятый порт ответа ещё не значит. С именем — адрес этого имени: годится только
ответ без ошибки и не пустой, а для него нужен и внешний DNS.
"""
from __future__ import annotations

import secrets
import socket
import struct
import sys
import time
from typing import Final

PORT: Final = 53
TRIES: Final = 3
WAIT_S: Final = 2.0
_HEAD: Final = struct.Struct("!6H")
_IN, _CHAOS, _A, _TXT = 1, 3, 1, 16


def query(name: str, own: bool) -> bytes:
    labels = b"".join(bytes([len(x)]) + x for x in name.encode("ascii").split(b"."))
    return (_HEAD.pack(secrets.randbelow(0x10000), 0x0100, 1, 0, 0, 0) + labels + b"\0"
            + struct.pack("!2H", _TXT if own else _A, _CHAOS if own else _IN))


def answers(asked: bytes, said: bytes, own: bool) -> bool:
    """`own` — довольно любого ответа на наш вопрос; иначе — без ошибки и с записью."""
    if len(said) < _HEAD.size:
        return False
    number, flags, _qd, found, _ns, _ar = _HEAD.unpack_from(said)
    if number != _HEAD.unpack_from(asked)[0] or not flags & 0x8000:
        return False
    return own or (flags & 0x000F == 0 and found > 0)


def ask(address: str, name: str = "", port: int = PORT, tries: int = TRIES, wait: float = WAIT_S) -> bool:
    own = not name
    for _ in range(tries):
        asked = query(name or "version.bind", own)
        until = time.monotonic() + wait
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(wait)
            try:
                s.connect((address, port))                    # чужой отправитель не в счёт
                s.send(asked)
                if answers(asked, s.recv(4096), own):
                    return True
            except OSError:
                pass
        time.sleep(max(0.0, until - time.monotonic()))        # порт закрыт — отказ сразу, а резолвер ещё поднимается
    return False


if __name__ == "__main__":
    sys.exit(0 if ask(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "") else 1)
