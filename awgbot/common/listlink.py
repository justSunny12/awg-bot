"""
listlink.py — грамматика ссылок на экран «весь список»: параметр /start.

    list-<вид>[-<ref>][-n]
    ref: десятичное число (слот, ≤ 10⁶) или ключ снимка события [a-z0-9]{10}
    -n : открыть новым сообщением (ссылка из уведомления или следа события)

Вид — короткое имя [a-z]{2,10}; какие виды есть и кому они видны, знает
реестр экранов-списков (bot/lists). Самый длинный параметр — 28 знаков из 64,
алфавит Telegram [A-Za-z0-9_-]. Разбор — одной регуляркой: параметр /start —
ввод человека, всё, что не по грамматике, — не наша ссылка.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

PREFIX = "list-"
REF_MAX = 10 ** 6
# ref — число до семи цифр или ключ снимка ровно в десять знаков: десять цифр
# подряд — ключ (первая ветка их не берёт)
_RE = re.compile(r"list-(?P<kind>[a-z]{2,10})(?:-(?P<ref>[0-9]{1,7})|-(?P<key>[a-z0-9]{10}))?(?P<new>-n)?")


@dataclass(frozen=True)
class Link:
    kind: str
    ref: int = 0
    key: str = ""
    new: bool = False


def build(kind: str, ref: int = 0, key: str = "", new: bool = False) -> str:
    """Параметр /start для вида: ref — слот (0 — без него), key — ключ снимка."""
    out = PREFIX + kind
    if key:
        out += "-" + key
    elif ref:
        out += f"-{int(ref)}"
    return out + ("-n" if new else "")


def parse(payload: str) -> Link | None:
    m = _RE.fullmatch(payload or "")
    if m is None:
        return None
    ref = int(m.group("ref") or 0)
    if m.group("ref") is not None and not 0 < ref <= REF_MAX:
        return None
    return Link(kind=m.group("kind"), ref=ref, key=m.group("key") or "", new=bool(m.group("new")))


def is_list(payload: str) -> bool:
    return parse(payload) is not None


# Ключ снимка — номером метки ссылки шаблона события: метка несёт число (`вид:число`, render/events), а
# ключ — десять знаков [a-z0-9]; основание 36 обратимо, единица сверху — чтобы ключ из одних нулей не стал
# нулём («ссылки нет»). Наибольший номер — 36¹⁰, меньше 2⁶³.
_KEY = re.compile(r"[a-z0-9]{10}")
_KEY_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyz"
_KEY_SPAN = 36 ** 10


def snap_ref(key: str) -> int:
    """Номер метки ссылки на снимок по его ключу; ключ не по форме — 0 (ссылки нет)."""
    return int(key, 36) + 1 if _KEY.fullmatch(key or "") else 0


def snap_key(ref: int) -> str:
    """Ключ снимка по номеру метки (обратное `snap_ref`); номер не из ключа — пусто."""
    n = int(ref) - 1
    if not 0 <= n < _KEY_SPAN:
        return ""
    out = ""
    for _ in range(10):
        n, d = divmod(n, 36)
        out = _KEY_ALPHABET[d] + out
    return out
