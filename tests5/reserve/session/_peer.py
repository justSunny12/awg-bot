"""Вторая сторона канала пары и шлюз основы на гостевом канале — над настоящим проводом (`wire/envelope`,
`wire/pair/words`, `wire/pair/guest`): строки GL1 собирает и разбирает договор провода, а не литералы теста.

Правила провода (`envelope.py`, `words.py`, `session/model.py`): первое слово каждой стороны несёт её нонс полем
конверта `nonce`; первое слово начавшего (`hello`) подписано без нонса; каждое слово после первого слова второй
стороны подписано её нонсом; `seq` растёт. Ответное первое слово (`st`, `need_release` у ответившего) тест
подписывает нонсом начавшего (он его уже знает) — догадка `_make.REPLY_SIGNED_BY_PEER_NONCE`; принимая ответное
первое слово сеанса, тест берёт любую из двух подписей (нонсом теста или без нонса) — спорная часть остаётся
вопросом, а не провалом.
"""
from __future__ import annotations

from typing import Any, Literal, Mapping

from awgbot.agent.wire import envelope
from awgbot.agent.wire.pair import guest, words
from tests5.kit import FakeClock

ENV_FIELDS = ("t", "seq", "ts", "nonce")


def _body(data: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in data.items() if k not in ENV_FIELDS}


class Got:
    """Принятое слово: вид, тело провода (без полей конверта), слово типом, нонс (у первого слова), `seq`."""

    def __init__(self, data: Mapping[str, Any], word: Any) -> None:
        self.kind = str(data["t"])
        self.seq = int(data.get("seq") or 0)
        self.nonce = data.get("nonce")
        self.body = _body(data)
        self.word = word

    def __repr__(self) -> str:
        return f"Got({self.kind}, {self.body})"


class Side:
    """Вторая сторона канала пары. `me` — роль теста (`inviter` или `acceptor`); сеанс — другая."""

    def __init__(self, key: bytes, me: words.Side, clock: FakeClock, *, nonce: bytes | None = None,
                 reply_signed: bool = True) -> None:
        self.key = key
        self.me: words.Side = me
        self.them: words.Side = "inviter" if me == "acceptor" else "acceptor"
        self.clock = clock
        self.nonce = nonce or (b"\x5a" * envelope.NONCE_BYTES)
        self.their_nonce = b""
        self.seq = 0
        self.last_seq: int | None = None
        self.reply_signed = reply_signed
        self.got: list[Got] = []

    def _now(self) -> float:
        return self.clock.now().timestamp()

    def _next(self) -> int:
        self.seq += 1
        return self.seq

    # ── слова теста ──────────────────────────────────────────────────────────
    def first(self, word: Any, *, nonce: bytes | None = None, with_nonce: bool = True) -> bytes:
        """Первое слово теста в сессии: несёт нонс; подпись — нонсом сеанса, если он уже известен (ответное первое
        слово), иначе без нонса."""
        kind, body = words.encode(word)
        return self.raw_first(kind, body, nonce=nonce, with_nonce=with_nonce)

    def raw_first(self, kind: str, body: Mapping[str, Any], *, nonce: bytes | None = None,
                  with_nonce: bool = True) -> bytes:
        body = dict(body)
        if with_nonce:
            body["nonce"] = envelope.nonce_b64(self.nonce if nonce is None else nonce)
        sign = self.their_nonce if (self.their_nonce and self.reply_signed) else b""
        return envelope.pack(self.key, kind, body, now=self._now(), seq=self._next(), nonce=sign)

    def word(self, word: Any, *, key: bytes | None = None, seq: int | None = None) -> bytes:
        """Слово после первого слова сеанса: подпись нонсом сеанса, `seq` растёт (или задан)."""
        kind, body = words.encode(word)
        return self.raw(kind, body, key=key, seq=seq)

    def raw(self, kind: str, body: Mapping[str, Any], *, key: bytes | None = None, seq: int | None = None,
            nonce: bytes | None = None) -> bytes:
        """Слово как есть, мимо словаря (порча формы, чужой вид), подписанное (по умолчанию) нонсом сеанса."""
        s = self._next() if seq is None else seq
        return envelope.pack(key or self.key, kind, dict(body), now=self._now(), seq=s,
                             nonce=self.their_nonce if nonce is None else nonce)

    # ── слова сеанса ─────────────────────────────────────────────────────────
    def take(self, line: bytes) -> Got:
        """Слово сеанса: подпись, растущий `seq`, первое — с нонсом сеанса (запоминается); тело — типом по словарю
        канала пары с отправителем — ролью сеанса."""
        if not line:
            raise AssertionError("сеанс закрыл соединение вместо слова")
        first = not self.their_nonce
        try:
            data = envelope.unpack(self.key, line, last_seq=self.last_seq, nonce=self.nonce)
        except envelope.EnvelopeError as e:
            if not (first and e.code == "signature"):
                raise AssertionError(f"слово сеанса не принято проводом: {e.code}") from None
            data = envelope.unpack(self.key, line, last_seq=self.last_seq, nonce=b"")
        self.last_seq = int(data.get("seq") or 0)
        if first:
            if "nonce" not in data:
                raise AssertionError(f"первое слово сеанса ({data.get('t')}) без нонса")
            self.their_nonce = envelope.nonce_from(data["nonce"])
        elif "nonce" in data:
            raise AssertionError(f"нонс не в первом слове сеанса ({data.get('t')})")
        kind = str(data["t"])
        word = words.decode(kind, _body(data), self.them)
        got = Got(data, word)
        self.got.append(got)
        return got

    def unsigned_by_me(self, line: bytes) -> bool:
        """Строка подписана не моим нонсом (проверка «слово следующее за первым — нонсом получателя»)."""
        try:
            envelope.unpack(self.key, line, nonce=self.nonce)
            return False
        except envelope.EnvelopeError as e:
            return e.code == "signature"


