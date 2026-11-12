"""common.py — общее для сторон канала пары: сессия, ключ подписи, адреса, потолки."""
from __future__ import annotations

import asyncio
import logging

from awgbot.common import pairid1, settings
from awgbot.util import gwlink, pairproto

log = logging.getLogger(__name__)

DEFAULT_PORT = 8788          # порт канала пары внутри линка (канал шлюзов — 8787)
HELLO_TIMEOUT = 15
SEND_TIMEOUT = 30


def channel_port() -> int:
    return int(settings.get_int("reserve.pair_channel_port", DEFAULT_PORT) or DEFAULT_PORT)


pair_hosts = pairproto.pair_hosts                      # чистая функция живёт в util — ею пользуется и domain


def channel_key(secret_b64: str) -> bytes:
    """Ключ подписи канала из общего секрета линка пары: PSK после сопряжения,
    закрытый ключ стороны принявшего — до него (он в приглашении и у
    пригласившего, который его сгенерировал)."""
    return pairproto.pair_key(secret_b64)


class _Session:
    """Всё, что живёт ровно одну сессию канала пары."""

    def __init__(self, writer: asyncio.StreamWriter, key: bytes, *, listener: bool):
        self.writer = writer
        self.key = key
        self.listener = listener         # эта сторона — слушатель (пригласивший)
        self.seq = 0
        self.hello = False
        self.ready = asyncio.Event()     # своё первое st ушло (или сессия кончилась) — слова можно слать
        self.pairing = False             # сессия сопряжения (hello с pair)
        self.sid = ""
        self.caps: list[str] = []
        self.peer_name = ""
        self.sn = gwlink.new_nonce()     # наш нонс: им подписывает нам другая сторона
        self.cn = b""                    # нонс другой стороны: им подписываем мы
        self.sn_sent = False
        self.parts: dict = {}            # сборка пакета частями: {gen: [часть…]}
        self.faults: dict[str, list[float]] = {}   # сбои обработчиков по видам: отметки monotonic
        self.unknown: set[str] = set()   # незнакомые виды, уже записанные в журнал этой сессии
        self.held_out: set[str] = set()  # виды, не отправленные второй стороне без id1 (строка журнала — раз)
        self.held_in: set[str] = set()   # виды от неё, пропущенные без действия (строка журнала — раз)


def below_floor(sess) -> bool:
    """Вторая сторона сессии назвала возможности без `id1` (у слушателя — в `hello`, у клиента —
    в первом `st`, дальше — в каждом её `st`); не называла — не «ниже», поведение прежнее."""
    return pairid1.speaks(getattr(sess, "caps", None)) is False


def caps_in(sess, caps) -> None:
    """Возможности второй стороны из её слова (`hello`, `st`) — теми же потолками, что словарь."""
    sess.caps = [str(c)[:16] for c in (caps or [])[:16]]


async def send_line(sess: _Session, kind: str, body: dict | None = None, *, pad: int = gwlink.PAD_DELTA) -> bool:
    """Одно сообщение в сессию: подпись нонсом получателя, первый раз — свой нонс в теле."""
    sess.seq += 1
    body = dict(body or {})
    if not sess.sn_sent:
        body["nonce"] = gwlink.nonce_b64(sess.sn)
        sess.sn_sent = True
    line = gwlink.pack(sess.key, kind, body, seq=sess.seq, pad=pad, nonce=sess.cn)
    try:
        sess.writer.write(line)
        await asyncio.wait_for(sess.writer.drain(), SEND_TIMEOUT)
        return True
    except (ConnectionError, OSError, asyncio.TimeoutError) as e:
        # недописанное в буфере может дойти позже и перемешаться со словами новой сессии
        # (часть пакета прежнего поколения, реплика после «не ушла») — сессия мертва,
        # следующая начнётся с st
        log.info("канал пары: «%s» не ушло (%s) — сессия закрыта", kind, e)
        await close_session(sess)
        return False


async def close_session(sess: _Session) -> None:
    import contextlib
    with contextlib.suppress(Exception):
        sess.writer.close()
        try:
            await asyncio.wait_for(sess.writer.wait_closed(), 5)
        except asyncio.TimeoutError:
            sess.writer.transport.abort()
