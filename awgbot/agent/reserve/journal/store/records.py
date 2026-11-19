"""records.py — запечатка записей журнала под `K`: событий держателя, событий хвоста и пачек счётчиков.

Запись — открытый заголовок и шифротекст:

    2  метка «AJ»            1  вид: E — событие, T — событие хвоста старой эпохи, a / b — пачка счётчиков стороны
    8  линия                 8  эпоха (у пачки — 0)
    8  номер (событие — i, пачка — номер пачки хоста)
    4  длина шифротекста     …  SecretBox_K(JSON, добитый пробелами)

Заголовок видит вторая сторона без `K`: по нему она раскладывает записи по сегментам, проверяет порядок номеров и
снимает подтверждённое снимком. Внутри — те же линия, эпоха и номер: открывающий сверяет их с заголовком, так что
хранящая сторона не может незаметно переставить, повторить или перенести запись в другую линию. Шифротекст
добивается до ступени 256 байт — длина не выдаёт, что поменяли. Не открылась — `RecordBroken` с кодом.
"""
from __future__ import annotations

import json
import struct
from dataclasses import dataclass
from typing import Final, get_args

from nacl.exceptions import CryptoError
from nacl.secret import SecretBox

from awgbot.agent.reserve.journal.store.image import cols_image, key_image, parse
from awgbot.agent.reserve.journal.store.model import CntBatch, CntRow, JrnEvent, Op, RecordBroken
from awgbot.agent.wire.pair.jrn import JrnLine

MAGIC: Final = b"AJ"
KIND_EVENT: Final = "E"
KIND_TAIL: Final = "T"                 # хвост старой эпохи — свой вид: обычное событие за хвост не выдать
SIDES: Final = ("a", "b")              # a — основа, b — клон на резерве (гость)
STEP: Final = 256
HEAD: Final = struct.Struct(">2sc8sQQI")   # метка, вид, линия, эпоха, номер, длина
MAX_RECORD: Final = 4 * 1024 * 1024    # одна запись — с запасом под пачку счётчиков сотен устройств
VERSION: Final = 1
_OPS: Final[tuple[Op, ...]] = get_args(Op)


@dataclass(frozen=True)
class Head:
    kind: str            # E | T | a | b
    line: JrnLine        # hex
    e: int
    n: int               # номер события или номер пачки
    size: int            # длина всей записи (заголовок + шифротекст)


def _line_raw(line: str) -> bytes:
    try:
        raw = bytes.fromhex(line)
    except ValueError:
        raise RecordBroken("line") from None
    if len(raw) != 8:
        raise RecordBroken("line")
    return raw


def _pad(body: bytes) -> bytes:
    """Добивка пробелами: шифротекст (тело + 40 байт SecretBox) — кратный ступени."""
    need = (-(len(body) + SecretBox.NONCE_SIZE + SecretBox.MACBYTES)) % STEP
    return body + b" " * need


def _seal(k: bytes, kind: str, line: str, e: int, n: int, inner: dict[str, object]) -> bytes:
    body = _pad(json.dumps(inner, ensure_ascii=False, separators=(",", ":")).encode())
    ct = bytes(SecretBox(k).encrypt(body))
    if len(ct) > MAX_RECORD:
        raise RecordBroken("form")
    return HEAD.pack(MAGIC, kind.encode("ascii"), _line_raw(line), int(e), int(n), len(ct)) + ct


def head_at(raw: bytes, offset: int = 0) -> Head:
    """Открытый заголовок записи с места `offset` (без ключа)."""
    if len(raw) - offset < HEAD.size:
        raise RecordBroken("cut")
    magic, kind, line, e, n, ln = HEAD.unpack_from(raw, offset)
    if magic != MAGIC:
        raise RecordBroken("form")
    k = kind.decode("ascii", errors="replace")
    if k not in (KIND_EVENT, KIND_TAIL) and k not in SIDES:
        raise RecordBroken("form")
    if ln > MAX_RECORD:
        raise RecordBroken("form")
    return Head(kind=k, line=line.hex(), e=int(e), n=int(n), size=HEAD.size + int(ln))


def _open(k: bytes, raw: bytes) -> tuple[Head, dict[str, object]]:
    h = head_at(raw)
    if len(raw) != h.size:
        raise RecordBroken("cut" if len(raw) < h.size else "form")
    try:
        inner = json.loads(bytes(SecretBox(k).decrypt(raw[HEAD.size:])).decode())
    except (CryptoError, ValueError, UnicodeDecodeError):
        raise RecordBroken("key") from None
    if not isinstance(inner, dict) or inner.get("v") != VERSION:
        raise RecordBroken("version")
    if inner.get("line") != h.line:
        raise RecordBroken("line")
    return h, inner


def _int(v: object) -> int:
    if not isinstance(v, int) or isinstance(v, bool) or v < 0:
        raise RecordBroken("form")
    return v


