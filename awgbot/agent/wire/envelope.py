"""envelope.py — конверт GL1: строка на сообщение, подпись нонсом получателя, добивка длины.

Общий трём каналам внутри своих линков — канал конфигурации сервер ↔ шлюз (`wire/gwchan`), канал пары
серверов и гостевой канал (`wire/pair`, область резерва). Формат не меняется с 4.2.0 (эталон
`tests/wire/kinds.json`, блок `envelope`, сверка с тегом — байт в байт):

    GL1:<base64url(JSON)>.<base64url(HMAC-SHA256[:20])>\\n
    JSON: {"t": <вид>, "seq": <номер в сессии>, "ts": <unix, справочно>, "_": <добивка>?, …поля вида…}

Повтор отсекают нонсы сессии и `seq`, часы в проверку не входят: `hello` подписан без нонса, каждое
следующее слово — нонсом ПОЛУЧАТЕЛЯ. Добивка — поле «_» из пробелов внутри подписанного тела: длина
строки доводится до кратности (`PAD_SNAP`, `PAD_DELTA`). Шифрование даёт линк, здесь его нет.

Решений здесь нет: что слать, кому и когда — модули каналов. Перечень видов и полей — словари каналов
(`wire/gwchan/kinds.py`, словари `wire/pair`); конверт тело не читает, кроме `t`, `seq`, `ts`, «_».
"""
from __future__ import annotations

from typing import Final, Literal, Mapping

PREFIX: Final = "GL1:"
PROTO: Final = 2                        # поле `proto` первого слова; номер конверта не менялся с 4.2.0
NONCE_BYTES: Final = 16
MAX_LINE: Final = 256 * 1024            # знаков строки — длиннее не разбирается
PAD_SNAP: Final = 512                   # кратность добивки снимка и документа
PAD_DELTA: Final = 256                  # кратность добивки дельты снимка и слова взгляда кворума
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
    ...


def new_nonce() -> bytes:
    """Нонс сессии: `NONCE_BYTES` случайных байт."""
    ...


def nonce_b64(nonce: bytes) -> str:
    """Нонс полем слова: base64url без «=»."""
    ...


def nonce_from(text: object) -> bytes:
    """Нонс из поля слова; не по форме — `EnvelopeError("damaged")`."""
    ...


def b64u(data: bytes) -> str:
    """base64url без «=» (общий вид двоичного в полях всех трёх каналов и в токене `GW1`)."""
    ...


def unb64u(text: str) -> bytes:
    """Обратное `b64u`; не по форме — `ValueError`."""
    ...


def pack(key: bytes, kind: str, body: Mapping[str, Json] | None = None, *, seq: int = 0, pad: int = 0,
         now: float | None = None, nonce: bytes = b"") -> bytes:
    """Одно слово строкой с переводом строки: тело + `t`, `seq`, `ts`; добивка до кратности `pad` (0 — без
    добивки) — полем «_» внутри подписанного тела; подпись HMAC-SHA256 над `nonce + тело`, первые
    `MAC_BYTES`. `nonce` — нонс ПОЛУЧАТЕЛЯ; пусто — только у первого слова стороны."""
    ...


def unpack(key: bytes, line: bytes | str, *, last_seq: int | None = None, nonce: bytes = b"") -> dict[str, Json]:
    """Разобрать и проверить строку: длина, вид, подпись своим нонсом (`nonce` — СВОЙ; пусто — только для
    первого слова второй стороны), `seq` больше `last_seq`. Ответ — тело с `t`, `seq`, `ts`, без «_».
    Отказ — `EnvelopeError` с кодом. Аргумента времени нет (окна по часам нет с proto 2)."""
    ...


def split(blob: str, size: int = CHUNK) -> list[str]:
    """Длинное поле тела — частями не длиннее `size` знаков, не больше `MAX_CHUNKS` (больше —
    `ValueError`): так режутся фиды для шлюза (`lists_part`)."""
    ...


def tcp_keepalive(sock: object, *, idle: int = KEEPALIVE_IDLE, interval: int = KEEPALIVE_INTERVAL,
                  count: int = KEEPALIVE_COUNT) -> bool:
    """Включить TCP keepalive на сокете сессии (поток ядра, не прикладной байт: в простое канал сам не
    шлёт ничего); `False` — не вышло (не Linux), сессия работает и так."""
    ...
