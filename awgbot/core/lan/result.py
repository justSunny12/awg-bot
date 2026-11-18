"""result.py — исход помощников локальной сети: коды причин и строки итога типами.

Помощники говорят строками: причина отказа — `ОШИБКА[код]: слова` (`core/os/scriptout.py`);
помощник своих списков о каждом названном домене — меткой впереди
(`[added] домен: добавлен`, `[removed]`, `[present]`, `[absent]`, `[not_domain]`, `[server]`),
счёт списков — `[counts] vpn=N ru=M …`, адреса в наборе — `[filled] домен vpn N …`, «без
изменений» — итогом `domain: same`; помощник записей — итогом `svc: done | same`. Слова после
меток — человеку у терминала; служба хоста читает только метки и числа.

Помощник списков копит отказы частей и выходит с кодом 1 после всех: исход несёт код
первой отказавшей части по порядку вывода; что встало, а что нет, — `lan.lists_state`.
"""
from __future__ import annotations

import logging
import re
from typing import Final, cast

from awgbot.core.lan.model import DOMAINS, DomainEdit, DomainFill, DomainHow, DomainItem, DomainOutcome, ListsHow
from awgbot.core.model import Ran, Why
from awgbot.core.os import scriptout
from awgbot.core.os.host import Done

log = logging.getLogger("awgbot.core")

_FIRST: Final = re.compile(r"ОШИБКА\[([a-z][a-z0-9_]{0,31})\]")
_ITEM: Final = re.compile(r"^\[(added|removed|present|absent|not_domain|server)\] ([^\s:]{1,253})", re.M)
_COUNTS: Final = re.compile(r"^\[counts\] vpn=([0-9]{1,9}) ru=([0-9]{1,9})", re.M)
_FILLED: Final = re.compile(r"^\[filled\] (\S{1,253}) (vpn|ru) ([0-9]{1,9})", re.M)


def first_why(text: str, *, where: str) -> Why:
    """Код первой отказавшей части; нет кода из перечня — `unknown` и строка журнала."""
    found = _FIRST.search(text or "")
    if found is not None and found.group(1) in scriptout.WHYS:
        return cast(Why, found.group(1))
    log.warning("%s: причина отказа без кода из перечня (%s)", where, found.group(1) if found else "кода нет")
    return "unknown"


def lists_ran(done: Done | None, *, where: str) -> Ran[ListsHow]:
    if done is None:
        return scriptout.timed_out()
    if done.code == 0:
        how: ListsHow = "done"
        both = "\n".join(x for x in (done.out, done.err) if x)
        return scriptout.ok(how, warns=scriptout.warns_of(both, where=where), text=done.out)
    return scriptout.refused(first_why(done.err + "\n" + done.out, where=where), text=done.err.strip() or done.out)


def domain_ran(done: Done | None, label: str, *, where: str) -> Ran[DomainHow]:
    """Исход правки списков или записей: код 0 и итог `<label>: same` — `same`, иначе `done`."""
    if done is None:
        return scriptout.timed_out()
    if done.code != 0:
        return scriptout.refused(scriptout.why_of(done.out + "\n" + done.err, where=where),
                                 text=done.err.strip() or done.out)
    said = scriptout.word_of(done.out, label)
    how: DomainHow = "same" if said == "same" else "done"
    both = "\n".join(x for x in (done.out, done.err) if x)
    return scriptout.ok(how, warns=scriptout.warns_of(both, where=where), text=done.out)


def edit_of(done: Done | None, ran: Ran[DomainHow]) -> DomainEdit:
    """Построчный итог правки своих списков из вывода помощника."""
    out = done.out if done is not None else ""
    items = tuple(DomainItem(d, cast(DomainOutcome, k)) for k, d in _ITEM.findall(out))[:DOMAINS]
    counts = _COUNTS.findall(out)
    vpn, ru = (int(counts[-1][0]), int(counts[-1][1])) if counts else (0, 0)
    filled = tuple(DomainFill(d, "vpn" if s == "vpn" else "ru", int(n)) for d, s, n in _FILLED.findall(out))[:DOMAINS]
    return DomainEdit(items=items, vpn=vpn, ru=ru, filled=filled, changed=ran.end == "ok" and ran.how == "done")


__all__ = ["first_why", "lists_ran", "domain_ran", "edit_of"]
