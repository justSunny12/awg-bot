"""envelope.py — конверт GL1: строка на сообщение, подпись нонсом получателя, добивка длины.

Конверт канала конфигурации сервер ↔ шлюз внутри линка (`wire/gwchan`). Формат — тот же, что в 4.2.0 (константы
конверта сверяет тест провода):

    GL1:<base64url(JSON)>.<base64url(HMAC-SHA256[:20])>\\n
    JSON: {"t": <вид>, "seq": <номер в сессии>, "ts": <unix, справочно>, "_": <добивка>?, …поля вида…}

Повтор отсекают нонсы сессии и `seq`, часы в проверку не входят: `hello` подписан без нонса, каждое
следующее слово — нонсом ПОЛУЧАТЕЛЯ. Добивка — поле «_» из пробелов внутри подписанного тела: длина
строки вместе с переводом строки доводится до кратности (`PAD_SNAP`, `PAD_DELTA`). Шифрование даёт линк, здесь
его нет. Часов конверт не читает: `ts` — момент, который назвал отправитель (`pack(now=…)`).

Решений здесь нет: что слать, кому и когда — модули каналов. Перечень видов и полей — словари каналов
(`wire/gwchan/kinds.py`); конверт тело не читает, кроме `t`, `seq`, `ts`, «_».
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import re
import socket
from typing import Final, Literal, Mapping

from awgbot.agent.wire import keys

PREFIX: Final = "GL1:"
PROTO: Final = 2                        # поле `proto` первого слова; номер конверта не менялся с 4.2.0
NONCE_BYTES: Final = 16
MAX_LINE: Final = 256 * 1024            # знаков строки — длиннее не разбирается
PAD_SNAP: Final = 512                   # кратность добивки снимка и документа
PAD_DELTA: Final = 256                  # кратность добивки дельты снимка
CHUNK: Final = 128 * 1024               # тело больше — режется словом-частью (`lists_part`)
MAX_CHUNKS: Final = 64
MAC_BYTES: Final = 20

# сроки внутри своего линка (правило «наружу ≤ 10 с» — не про свой туннель; первая строка ждёт рукопожатия AWG)
CONNECT_S: Final = 8                    # с — соединение
FIRST_LINE_S: Final = 15                # с — первая строка второй стороны после первого слова
KEEPALIVE_IDLE: Final = 20 * 60         # с — молчание сокета до первой пробы TCP keepalive
KEEPALIVE_INTERVAL: Final = 60          # с — между пробами
KEEPALIVE_COUNT: Final = 3              # проб без ответа — сокет мёртв (≈ 23 мин)

Json = None | bool | int | str | list["Json"] | dict[str, "Json"]

# почему строка не принята — код; слова — `render/gateway` (сессия канала шлюза хранит его как `ChannelFault`)
Broken = Literal["too_long", "not_message", "damaged", "signature", "no_kind", "replay"]


class EnvelopeError(ValueError):
    """Строка не принята: `code` — из `Broken`. Текста для человека нет."""

    def __init__(self, code: Broken) -> None:
        super().__init__(code)
        self.code: Broken = code


def channel_key(link_privkey_b64: str) -> bytes:
    """Ключ подписи канала из закрытого ключа линка (у обеих сторон он есть): `wire.keys.derive_key`
    с прежней строкой персонализации. Ключ не по форме — `ValueError`."""
    return hashlib.sha256(b"awgbot-gwlink-v1" + keys.derive_key(link_privkey_b64)).digest()


def key_print(key: bytes) -> str:
    """Отпечаток ключа канала: сравнить, каким ключом открыта сессия, не показывая его."""
    return hashlib.sha256(b"awgbot-gwlink-print" + key).hexdigest()[:16]


def new_nonce() -> bytes:
    """Нонс сессии: `NONCE_BYTES` случайных байт."""
    return secrets.token_bytes(NONCE_BYTES)


def nonce_b64(nonce: bytes) -> str:
    """Нонс полем слова: base64url без «=»."""
    return b64u(nonce)


def nonce_from(text: object) -> bytes:
    """Нонс из поля слова; не по форме — `EnvelopeError("damaged")`."""
    try:
        raw = unb64u(text if isinstance(text, str) else "")
    except (ValueError, TypeError) as e:
        raise EnvelopeError("damaged") from e
    if len(raw) != NONCE_BYTES:
        raise EnvelopeError("damaged")
    return raw


def b64u(data: bytes) -> str:
    """base64url без «=» (общий вид двоичного в полях каналов)."""
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def unb64u(text: str) -> bytes:
    """Обратное `b64u`; не по форме (знак вне алфавита base64url, длина, которой у base64 не бывает) —
    `ValueError`."""
    if not isinstance(text, str) or _B64U.fullmatch(text) is None or len(text) % 4 == 1:
        raise ValueError("b64u")
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def pack(key: bytes, kind: str, body: Mapping[str, Json] | None = None, *, now: float, seq: int = 0, pad: int = 0,
         nonce: bytes = b"") -> bytes:
    """Одно слово строкой с переводом строки: тело + `t`, `seq`, `ts` (`now` — время отправителя в секундах unix,
    его часы читает вызывающий; на провод — целым); добивка до кратности `pad` длины строки вместе с переводом
    строки (0 — без добивки) — полем «_» внутри подписанного тела; подпись HMAC-SHA256 над `nonce + тело`, первые
    `MAC_BYTES`. `nonce` — нонс ПОЛУЧАТЕЛЯ; пусто — только у первого слова стороны."""
    payload: dict[str, Json] = dict(body or {})
    payload.update(t=kind, seq=int(seq), ts=int(now))

    def _encode(filler: int) -> tuple[bytes, int]:
        p = {**payload, "_": " " * filler} if filler else payload
        raw = json.dumps(p, separators=(",", ":"), ensure_ascii=False).encode()
        return raw, len(PREFIX) + _b64len(len(raw)) + 1 + _b64len(MAC_BYTES) + 1

    raw, total = _encode(0)
    if pad > 1 and total % pad:
        # байт добивки удлиняет base64 на один-два знака: в кратность попадаем коротким доводом от прикидки,
        # стартуя чуть ниже нужного (минус запас на само поле «_» — иначе короткое слово добивалось бы до
        # следующей кратности); обычно это два-три прохода
        start = max(0, (-total % pad) * 3 // 4 - 12)
        for filler in range(start, start + 4 * pad):
            raw, total = _encode(filler)
            if total % pad == 0:
                break
    mac = hmac.new(key, nonce + raw, hashlib.sha256).digest()[:MAC_BYTES]
    return (PREFIX + b64u(raw) + "." + b64u(mac) + "\n").encode()


def unpack(key: bytes, line: bytes | str, *, last_seq: int | None = None, nonce: bytes = b"") -> dict[str, Json]:
    """Разобрать и проверить строку: длина, вид, подпись своим нонсом (`nonce` — СВОЙ; пусто — только для
    первого слова второй стороны), `seq` больше `last_seq`. Ответ — тело с `t`, `seq`, `ts`, без «_».
    Отказ — `EnvelopeError` с кодом. Аргумента времени нет (окна по часам нет с proto 2)."""
    text = line.decode(errors="replace") if isinstance(line, bytes) else line
    text = text.strip()
    if len(text) > MAX_LINE:
        raise EnvelopeError("too_long")
    if not text.startswith(PREFIX) or "." not in text:
        raise EnvelopeError("not_message")
    head, _, tail = text[len(PREFIX):].partition(".")
    try:
        raw = unb64u(head)
        mac = unb64u(tail)
    except (ValueError, TypeError) as e:
        raise EnvelopeError("damaged") from e
    want = hmac.new(key, nonce + raw, hashlib.sha256).digest()[:MAC_BYTES]
    if not hmac.compare_digest(mac, want):
        raise EnvelopeError("signature")
    try:
        # Infinity/NaN — не JSON; число в тысячи цифр и вложенность — отказ разбора: приходит это только со
        # стороны с ключом, но ронять сессию исключением незачем
        data = json.loads(raw.decode(), parse_constant=_reject_constant)
    except (ValueError, RecursionError, UnicodeDecodeError) as e:
        raise EnvelopeError("damaged") from e
    if not isinstance(data, dict) or not isinstance(data.get("t"), str):
        raise EnvelopeError("no_kind")
    try:
        int(data.get("ts") or 0)
        seq = int(data.get("seq") or 0)
    except (TypeError, ValueError, OverflowError) as e:
        raise EnvelopeError("damaged") from e
    if last_seq is not None and seq <= last_seq:
        raise EnvelopeError("replay")
    data.pop("_", None)
    return data


def seq_of(raw: Mapping[str, Json]) -> int:
    """`seq` тела, принятого `unpack` (он число уже проверил тем же приведением): начало счёта повторов сессии."""
    got = raw.get("seq")
    if isinstance(got, bool) or not isinstance(got, (int, str)):
        return 0
    try:
        return int(got or 0)
    except ValueError:
        return 0


def split(blob: str, size: int = CHUNK) -> list[str]:
    """Длинное поле тела — частями не длиннее `size` знаков, не больше `MAX_CHUNKS` (больше —
    `ValueError`): так режутся фиды для шлюза (`lists_part`)."""
    if size <= 0:
        raise ValueError("size")
    parts = [blob[i:i + size] for i in range(0, len(blob), size)] or [""]
    if len(parts) > MAX_CHUNKS:
        raise ValueError("too_many_chunks")
    return parts


def tcp_keepalive(sock: object, *, idle: int = KEEPALIVE_IDLE, interval: int = KEEPALIVE_INTERVAL,
                  count: int = KEEPALIVE_COUNT) -> bool:
    """Включить TCP keepalive на сокете сессии (поток ядра, не прикладной байт: в простое канал шлёт только
    редкую пробу шлюза `ping`/`pong` — `gw/channel/watch.py`); `False` — не вышло (не Linux), сессия работает и так."""
    extra = getattr(sock, "get_extra_info", None)
    raw = extra("socket") if extra is not None else sock
    setsockopt = getattr(raw, "setsockopt", None)
    if setsockopt is None:
        return False
    try:
        setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        for name, val in (("TCP_KEEPIDLE", idle), ("TCP_KEEPINTVL", interval), ("TCP_KEEPCNT", count)):
            opt = getattr(socket, name, None)
            if opt is not None:
                setsockopt(socket.IPPROTO_TCP, opt, int(val))
        return True
    except OSError:
        return False


def _b64len(n: int) -> int:
    """Длина base64url без «=» для `n` байт — счётом, а не кодированием: добивка подбирается в несколько проходов."""
    return (n + 2) // 3 * 4 - (3 - n % 3) % 3 if n else 0


def _reject_constant(name: str) -> object:
    raise ValueError(name)


_B64U: Final = re.compile(r"[A-Za-z0-9_-]*")
