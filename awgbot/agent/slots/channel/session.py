"""session.py — одна сессия канала слота: нонсы, порядок `seq`, запись и чтение строк конверта, счёт байт.

Повтор отсекают нонсы сессии и `seq`, часы в проверку не входят: первое слово шлюза подписано без нонса и несёт его
нонс (`nonce`); первое слово сервера несёт нонс сервера тем же полем; дальше каждая сторона подписывает нонсом
получателя. До первого слова шлюза сервер не пишет ничего. Запись — под замком сессии: номер `seq` и порядок строк
на проводе совпадают, кто бы ни писал (поток сессии, такт, операция).

Виды сессий: `slot` — обычная сессия пригодного слота; `join` — сессия сопряжения заявки; `foreign` — соединение
стороны чужой формы, отданное поставщику (тела не по словарю).
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Final, Literal, Mapping

from awgbot.agent.slots.channel.transport import Conn
from awgbot.agent.slots.live import Live
from awgbot.agent.wire import envelope
from awgbot.agent.wire.gwchan import kinds
from awgbot.agent.wire.gwchan.kinds import Json, Kind

SEND_S: Final = 30                      # с — строка не ушла: сессия мертва (шлюз без питания)
LINE_LIMIT: Final = envelope.MAX_LINE + 2          # строка с переводом строки (и возвратом каретки)

SessKind = Literal["slot", "join", "foreign"]


class Ended(Exception):
    """Сессия кончилась (конец соединения или закрыта)."""


@dataclass(eq=False)
class Sess:
    slot: int
    conn: Conn
    key: bytes
    via: tuple[str, int]                 # слушатель, принявший соединение: адрес и порт
    kind: SessKind
    live: Live
    cn: bytes = b""                      # нонс шлюза из его первого слова: им подписывает сервер
    last_in: int | None = None           # `seq` последнего принятого слова шлюза
    sn: bytes = field(default_factory=envelope.new_nonce)    # нонс сервера: им шлюз подписывает всё после
    agent: str = ""                      # выпуск шлюза из приветствия
    line: str = ""                       # линия шлюза из приветствия
    opened: bool = False                 # обычная сессия записана, части и верхние знают о ней
    role_sent: dict[str, Json] | None = None
    unknown: set[str] = field(default_factory=set)            # незнакомые виды, уже сказанные журналу
    closed: threading.Event = field(default_factory=threading.Event)
    _seq: int = 0
    _sn_sent: bool = False
    _wlock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def alive(self) -> bool:
        return not self.closed.is_set()

    def close(self) -> None:
        self.closed.set()
        self.conn.close()

    # ── запись ───────────────────────────────────────────────────────────────
    def send(self, kind: Kind, body: Mapping[str, Json], now: float) -> bool:
        """Слово сервера по словарю (`kinds.build`; поле не по форме — `WordError`, ошибка отправителя). Первое
        слово сессии — только вид с полем `nonce` (`role`, `join_eph`, `join_refused`, `need_release`): оно несёт
        нонс сервера; до него слова прочих видов не уходят (`False`, сессия цела) — отправитель, заставший сессию
        между приветствием и первым ответом, не шлёт шлюзу слово без нонса. `False` — также когда сессия
        кончилась или запись не прошла (тогда сессия закрыта)."""
        word = kinds.WORDS[kind]
        with self._wlock:
            if not self.alive:
                return False
            if not self._sn_sent and "nonce" not in word.fields:
                return False
            out = dict(body)
            first = not self._sn_sent and "nonce" in word.fields
            if first:
                out["nonce"] = envelope.nonce_b64(self.sn)
            built = kinds.build(kind, out)
            if first:
                self._sn_sent = True
            return self._write(kind, built, now, word.pad)

    def send_raw(self, kind: str, body: Mapping[str, Json], now: float) -> bool:
        """Слово мимо словаря (соединение чужой формы): нонс сервера — полем `nonce` первого слова. Строка длиннее
        предела — `ValueError`."""
        with self._wlock:
            if not self.alive:
                return False
            out = dict(body)
            first = not self._sn_sent
            if first:
                out["nonce"] = envelope.nonce_b64(self.sn)
            line = envelope.pack(self.key, kind, out, now=now, seq=self._seq + 1, nonce=self.cn)
            if len(line) - 1 > envelope.MAX_LINE:
                raise ValueError("too_long")
            self._sn_sent = True
            self._seq += 1
            return self._put(line)

    def _write(self, kind: str, body: Mapping[str, Json], now: float, pad: int) -> bool:
        self._seq += 1
        return self._put(envelope.pack(self.key, kind, body, now=now, seq=self._seq, pad=pad, nonce=self.cn))

    def _put(self, line: bytes) -> bool:
        if not self.conn.write(line, SEND_S):
            self.close()
            return False
        self.live.channel_add(self.slot, tx=len(line))
        return True

    # ── чтение ───────────────────────────────────────────────────────────────
    def recv(self, timeout_s: float | None) -> dict[str, Json] | None:
        """Следующее слово шлюза телом конверта (подпись нонсом сервера, `seq` растёт). `None` — за срок ничего;
        конец — `Ended`; строка не принята — `envelope.EnvelopeError`; длиннее предела — `transport.TooLong`."""
        if not self.alive:
            raise Ended()
        line = self.conn.readline(LINE_LIMIT, timeout_s)
        if line is None:
            return None
        if not line:
            raise Ended()
        self.live.channel_add(self.slot, rx=len(line))
        raw = envelope.unpack(self.key, line, last_seq=self.last_in, nonce=self.sn)
        self.last_in = _seq_of(raw)
        return raw


def _seq_of(raw: Mapping[str, Json]) -> int:
    got = raw.get("seq")
    if isinstance(got, bool) or not isinstance(got, (int, str)):
        return 0
    try:
        return int(got or 0)                             # конверт число уже проверил тем же приведением
    except ValueError:
        return 0


def seq_of(raw: Mapping[str, Json]) -> int:
    """`seq` принятого тела (конверт его уже проверил)."""
    return _seq_of(raw)


__all__ = ["Ended", "LINE_LIMIT", "SEND_S", "Sess", "SessKind", "seq_of"]
