"""crypto.py — примитивы ключа переезда: ключи ящиков из `M`, `Mc`, `Mq`, отпечатки, ящики, аварийный код.

`M` — 16 случайных байт поколения. Ключ SecretBox конвертов под `M` (`K` в пакете, настройка DNS-записи) — растяжка
`BLAKE2b(M)` до 32 байт со своей строкой персонализации: не вывод из пароля, а приведение случайных 128 бит к длине
ключа; перебор — 2¹²⁸.

Точек самого `M` нет: он лежит в двух ящиках. Ящик кода — `SecretBox(ключ из Mc)(M)`, где `Mc` — прямая (второй
сервер — x = 1, аварийный код — x = 255); ящик кворума — `SecretBox(ключ из Mq)(M)`, где `Mq` — многочлен порога
t (второй сервер — x = 1, шлюзы — x = слот + 1). Открытие: t точек → `Mq` → ящик кворума → `M`; точка второго
сервера на прямой кода и код → `Mc` → ящик кода → `M`. Арифметика точек — `common/shamir.py`.

Код — точка x = 255 прямой `Mc`, записанная Crockford base32 с контрольной суммой CRC-12, 7 групп по 4 знака
(`ABCD-EFGH-JKLM-NPQR-STUV-WXYZ-2345`). Ввод прощает руки: регистр, пробелы, дефисы, точки, подчёркивания не
важны, `O` → `0`, `I`/`L` → `1`.

Строки персонализации, длины, алфавит, многочлен суммы и форма ящика (нонс 24 + шифротекст) — те же, что у
выпусков 4.x: по ним второй сервер сверяет отпечатки и открывает ящики. Случайность — параметром (`Rand`):
сборка отдаёт `secrets.token_bytes`, тестам — свою.
"""
from __future__ import annotations

import hashlib
import itertools
from typing import Callable, Final

from nacl.exceptions import CryptoError
from nacl.secret import SecretBox

from awgbot.agent.reserve.pair.keys.model import CODE_X, M_LEN, MF_LEN, RESERVE_X
from awgbot.common import shamir

Rand = Callable[[int], bytes]

_PERSON: Final = b"awgbot-rsv-m-v1"             # ключ конвертов под `M`
_PERSON_Q: Final = b"awgbot-rsv-mq-v1"          # ключ ящика кворума из `Mq`
_PERSON_C: Final = b"awgbot-rsv-mc-v1"          # ключ ящика кода из `Mc`
_PERSON_F: Final = b"awgbot-rsv-mf-v1"          # отпечаток `M`
_PERSON_QF: Final = b"awgbot-rsv-qf-v1"         # отпечаток `Mq`
NONCE_LEN: Final = SecretBox.NONCE_SIZE         # 24
BOX_LEN: Final = NONCE_LEN + M_LEN + SecretBox.MACBYTES   # нонс + M + MAC

ALPHABET: Final = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"     # Crockford base32, как у кода сопряжения
_CODE_GROUPS: Final = 7
_CODE_GROUP: Final = 4
_CODE_CHARS: Final = _CODE_GROUPS * _CODE_GROUP          # 28 знаков × 5 бит = 140 бит
_SUM_BITS: Final = _CODE_CHARS * 5 - M_LEN * 8           # 12 бит контрольной суммы
_DROP: Final = str.maketrans("", "", " \t\n-._")
_FIX: Final = str.maketrans({"O": "0", "I": "1", "L": "1"})
# CRC-12: любой всплеск ошибок до 12 бит подряд ловится — опечатка в одном знаке base32 меняет не больше 5 бит
# подряд; хеш пропускал бы примерно одну из 4096 опечаток, CRC — ни одной одиночной
_CRC_POLY: Final = 0x80F


def _key(secret: bytes, person: bytes) -> bytes:
    if len(secret) != M_LEN:
        raise ValueError("ключ ящика — не 16 байт")
    return hashlib.blake2b(bytes(secret), digest_size=32, person=person).digest()


def box_key(m: bytes) -> bytes:
    """32-байтный ключ конвертов под `M`."""
    return _key(m, _PERSON)


def cbox_key(mc: bytes) -> bytes:
    return _key(mc, _PERSON_C)


def qbox_key(mq: bytes) -> bytes:
    return _key(mq, _PERSON_Q)