def _image(v: object) -> dict[str, object] | None:
    if v is None:
        return None
    if not isinstance(v, dict):
        raise RecordBroken("form")
    return {str(n): x for n, x in v.items()}


class Sealer:
    """Исполнение `api.Records`."""

    def seal_event(self, k: bytes, line: JrnLine, ev: JrnEvent, *, tail: bool = False) -> bytes:
        try:
            key, c, o = parse(ev.k), parse(ev.c), parse(ev.o)
        except ValueError:
            raise RecordBroken("form") from None
        inner: dict[str, object] = {"v": VERSION, "line": line, "e": ev.e, "i": ev.i, "t": ev.t, "op": ev.op,
                                    "k": key or {}, "c": c, "o": o, "at": ev.at}
        if tail:
            inner["tail"] = True
        return _seal(k, KIND_TAIL if tail else KIND_EVENT, line, ev.e, ev.i, inner)

    def open_event(self, k: bytes, raw: bytes, line: JrnLine = "", *, tail: bool = False) -> JrnEvent:
        h, inner = _open(k, raw)
        if h.kind != (KIND_TAIL if tail else KIND_EVENT) or bool(inner.get("tail")) != tail:
            raise RecordBroken("form")
        if line and h.line != line:
            raise RecordBroken("line")
        if inner.get("e") != h.e or inner.get("i") != h.n:
            raise RecordBroken("form")
        key = inner.get("k")
        op = inner.get("op")
        if not isinstance(key, dict) or op not in _OPS:
            raise RecordBroken("form")
        at = inner.get("at")
        return JrnEvent(i=h.n, e=h.e, t=str(inner.get("t") or ""), op=_OPS[_OPS.index(str(op))],
                        k=key_image({str(n): v for n, v in key.items()}),
                        c=cols_image(_image(inner.get("c"))), o=cols_image(_image(inner.get("o"))),
                        at=at if isinstance(at, str) else "")

    def seal_counts(self, k: bytes, line: JrnLine, side: str, batch: CntBatch) -> bytes:
        if side not in SIDES:
            raise RecordBroken("form")
        months: dict[str, dict[str, list[int | None]]] = {}
        for r in batch.rows:
            months.setdefault(r.month, {})[str(r.device)] = [r.rx, r.tx, r.rf_rx, r.rf_tx, r.hs]
        inner: dict[str, object] = {"v": VERSION, "host": batch.host, "bn": batch.bn, "s0": batch.s0,
                                    "s1": batch.s1, "m": months, "line": line, "side": side}
        return _seal(k, side, line, 0, batch.bn, inner)

    def open_counts(self, k: bytes, raw: bytes, line: JrnLine = "") -> tuple[str, CntBatch]:
        h, inner = _open(k, raw)
        if h.kind not in SIDES:
            raise RecordBroken("form")
        if line and h.line != line:
            raise RecordBroken("line")
        if inner.get("side") != h.kind or inner.get("bn") != h.n:
            raise RecordBroken("form")
        host, months = inner.get("host"), inner.get("m") or {}
        if not isinstance(host, str) or not isinstance(months, dict):
            raise RecordBroken("form")
        rows: list[CntRow] = []
        for month, devs in months.items():
            if not isinstance(devs, dict):
                raise RecordBroken("form")
            for dev, vals in devs.items():
                if not isinstance(vals, list) or len(vals) != 5:
                    raise RecordBroken("form")
                try:
                    device = int(dev)
                except ValueError:
                    raise RecordBroken("form") from None
                rows.append(CntRow(month=str(month), device=_int(device), rx=_int(vals[0]), tx=_int(vals[1]),
                                   rf_rx=_int(vals[2]), rf_tx=_int(vals[3]),
                                   hs=None if vals[4] is None else _int(vals[4])))
        return h.kind, CntBatch(host=host, bn=h.n, s0=_int(inner.get("s0") or 0), s1=_int(inner.get("s1") or 0),
                                rows=tuple(rows))

    def head(self, raw: bytes) -> tuple[str, JrnLine, int, int]:
        h = head_at(raw)
        return h.kind, h.line, h.e, h.n

    def split(self, blob: bytes) -> list[bytes]:
        """Записи подряд (тело `jev`/`jcnt`/`jtail`, сегмент) → по одной; обрыв или мусор — `RecordBroken`."""
        out: list[bytes] = []
        p = 0
        while p < len(blob):
            h = head_at(blob, p)
            if p + h.size > len(blob):
                raise RecordBroken("cut")
            out.append(blob[p:p + h.size])
            p += h.size
        return out


__all__ = ["HEAD", "Head", "KIND_EVENT", "KIND_TAIL", "MAX_RECORD", "SIDES", "STEP", "Sealer", "VERSION", "head_at"]
