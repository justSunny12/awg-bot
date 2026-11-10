"""hostfacts.py — факты о хосте, на которые отвечает только программа с правами:
вердикт SMART диска, слово питания платы, модуль ядра AWG; и уборка прежних
сборок модуля ядра.

Программы запускает core (`host.*`); здесь — просьба и перевод ответа для
прежнего кода. Отказ core при чтении (недоступна, занята, программа не
ответила в срок, вывод не по форме) — «не узнать»: `None`, как прежде при
отказе самой программы, а не отрицательный факт. «Не узнать» отличимо и от
«нечем посмотреть» (тоже `None`): отказы считаются (`refusals`), и вызывающий,
который держит ответы в кэше, неузнанное туда не кладёт.

Гостевой экземпляр core хоста не зовёт: чтения у него — «не узнать», уборка
сборок — отказ словами.
"""
from __future__ import annotations

import logging
import threading
from typing import Any, Callable, TypeVar

from awgbot.common import config
from awgbot.proto.errors import RemoteError

log = logging.getLogger("awgbot.hostfacts")

T = TypeVar("T")

GUEST_REFUSED = "гостевой экземпляр сборками модуля ядра хоста не управляет"

_lock = threading.Lock()
_refusals = 0


def refusals() -> int:
    """Сколько чтений осталось без ответа с начала процесса. Счёт вырос за
    время опроса — среди ответов есть «не узнать»: в кэш их класть нельзя,
    иначе отказ службы хоста на секунды превратится в пустую строку на часы."""
    with _lock:
        return _refusals


def _host() -> Any:
    from awgbot.infra import coreclient
    return coreclient.host()


def _words(what: str, e: Exception) -> str:
    """Отказ core словами: общее начало и, если отказала программа, её имя и хвост вывода."""
    from awgbot.infra import corewords
    text = corewords.refusal(what, e)
    data = getattr(e, "data", None) or {}
    cmd, tail = data.get("cmd"), data.get("tail")
    if cmd:
        text += f" — {cmd}" + (f": {tail}" if tail else "")
    return text


def _read(what: str, call: Callable[[], T]) -> T | None:
    """Чтение у core; отказ — `None` и отметка в счёте отказов. Ветка гостя — у вызывающих, до обращения."""
    global _refusals
    try:
        return call()
    except RemoteError as e:
        said = _words(what, e)
    except ValueError as e:                              # аргумент не по договору — до соединения
        said = f"{what}: {e}"
    with _lock:
        _refusals += 1
    log.debug("%s", said)
    return None


def smart(dev: str) -> str | None:
    """Вердикт SMART диска: "OK" / "FAIL"; `None` — вердикта нет (`smartctl` не
    стоит, устройство SMART не отдаёт) или не узнать."""
    if config.GUEST:
        return None
    got = _read("вердикт SMART", lambda: _host().smart(str(dev)))
    return None if got is None else str(got)


def throttled() -> int | None:
    """Слово питания платы от `vcgencmd`; `None` — программы нет или не узнать."""
    if config.GUEST:
        return None
    got = _read("питание платы", lambda: _host().throttled())
    return None if got is None else int(got)


def awg_module() -> tuple[str, str] | None:
    """(version, srcversion) модуля amneziawg на диске; обе пусты — модуля нет;
    `None` — не узнать."""
    if config.GUEST:
        return None
    got = _read("модуль ядра AWG", lambda: _host().awg_module())
    return None if got is None else (str(got.version), str(got.srcversion))


def awg_prune() -> tuple[bool, str]:
    """Убрать сборки прежних тегов модуля ядра. (удалось ли, строка для журнала):
    при успехе — итог скрипта, иначе — причина (хвост его вывода или отказ
    службы хоста словами). Не бросает: вызывающему это шаг после сделанного дела."""
    what = "уборка прежних сборок модуля ядра"
    if config.GUEST:
        return False, GUEST_REFUSED
    try:
        got = _host().awg_prune()
    except RemoteError as e:
        return False, _words(what, e)
    except ValueError as e:                              # аргумент не по договору — до соединения
        return False, f"{what}: {e}"
    how, out = str(got.how), str(got.out)
    if got.ok:
        return True, how or (out.splitlines() or [""])[-1]
    return False, out or how or what + ": скрипт отказал без вывода"
