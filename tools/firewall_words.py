"""tools/firewall_words.py — слова `awg-bot firewall …`: сроки и отказы агента и службы хоста."""
from __future__ import annotations

from typing import Any, Final, Mapping

from awgbot.agent.firewall.model import ENTRY, NOT_ACCEPTED, TRY_MAX, TRY_MIN
from awgbot.proto.errors import RemoteError
from awgbot.render.units import plural_ru
from tools import agentcli


def span(seconds: int) -> str:
    """Срок словами в винительном падеже: «3 минуты»; не целое число минут — секундами («90 секунд»)."""
    s = max(1, int(seconds))
    if s % 60:
        return f"{s} {plural_ru(s, 'секунду', 'секунды', 'секунд')}"
    n = s // 60
    return f"{n} {plural_ru(n, 'минуту', 'минуты', 'минут')}"


# операция службы хоста → что не вышло
_WHAT: Final = {
    "host_put": "таблица файервола",
    "host_try": "пробная таблица файервола",
    "host_try_end": "снятие пробы файервола",
    "host_state": "состояние файервола",
    "host_set": "набор устройств администратора",
}
# вид и причина отказа службы хоста → почему; имена её кодов до человека не доходят
_WHY: Final = {
    ("unavailable", None): "служба хоста не отвечает",
    ("busy", None): "служба хоста занята",
    ("invalid", "no_accepted"): "принятой таблицы ещё нет",
    ("invalid", "range"): f"срок проверки — от {TRY_MIN} до {TRY_MAX} секунд",
    ("invalid", "shape"): "значение настроек файервола не по форме (подробности — в журнале awg-core)",
    ("invalid", "unknown"): "такого набора в таблице нет",
}
_FACTS: Final = "facts"          # операция в отказе: таблица не собралась по фактам хоста (слова — в detail)


def core_words(op: str, code: str, why: str = "", detail: str = "") -> str:
    """Отказ службы хоста словами: что не вышло (по её операции) и почему; `detail` — её слова."""
    what = _WHAT.get(op.removeprefix("fw."), _WHAT["host_put"])
    said = _WHY.get((code, why or None)) or _WHY.get((code, None))
    text = f"{what}: {said}" if said else f"{what}: служба хоста отказала ({code}{', ' + why if why else ''})"
    return text + (f" — {detail}" if detail else "")


def _s(data: Mapping[str, Any], key: str) -> str:
    return str(data.get(key) or "")


def words(e: RemoteError, op: str) -> str:
    """Отказ агента на операцию `op` словами: служба хоста не ответила или не приняла таблицу — что не вышло и
    почему; запись списка не по форме — какая; прочее — код и причина, как пришли."""
    d = e.data
    if e.name == "unavailable" and d.get("via") == "core" and d.get("op") == _FACTS:
        return _s(d, "detail")
    if e.name == "unavailable" and d.get("via") == "core":
        return core_words(_s(d, "op"), _s(d, "code"), _s(d, "why"), _s(d, "detail"))
    if e.name == "failed" and d.get("why") == NOT_ACCEPTED:
        return core_words(_s(d, "op"), _s(d, "code"), _s(d, "host_why"), _s(d, "detail"))
    if e.name == "failed" and d.get("why") == ENTRY:
        return f"запись «{_s(d, 'entry')}» — не адрес, не сеть и не имя хоста"
    return agentcli.refusal(op, e, host=agentcli.where())