def m_print(m: bytes) -> str:
    """Отпечаток `M` — 8 байт SHA-256 (hex): после восстановления из копии номера поколений идут заново и
    совпадают с прежними, а отпечаток — нет. По отпечатку `M` не узнать: 64 бита хеша от 128 случайных бит."""
    if len(m) != M_LEN:
        raise ValueError("мастер-ключ — не 16 байт")
    return hashlib.sha256(_PERSON_F + bytes(m)).digest()[:MF_LEN].hex()


def q_print(mq: bytes) -> str:
    """Отпечаток многочлена ключа кворума — 8 байт SHA-256 от `Mq` (hex)."""
    if len(mq) != M_LEN:
        raise ValueError("ключ кворума — не 16 байт")
    return hashlib.sha256(_PERSON_QF + bytes(mq)).digest()[:MF_LEN].hex()


def seal(key: bytes, plain: bytes, rand: Rand) -> bytes:
    """SecretBox под ключом `key` с нонсом из `rand`: нонс (24) + шифротекст с MAC."""
    return bytes(SecretBox(bytes(key)).encrypt(bytes(plain), rand(NONCE_LEN)))


def unseal(key: bytes, blob: bytes) -> bytes:
    """Открыть SecretBox; не тот ключ или порча — `ValueError`."""
    try:
        return bytes(SecretBox(bytes(key)).decrypt(bytes(blob)))
    except (CryptoError, ValueError, TypeError) as e:
        raise ValueError("ящик не открылся") from e


def seal_m(key: bytes, m: bytes, rand: Rand) -> bytes:
    """Ящик: `M` под ключом ящика."""
    if len(m) != M_LEN:
        raise ValueError("мастер-ключ — не 16 байт")
    return seal(key, m, rand)


def open_m(key: bytes, box: bytes) -> bytes:
    """`M` из ящика; чужой ключ, порча или внутри не 16 байт — `ValueError`."""
    m = unseal(key, box)
    if len(m) != M_LEN:
        raise ValueError("в ящике не мастер-ключ")
    return m


# ── прямая кода и многочлен кворума ──────────────────────────────────────────
def new_line(rand: Rand) -> shamir.Line:
    """Новая прямая аварийного ключа: случайный `Mc` и случайный наклон."""
    return shamir.Line(rand(M_LEN), rand(M_LEN))


def new_poly(t: int, rand: Rand) -> shamir.Poly:
    """Новый многочлен ключа кворума порога `t` (2…254): случайный `Mq` и коэффициенты."""
    if not 2 <= int(t) <= 254:
        raise ValueError("порог — от 2 до 254")
    return shamir.Poly(tuple(rand(M_LEN) for _ in range(int(t))))


def code_of(line: shamir.Line) -> str:
    """Аварийный код прямой — точка x = 255 строкой для человека."""
    return code_encode(line.point(CODE_X)[1])


def by_code(code: str, point: bytes, cbox: bytes) -> bytes:
    """`M` по коду, точке второго сервера на прямой кода и ящику кода. Код не по форме — `CodeForm`; ящик не
    открылся — `ValueError`."""
    if len(point) != M_LEN:
        raise CodeForm("точка не той длины")
    try:
        y = code_decode(code)
    except ValueError as e:
        raise CodeForm(str(e)) from e
    mc = shamir.recover((RESERVE_X, bytes(point)), (CODE_X, y))
    return open_m(cbox_key(mc), cbox)


def by_shares(points: list[tuple[int, bytes]], qbox: bytes, t: int | None = None) -> bytes:
    """`M` по точкам многочлена `Mq` и ящику кворума. Порог известен и точек больше — сборка по ровно t точкам с
    проверкой открытием ящика (MAC); не открылся — следующее сочетание: одна битая точка среди лишних не срывает
    открытие (держателей немного — сочетаний мало). Точки не той длины, с повтором `x`, их меньше двух или меньше
    порога — `CodeForm`; ящик не открылся — `ValueError`."""
    return _found(*_checked(points, t), qbox)[0]


