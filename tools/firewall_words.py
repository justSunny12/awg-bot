"""tools/firewall_words.py — слова `awg-bot firewall …`: отказы агента и службы хоста."""
from __future__ import annotations

from typing import Any, Final, Mapping

from awgbot.agent.firewall.model import ENTRY
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.base import Caller
from tools import agentcli


# операция службы хоста → что не вышло
_WHAT: Final = {
    "host_put": "таблица файервола",
    "host_state": "состояние файервола",
    "host_set": "набор устройств администратора",
}
# вид и причина отказа службы хоста → почему; имена её кодов до человека не доходят
_WHY: Final = {
    ("unavailable", None): "служба хоста не отвечает",
    ("busy", None): "служба хоста занята",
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


def words(e: RemoteError, op: str, caller: Caller | None = None) -> str:
    """Отказ агента на операцию `op` словами: служба хоста не ответила или отказала — что не вышло и почему; запись списка не по форме — какая; прочее — код и причина, как пришли."""
    d = e.data
    if e.name == "unavailable" and d.get("via") == "core" and d.get("op") == _FACTS:
        return _s(d, "detail")
    if agentcli.core_gone(e):
        return (core_words(_s(d, "op"), _s(d, "code"), _s(d, "why"), _s(d, "detail"))
                + f" — проверь: systemctl status {agentcli.CORE_SERVICE}")
    if e.name == "unavailable" and d.get("via") == "core":
        return core_words(_s(d, "op"), _s(d, "code"), _s(d, "why"), _s(d, "detail"))
    if e.name == "failed" and d.get("why") == ENTRY:
        return f"запись «{_s(d, 'entry')}» — не адрес, не сеть и не имя хоста"
    return agentcli.refusal(op, e, host=agentcli.where(), caller=caller)
