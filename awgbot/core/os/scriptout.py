"""scriptout.py — исход скрипта поставки и шага службы хоста типом `Ran[H]`.

Скрипты (`install/*.sh`) говорят с тем, кто их запустил, строками трёх видов:
- причина отказа — код в скобках сразу после слова `ОШИБКА` (с отступом, с меткой впереди —
  `[resolver:ОШИБКА[no_addrs]] …`): `ОШИБКА[link_down]: линк пары не поднялся`;
- предупреждение удавшегося прогона — код после `ВНИМАНИЕ` или после `!` метки скрипта
  (`[awg:![dkms_remove]] …`);
- итог режима — `имя: слово` (`link: restarted`, `uplink: refused`): слово уже код.
Служба хоста читает только коды и слово итога и сверяет их с перечнями договора
(`core/model.py::Why`, `Warn`, варианты `how` операции); слова после кода — человеку у
терминала, они идут в `Ran.text` хвостом вывода без ключей. Таблицы «слова → код» нет:
строка без кода или код вне перечня — `why="unknown"` и строка журнала службы хоста.
"""
from __future__ import annotations

import logging
import re
from typing import Collection, Final, Mapping, TypeVar, cast, get_args

from awgbot.core.model import WARNS, Ran, Warn, Why
from awgbot.core.os.host import Done, tail

log = logging.getLogger("awgbot.core")

H = TypeVar("H")

ERROR: Final = "ОШИБКА"           # слово причины отказа
WARNING: Final = "ВНИМАНИЕ"       # слово предупреждения
WHYS: Final[frozenset[str]] = frozenset(get_args(Why))
WARN_CODES: Final[frozenset[str]] = frozenset(get_args(Warn))
_CODE: Final = re.compile(r"(ОШИБКА|ВНИМАНИЕ|!)\[([a-z][a-z0-9_]{0,31})\]")


def why_of(text: str, *, where: str = "") -> Why:
    """Код причины отказа: последняя строка с кодом после `ОШИБКА`. Нет такой строки или
    код вне перечня — `unknown` (строка журнала: скрипт не назвал причину кодом)."""
    found: str | None = None
    for word, code in _CODE.findall(text or ""):
        if word == ERROR:
            found = code
    if found is not None and found in WHYS:
        return cast(Why, found)
    log.warning("%s: причина отказа без кода из перечня (%s)", where or "скрипт", found or "кода нет")
    return "unknown"


def warns_of(text: str, *, where: str = "") -> tuple[Warn, ...]:
    """Коды предупреждений по порядку, без повторов, не больше `WARNS`; код вне перечня —
    строка журнала, в исход он не идёт."""
    out: list[Warn] = []
    for word, code in _CODE.findall(text or ""):
        if word == ERROR:
            continue
        if code not in WARN_CODES:
            log.warning("%s: предупреждение с кодом вне перечня (%s)", where or "скрипт", code)
            continue
        if code not in out and len(out) < WARNS:
            out.append(cast(Warn, code))
    return tuple(out)


def word_of(text: str, label: str) -> str | None:
    """Слово последней строки итога `<label>: <слово>`; нет такой строки — `None`."""
    prefix = f"{label}: "
    for line in reversed((text or "").splitlines()):
        line = line.strip()
        if line.startswith(prefix):
            return line[len(prefix):].strip() or None
    return None


def ok(how: H, *, warns: tuple[Warn, ...] = (), text: str = "") -> Ran[H]:
    return Ran("ok", how=how, warns=warns, text=tail(text))


def refused(why: Why, *, text: str = "") -> Ran[H]:
    return Ran("refused", why=why, text=tail(text))


def timed_out(text: str = "") -> Ran[H]:
    """Исполнитель снят службой хоста по её сроку: что успел — осталось на хосте."""
    return Ran("timeout", text=tail(text))


def ran(done: Done, *, label: str, hows: Collection[H] | Mapping[str, H], where: str = "",
        accept: Collection[int] = (0,)) -> Ran[H]:
    """Исход прогона скрипта по его итогу: код из `accept` и слово итога `<label>: …` из
    `hows` — `ok` с предупреждениями; иначе — `refused` с кодом причины. Слово итога вне
    перечня или его нет при удаче — `refused{unknown}` и строка журнала: исход не назван.
    `hows` — перечень слов или словарь «слово итога → вариант `how`»."""
    both = "\n".join(x for x in (done.out, done.err) if x)
    shown = done.err.strip() or done.out
    if done.code in accept:
        said = word_of(done.out, label) or word_of(done.err, label)
        how = _how(said, hows)
        if how is not None:
            return ok(how, warns=warns_of(both, where=where or label), text=done.out)
        log.warning("%s: итог «%s: %s» вне перечня операции", where or label, label, said or "—")
        return refused("unknown", text=shown)
    return refused(why_of(both, where=where or label), text=shown)


def _how(said: str | None, hows: Collection[H] | Mapping[str, H]) -> H | None:
    if said is None:
        return None
    if isinstance(hows, Mapping):
        return hows.get(said)
    for how in hows:
        if how == said:
            return how
    return None