def odd_shares(points: list[tuple[int, bytes]], qbox: bytes, t: int | None = None) -> tuple[int, ...]:
    """`x` точек, не сошедшихся с многочленом, которым открылся ящик кворума (сборка по t точкам из лишних): ключ
    собран без них. Каждая лишняя точка проверяется с t − 1 точками найденного многочлена — дают ли они тот же `Mq`.
    Порог не известен или точек ровно t — сверять не с чем, пусто. Отказы — как у `by_shares`."""
    pts, need = _checked(points, t)
    _m, used = _found(pts, need, qbox)
    del _m
    if len(used) == len(pts):
        return ()
    mq = shamir.recover(used)
    base = used[1:]
    odd: list[int] = []
    for p in pts:
        if p in used:
            continue
        try:
            fits = shamir.recover(base + [p]) == mq
        except ValueError:
            fits = False
        if not fits:
            odd.append(p[0])
    return tuple(odd)


def _checked(points: list[tuple[int, bytes]], t: int | None) -> tuple[list[tuple[int, bytes]], int]:
    pts = [(int(x), bytes(y)) for x, y in points]
    if len(pts) < 2 or any(len(y) != M_LEN for _, y in pts) or len({x for x, _ in pts}) != len(pts):
        raise CodeForm("точки не по форме")
    if any(not 1 <= x <= 255 for x, _ in pts):
        raise CodeForm("точка вне 1…255")
    need = int(t or 0)
    if need and len(pts) < need:
        raise CodeForm("точек меньше порога")
    return pts, need


def _found(pts: list[tuple[int, bytes]], need: int, qbox: bytes) -> tuple[bytes, list[tuple[int, bytes]]]:
    """(`M`, точки многочлена, которым открылся ящик); не открылся ни одним сочетанием — `ValueError`."""
    if need < 2 or len(pts) == need:
        return open_m(qbox_key(shamir.recover(pts)), qbox), pts
    for combo in itertools.combinations(pts, need):
        try:
            return open_m(qbox_key(shamir.recover(list(combo))), qbox), list(combo)
        except ValueError:
            continue
    raise ValueError("ящик не открылся ни одним сочетанием точек")


class CodeForm(ValueError):
    """Код или точки не по форме (не «не тот ключ»)."""


# ── аварийный код: base32 с контрольной суммой ───────────────────────────────
def _sum(y: bytes) -> int:
    """CRC-12 над битами точки, старшим битом вперёд."""
    n = int.from_bytes(y, "big")
    crc = 0
    for i in range(len(y) * 8 - 1, -1, -1):
        bit = (n >> i) & 1
        top = (crc >> (_SUM_BITS - 1)) & 1
        crc = (crc << 1) & ((1 << _SUM_BITS) - 1)
        if top ^ bit:
            crc ^= _CRC_POLY
    return crc


def code_encode(y: bytes) -> str:
    """16 байт точки → `ABCD-EFGH-…` (7 групп по 4 знака)."""
    if len(y) != M_LEN:
        raise ValueError("точка кода — не 16 байт")
    n = (int.from_bytes(y, "big") << _SUM_BITS) | _sum(y)
    chars = []
    for _ in range(_CODE_CHARS):
        chars.append(ALPHABET[n & 31])
        n >>= 5
    s = "".join(reversed(chars))
    return "-".join(s[i:i + _CODE_GROUP] for i in range(0, _CODE_CHARS, _CODE_GROUP))


def normalize(text: str) -> str | None:
    """Ввод человека → 28 знаков алфавита или `None` (не тот формат)."""
    s = str(text or "").upper().translate(_DROP).translate(_FIX)
    if len(s) != _CODE_CHARS or any(ch not in ALPHABET for ch in s):
        return None
    return s


def code_decode(text: str) -> bytes:
    """Строка кода → 16 байт точки; не тот формат или не сошлась сумма — `ValueError`."""
    s = normalize(text)
    if s is None:
        raise ValueError("код — не 7 групп по 4 знака")
    n = 0
    for ch in s:
        n = (n << 5) | ALPHABET.index(ch)
    got, body = n & ((1 << _SUM_BITS) - 1), n >> _SUM_BITS
    y = body.to_bytes(M_LEN, "big")
    if got != _sum(y):
        raise ValueError("контрольная сумма кода не сошлась")
    return y


def code_ok(text: str) -> bool:
    try:
        code_decode(text)
    except ValueError:
        return False
    return True


__all__ = ["ALPHABET", "BOX_LEN", "CodeForm", "NONCE_LEN", "Rand", "box_key", "by_code", "by_shares", "cbox_key",
           "code_decode", "code_encode", "code_of", "code_ok", "m_print", "new_line", "new_poly", "normalize",
           "odd_shares", "open_m", "q_print", "qbox_key", "seal", "seal_m", "unseal"]
