"""result.py — исход помощников локальной сети: коды причин и строки итога типами.

Помощники говорят строками: причина отказа — `ОШИБКА[код]: слова` (`core/os/scriptout.py`).
Помощник своих списков о каждом названном домене печатает строку «`<домен>: <что стало>`»
(«добавлен», «убран», «уже в списке», «в списках нет», «не похоже на домен, пропущен»,
«это адрес самого сервера AWG — …»), после полного списка — счёт «свои списки: N в туннель,
M напрямую», о наполнении набора — «  `<домен>` → N адрес(а) в наборе `<набор>`»; «без
изменений» — строкой «свои списки без изменений». Помощник записей сервисов: «записи SMB …
без изменений» — записи не тронуты, иначе — применены или сняты. Служба хоста читает только
эти формы (домен в них бывает моноширинным — `<code>`, если помощника так попросили).

Правка доменами (`add`, `ru`, `del`) строки «без изменений» не печатает: списки не
переписаны, когда ни один домен не добавлен и не убран, — это и есть «без изменений».

Помощник списков копит отказы частей и выходит с кодом 1 после всех: исход несёт код
первой отказавшей части по порядку вывода; что встало, а что нет, — `lan.lists_state`.
"""
from __future__ import annotations

import logging
import re
from typing import Final, Mapping, cast

from awgbot.core.lan.model import DOMAINS, DomainEdit, DomainFill, DomainHow, DomainItem, DomainOutcome, ListsHow
from awgbot.core.model import Ran, Why
from awgbot.core.os import scriptout
from awgbot.core.os.host import Done

log = logging.getLogger("awgbot.core")

_FIRST: Final = re.compile(r"ОШИБКА\[([a-z][a-z0-9_]{0,31})\]")
_OUTCOMES: Final[Mapping[str, DomainOutcome]] = {
    "добавлен": "added", "убран": "removed", "уже в списке": "present", "в списках нет": "absent",
    "не похоже на домен, пропущен": "not_domain", "это адрес самого сервера AWG": "server"}
_ITEM: Final = re.compile(r"^(?:<code>)?([^\s:<>]{1,253})(?:</code>)?: (" + "|".join(map(re.escape, _OUTCOMES))
                          + r")(?=$|\s)", re.M)
_COUNTS: Final = re.compile(r"^свои списки: ([0-9]{1,9}) в туннель, ([0-9]{1,9}) напрямую", re.M)
_FILLED: Final = re.compile(r"^\s+(?:<code>)?([^\s<>]{1,253})(?:</code>)? → ([0-9]{1,9}) адрес\(а\) в наборе "
                            r"(lan_vpn4|lan_ru4)\b", re.M)
SAME_LISTS: Final = re.compile(r"^свои списки без изменений\s*$", re.M)
SAME_SERVICES: Final = re.compile(r"^записи SMB\b.*без изменений\s*$", re.M)   # «записи SMB … без изменений»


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


def domain_ran(done: Done | None, same: re.Pattern[str], *, where: str, edit: bool = False) -> Ran[DomainHow]:
    """Исход правки списков или записей: код 0 и строка «без изменений» (`same`) — `same`, иначе
    `done`. `edit` — правка доменами: ни один домен не добавлен и не убран — тоже `same`."""
    if done is None:
        return scriptout.timed_out()
    if done.code != 0:
        return scriptout.refused(scriptout.why_of(done.out + "\n" + done.err, where=where),
                                 text=done.err.strip() or done.out)
    untouched = same.search(done.out) is not None
    if edit and not untouched:
        untouched = not any(_OUTCOMES[word] in ("added", "removed") for _d, word in _ITEM.findall(done.out))
    how: DomainHow = "same" if untouched else "done"
    both = "\n".join(x for x in (done.out, done.err) if x)
    return scriptout.ok(how, warns=scriptout.warns_of(both, where=where), text=done.out)


def edit_of(done: Done | None, ran: Ran[DomainHow], own: tuple[int, int]) -> DomainEdit:
    """Построчный итог правки своих списков из вывода помощника. Счёт списков — из строки
    счёта; её нет (правка доменами её не печатает) — `own`: записи файлов своих списков."""
    out = done.out if done is not None else ""
    items = tuple(DomainItem(d, _OUTCOMES[w]) for d, w in _ITEM.findall(out))[:DOMAINS]
    counts = _COUNTS.findall(out)
    vpn, ru = (int(counts[-1][0]), int(counts[-1][1])) if counts else own
    filled = tuple(DomainFill(d, "vpn" if s == "lan_vpn4" else "ru", int(n))
                   for d, n, s in _FILLED.findall(out))[:DOMAINS]
    return DomainEdit(items=items, vpn=vpn, ru=ru, filled=filled, changed=ran.end == "ok" and ran.how == "done")


__all__ = ["SAME_LISTS", "SAME_SERVICES", "first_why", "lists_ran", "domain_ran", "edit_of"]
