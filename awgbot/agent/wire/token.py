"""token.py — общий кадр строковых токенов: команда подключения шлюза (`AWGJ1.…`,
`wire/gwchan/jointoken.py`) и приглашение в пару серверов (`AWGP1.…`, `wire/pair`, область резерва).

Кадр: `<ПРЕФИКС><base64url без «=»>` от тела и контрольной суммы BLAKE2b (4 байта) тела; первый байт тела
— версия формата. Общие куски тела — выпуск X.Y.Z.P (4 байта, P = 0 — без хотфикса), хост длиной и не
длиннее 63 байт `[A-Za-z0-9.-]`, базовая обфускация линка Jc, Jmin, Jmax, S1–S4 (по байту), H1–H4
(границы, uint32 big-endian). Поля и порядок — в модулях видов; здесь — кадр и общие куски. Двоичная
запись не меняется с 4.2.0: установщик на bash (`install/awg-bot-install.sh`, `join_parse`) читает токен по
тем же смещениям.

Отказ разбора — код (`TokenWhy`), не текст: слова говорит показ (`render`) или установщик.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

FORMAT: Final = 1
SUM: Final = 4                          # байт контрольной суммы
OBF_LEN: Final = 3 + 4 + 32             # Jc, Jmin, Jmax; S1–S4; H1–H4
HOST_MAX: Final = 63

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
    """Выпуск «X.Y.Z» или «X.Y.Z.P» — 4 байтами; не по форме — `TokenError("version")`."""
    ...


def version_str(raw: bytes) -> str:
    """4 байта выпуска — строкой (P = 0 не пишется)."""
    ...


def host_ok(host: object) -> bool:
    ...


def pack_host(host: str) -> bytes:
    """Хост длиной и байтами; не по форме — `TokenError("host")`."""
    ...


def unpack_host(body: bytes, p: int) -> tuple[str, int]:
    """Хост с позиции `p` и позиция за ним; не по форме — `TokenError("damaged")`."""
    ...


def pack_obf(obf: Obf) -> bytes:
    ...


def unpack_obf(body: bytes, p: int) -> tuple[Obf, int]:
    ...


def obfuscation(obf: Obf) -> dict[str, str]:
    """Jc…H4 строками — как их пишет скрипт линка (H — «нижняя-верхняя»)."""
    ...


def wrap(prefix: str, body: bytes) -> str:
    """Тело → `<prefix><base64url без «=»>` тела и его суммы."""
    ...


def unwrap(prefix: str, text: str, *, min_body: int) -> bytes:
    """Строка → тело с проверенной суммой и версией формата. Отказы — `TokenError`: `not_ours`, `damaged`,
    `newer`."""
    ...


def find(prefix: str, text: str) -> str:
    """Первая строка вида `<prefix>…` в тексте; нет — пусто."""
    ...
