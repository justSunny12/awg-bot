"""firewall.py — слова отказов модуля фильтра входа: действия раздела «🛡 SSH-доступ».

Те же, что говорил прежний слой, когда отказ модуля проходил через его обёртку: включить нечего —
список пуст; последний адрес при включённом фильтре не убирается; запись не адрес, не подсеть и не
имя (с подробностью разбора).

Отказ службы хоста модуль отдаёт кодом с её операцией, видом отказа, причиной и её словами
(`unavailable{via: core, op, code, why, detail}`; в подтверждении пробы — `failed{why: not_accepted,
op, code, host_why, detail}`). Причина у службы хоста своя, и реестр по паре «операция + причина» её
не находит: слова собирает `host` по данным отказа — «что не вышло: почему — команда и хвост вывода»,
как у прежнего слоя (одни на чат и терминал).
"""
from __future__ import annotations

from typing import Callable, Final, Mapping, Union

from awgbot.agent.firewall.model import ADMIN_SET, ENTRY, LAST_ADDRESS, NO_ADDRESS, NOT_ACCEPTED, TRY_MAX, TRY_MIN

# как `refusals.Entry`: строка или слова от данных отказа (реестр импортирует этот файл сам)
Entry = Union[str, Callable[[Mapping[str, object]], str]]

NO_ADDRESS_WORDS: Final = "сначала добавь хотя бы один адрес для входа снаружи"
LAST_ADDRESS_WORDS: Final = ("это последний адрес: без адресов фильтр открывает SSH наружу всем. "
                             "Сначала выключи «✅ Фильтр снаружи»")

# операция службы хоста → что не вышло
WHAT: Final[Mapping[str, str]] = {
    "host_put": "таблица файервола",
    "host_try": "пробная таблица файервола",
    "host_try_end": "снятие пробы файервола",
    "host_state": "состояние файервола",
    "host_set": f"набор {ADMIN_SET}",                    # читает только набор устройств администратора
}
# вид и причина отказа службы хоста → почему (до человека имена её кодов не доходят)
_WHY: Final[Mapping[tuple[str, str | None], str]] = {
    ("unavailable", None): "служба хоста не отвечает",
    ("busy", None): "служба хоста занята",
    ("invalid", "no_accepted"): "принятой таблицы ещё нет — её ставит бот при запуске",
    ("invalid", "range"): f"срок проверки — от {TRY_MIN} до {TRY_MAX} секунд",
    ("invalid", "shape"): "значение настроек файервола не по форме (подробности — в журнале awg-core)",
    ("invalid", "unknown"): "такого набора в таблице нет",
}
ARGUMENT: Final = "argument"      # причина: аргумент не по договору — до службы хоста не дошёл
GUEST: Final = "guest"            # причина: гостевой экземпляр службу хоста о файерволе не спрашивает
GUEST_REFUSED: Final = "гостевой экземпляр файерволом хоста не управляет"


def host_words(op: str, code: str, why: str = "", detail: str = "") -> str:
    """Отказ службы хоста словами: что не вышло (`op` — её операция) и почему. `code` — вид отказа,
    `why` — причина, если названа, `detail` — её слова (команда и хвост вывода). Аргумент не по
    договору — «что: текст» без слов службы: до неё вызов не дошёл."""
    if why == GUEST:
        return GUEST_REFUSED
    what = WHAT.get(op, WHAT["host_put"])
    if why == ARGUMENT:
        return f"{what}: {detail}"
    said = _WHY.get((code, why or None)) or _WHY.get((code, None))
    text = f"{what}: {said}" if said else f"{what}: служба хоста отказала ({code}{', ' + why if why else ''})"
    if detail:
        text += f" — {detail}"
    return text


def host(name: str, data: Mapping[str, object]) -> str | None:
    """Слова отказа службы хоста из ответа модуля (см. шапку); отказ не её — `None`."""
    if name == "unavailable" and data.get("via") == "core":
        why = data.get("why")
    elif name == "failed" and data.get("why") == NOT_ACCEPTED:
        why = data.get("host_why")
    else:
        return None
    return host_words(str(data.get("op") or ""), str(data.get("code") or ""), str(why or ""),
                      str(data.get("detail") or ""))


def entry_words(entry: object, detail: str = "") -> str:
    """Запись не разобралась: какая и почему. Без подробности разбора — без скобок и без «ещё раз»."""
    head = f"«{entry}» не адрес, не подсеть и не имя"
    return f"{head} ({detail}). Попробуй ещё раз" if detail else head


def _entry(data: Mapping[str, object]) -> str:
    return entry_words(data.get("entry") or "", str(data.get("detail") or ""))


WORDS: Final[Mapping[tuple[str, str], Entry]] = {
    ("firewall.enable", NO_ADDRESS): NO_ADDRESS_WORDS,
    ("firewall.allow_remove", LAST_ADDRESS): LAST_ADDRESS_WORDS,
    ("firewall.allow_add", ENTRY): _entry,
}

__all__ = ["GUEST_REFUSED", "LAST_ADDRESS_WORDS", "NO_ADDRESS_WORDS", "WHAT", "WORDS", "entry_words", "host",
           "host_words"]
