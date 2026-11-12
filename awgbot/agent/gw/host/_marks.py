"""_marks.py — путь к Telegram и GitHub: маркировка диапазонов, подсети соседей.

Диапазоны Telegram и GitHub — константы класса сервисов (`TG_RANGES`,
`GH_RANGES`): их же сверяют со скриптами обвязки; тело берёт их у него.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from awgbot.agent.gw.host._ports import Check, Rec
from awgbot.common.gwchan import gwchecks as gc

if TYPE_CHECKING:
    from awgbot.agent.gw.host.ops import Host


def tg_mark_missing(h: "Host", info: Rec | None = None) -> list[str]:
    """Диапазоны Telegram, которых нет в set tg_nets4 таблицы. Таблица —
    одно целое: пропали диапазоны — значит пропала (или устарела) вся она."""
    if info is None:
        g = h.p.guard
        try:
            info = g.table_info()
        except g.Error:
            info = None
    if info is None:
        return list(h.p.hooks.TG_RANGES)
    present = info["sets"].get("tg_nets4", set())
    return [n for n in h.p.hooks.TG_RANGES if n not in present]


def gh_route_check(h: "Host", info: Rec | None) -> Check:
    """Отдельно от Telegram: набор gh_nets4 ставит скрипт обвязки — его
    копию кладёт обновление агента, а «🚑 Восстановить» прогоняет её."""
    present = (info or {}).get("sets", {}).get("gh_nets4", set())
    missing = [n for n in h.p.hooks.GH_RANGES if n not in present]
    return h.p.kinds.check(gc.CHECK_GH_ROUTE, not missing,
                           "" if not missing else
                           "обвязка без маршрута GitHub в аплинк — агент не сможет обновляться; «🚑 Восстановить»")


def peer_nets_missing(h: "Host", info: Rec | None) -> list[str] | None:
    """Чего из PEER_LAN_NETS нет в наборе peer_nets4. None — переменная
    пуста, функции на этом шлюзе нет. Отдельно от проверки, потому что тот
    же ответ нужен снимку для канала — но строкой для человека, собранной
    здесь, там делать нечего."""
    want = h.p.guard.unit_env("PEER_LAN_NETS").split()
    if not want:
        return None
    present = (info or {}).get("sets", {}).get("peer_nets4", set())
    return [n for n in want if n not in present]


def peer_nets_check(h: "Host", info: Rec | None) -> Check | None:
    """Подсети за другими шлюзами: набор
    peer_nets4 против PEER_LAN_NETS из юнита. Переменная пустая — проверки
    нет: функции на этом шлюзе нет."""
    missing = h.p.hooks.peer_nets_missing(info)
    if missing is None:
        return None
    return h.p.kinds.check(gc.CHECK_PEER_NETS, not missing,
                           "" if not missing else
                           f"в таблице нет {', '.join(missing)}; «🚑 Восстановить»")


def tg_mark_ensure(h: "Host", missing: list[str] | None = None) -> int:
    """Таблицу правит только скрипт: недостающее восстанавливаем рестартом
    юнита (скрипт идемпотентен, линк без нужды не трогает). Не чаще раза в
    10 минут — иначе устаревший бандл дёргал бы юнит каждый тик."""
    if missing is None:
        missing = h.p.hooks.tg_mark_missing()
    if not missing:
        return 0
    ok = h.p.hooks._reassert_throttled(f"не хватало {len(missing)} диапазонов Telegram")
    return len(missing) if ok else 0