class GwSide:
    """Шлюз основы на гостевом канале. Сеанс — сторона `reserve`."""

    def __init__(self, key: bytes, clock: FakeClock, *, nonce: bytes | None = None) -> None:
        self.key = key
        self.clock = clock
        self.nonce = nonce or (b"\x3c" * envelope.NONCE_BYTES)
        self.their_nonce = b""
        self.seq = 0
        self.last_seq: int | None = None
        self.got: list[Got] = []

    def _now(self) -> float:
        return self.clock.now().timestamp()

    def _next(self) -> int:
        self.seq += 1
        return self.seq

    def hello(self, slot: int, version: str, line: str) -> bytes:
        kind, body = guest.encode(guest.GwHello(slot=slot, version=version, line=line))
        body = dict(body)
        body["nonce"] = envelope.nonce_b64(self.nonce)
        return envelope.pack(self.key, kind, body, now=self._now(), seq=self._next())

    def word(self, word: Any) -> bytes:
        kind, body = guest.encode(word)
        return self.raw(kind, body)

    def raw(self, kind: str, body: Mapping[str, Any]) -> bytes:
        return envelope.pack(self.key, kind, dict(body), now=self._now(), seq=self._next(), nonce=self.their_nonce)

    def take(self, line: bytes, sender: Literal["reserve"] = "reserve") -> Got:
        if not line:
            raise AssertionError("резерв закрыл соединение вместо слова")
        first = not self.their_nonce
        try:
            data = envelope.unpack(self.key, line, last_seq=self.last_seq, nonce=self.nonce)
        except envelope.EnvelopeError as e:
            if not (first and e.code == "signature"):
                raise AssertionError(f"слово резерва не принято проводом: {e.code}") from None
            data = envelope.unpack(self.key, line, last_seq=self.last_seq, nonce=b"")
        self.last_seq = int(data.get("seq") or 0)
        if first:
            if "nonce" not in data:
                raise AssertionError(f"первое слово резерва ({data.get('t')}) без нонса")
            self.their_nonce = envelope.nonce_from(data["nonce"])
        kind = str(data["t"])
        got = Got(data, guest.decode(kind, _body(data), sender))
        self.got.append(got)
        return got


__all__ = ["Got", "GwSide", "Side"]
