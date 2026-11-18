"""token.py — общий кадр строковых токенов: команда подключения шлюза (`AWGJ1.…`,
`wire/gwchan/jointoken.py`) и приглашение в пару серверов (`AWGP1.…`, `wire/pair`, область резерва).

Кадр: `<ПРЕФИКС><base64url без «=»>` от тела и контрольной суммы BLAKE2b (4 байта) тела; первый байт тела
— версия формата; base64 кадра — от 40 до 400 знаков (короче или длиннее — не токен: `unwrap` — `damaged`,
`find` такого не находит). Общие куски тела — выпуск X.Y.Z.P (4 байта, P = 0 — без хотфикса), хост длиной и не
длиннее 63 байт `[A-Za-z0-9.-]`, базовая обфускация линка Jc, Jmin, Jmax, S1–S4 (по байту), H1–H4
(границы, uint32 big-endian). Поля и порядок — в модулях видов; здесь — кадр и общие куски. Двоичная
запись не меняется с 4.2.0: установщик на bash (`install/awg-bot-install.sh`, `join_parse`) читает токен по
тем же смещениям.

Отказ разбора — код (`TokenWhy`), не текст: слова говорит показ (`render`) или установщик.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import struct
from dataclasses import dataclass
from typing import Final, Literal

FORMAT: Final = 1
SUM: Final = 4                          # байт контрольной суммы
OBF_LEN: Final = 3 + 4 + 32             # Jc, Jmin, Jmax; S1–S4; H1–H4
HOST_MAX: Final = 63
_HOST_RE: Final = re.compile(r"[A-Za-z0-9.-]{1,63}\Z")
_B64: Final = re.compile(r"[A-Za-z0-9_-]{40,400}")
_VERSION: Final = re.compile(r"[0-9]{1,3}(\.[0-9]{1,3}){2,3}")

# not_ours — не тот префикс (это не токен этого вида); damaged — порча (сумма, длина, поля);
# newer — другая версия формата; version — выпуск не по форме X.Y.Z[.P]; host — хост не по форме;
# key — ключ не 32 байта
TokenWhy = Literal["not_ours", "damaged", "newer", "version", "host", "key"]


class TokenError(ValueError):
    """Токен не собран или не разобран: `why` — код."""

    def __init__(self, why: TokenWhy) -> None:
        super().__init__(why)
        self.why: TokenWhy = why


@dataclass(frozen=True)
class Obf:
    """Базовая обфускация линка в токене: H1–H4 — парами границ."""
    jc: int
    jmin: int
    jmax: int
    s: tuple[int, int, int, int]
    h: tuple[tuple[int, int], tuple[int, int], tuple[int, int], tuple[int, int]]


def version_bytes(version: str) -> bytes:
    """Выпуск «X.Y.Z» или «X.Y.Z.P» (числа 0…255, только цифры и точки: без «v», пробелов и знаков) — 4 байтами;
    не по форме — `TokenError("version")`."""
    if not isinstance(version, str) or _VERSION.fullmatch(version) is None:
        raise TokenError("version")
    parts = [int(x) for x in version.split(".")]
    if any(p > 255 for p in parts):
        raise TokenError("version")
    parts += [0] * (4 - len(parts))
    return bytes(parts)


def version_str(raw: bytes) -> str:
    """4 байта выпуска — строкой (P = 0 не пишется)."""
    x, y, z, p = raw
    return f"{x}.{y}.{z}" + (f".{p}" if p else "")


def host_ok(host: object) -> bool:
    return isinstance(host, str) and _HOST_RE.match(host) is not None


def pack_host(host: str) -> bytes:
    """Хост длиной и байтами; не по форме — `TokenError("host")`."""
    if not host_ok(host):
        raise TokenError("host")
    raw = host.encode("ascii")
    return struct.pack(">B", len(raw)) + raw


def unpack_host(body: bytes, p: int) -> tuple[str, int]:
    """Хост с позиции `p` и позиция за ним; не по форме — `TokenError("damaged")`."""
    try:
        hlen = body[p]
        host = body[p + 1:p + 1 + hlen].decode("ascii")
    except (IndexError, UnicodeDecodeError) as e:
        raise TokenError("damaged") from e
    if len(host) != hlen:
        raise TokenError("damaged")
    return host, p + 1 + hlen


def pack_obf(obf: Obf) -> bytes:
    try:
        return (struct.pack(">BBB", obf.jc, obf.jmin, obf.jmax) + struct.pack(">BBBB", *obf.s)
                + b"".join(struct.pack(">II", lo, hi) for lo, hi in obf.h))
    except struct.error as e:
        raise TokenError("damaged") from e


def unpack_obf(body: bytes, p: int) -> tuple[Obf, int]:
    if len(body) < p + OBF_LEN:
        raise TokenError("damaged")
    jc, jmin, jmax = body[p:p + 3]
    s1, s2, s3, s4 = body[p + 3:p + 7]
    q = p + 7
    h1, h2, h3, h4 = (struct.unpack(">II", body[q + 8 * i:q + 8 * i + 8]) for i in range(4))
    return Obf(jc, jmin, jmax, (s1, s2, s3, s4), (h1, h2, h3, h4)), p + OBF_LEN


def obfuscation(obf: Obf) -> dict[str, str]:
    """Jc…H4 строками — как их пишет скрипт линка (H — «нижняя-верхняя»)."""
    out = {"Jc": str(obf.jc), "Jmin": str(obf.jmin), "Jmax": str(obf.jmax)}
    for i, v in enumerate(obf.s, 1):
        out[f"S{i}"] = str(v)
    for i, (lo, hi) in enumerate(obf.h, 1):
        out[f"H{i}"] = f"{lo}-{hi}"
    return out


def wrap(prefix: str, body: bytes) -> str:
    """Тело → `<prefix><base64url без «=»>` тела и его суммы."""
    return prefix + base64.urlsafe_b64encode(body + _sum(body)).decode().rstrip("=")


def unwrap(prefix: str, text: str, *, min_body: int) -> bytes:
    """Строка → тело с проверенной суммой и версией формата. Отказы — `TokenError`: `not_ours`, `damaged`,
    `newer`."""
    s = str(text or "").strip()
    if not s.startswith(prefix):
        raise TokenError("not_ours")
    b64 = s[len(prefix):]
    if _B64.fullmatch(b64) is None:
        raise TokenError("damaged")
    try:
        raw = base64.urlsafe_b64decode(b64 + "=" * (-len(b64) % 4))
    except (ValueError, TypeError) as e:
        raise TokenError("damaged") from e
    if len(raw) < min_body + SUM:
        raise TokenError("damaged")
    body, got = raw[:-SUM], raw[-SUM:]
    if not hmac.compare_digest(_sum(body), got):
        raise TokenError("damaged")
    if body[0] != FORMAT:
        raise TokenError("newer")
    return body


def find(prefix: str, text: str) -> str:
    """Первая строка вида `<prefix>…` в тексте; нет — пусто."""
    m = re.search(re.escape(prefix) + _B64.pattern, str(text or ""))
    return m.group(0) if m else ""


def _sum(body: bytes) -> bytes:
    return hashlib.blake2b(body, digest_size=SUM).digest()
