"""fleet.py — данные диалога «⬆️ Обновить до vX?» и строки набора в карточке слота из ответов агента.

Текст диалога (`texts.fleet.fleet_confirm`) читает план набора прежнего вида — словарём: цель,
нужны ли сначала шлюзы и с какой версии, строки шлюзов (на связи ли, версия сейчас и в цели) и
предупреждение о паре серверов словами. Здесь этот словарь собирается из плана агента
(`updates.fleet_plan`): поля — прежние имена, «что перестанет работать в паре» — словами бота
(texts/fleetwords) по данным агента, пусто — пары нет или ничего не изменится. Причин хода и
шлюзов диалог не показывает — их здесь нет.

Строка набора карточки слота (`texts.routing.card`, `texts.fleet.gw_state_line`) читает шлюз в
наборе прежним словарём: строку шлюза с его состоянием в наборе, выпуск набора и ход. Его даёт
чтение `updates.fleet_card`; причина неудачи шлюза — словами бота по коду (texts/fleet.reason), из
хода строке нужны только номер и состояние.
"""
from __future__ import annotations

from typing import Any, Final

from awgbot.agent.updates.model import GUEST, FleetCard, FleetGw, FleetPlan, FleetRun, GwStep
from awgbot.bot.texts import fleet as ft
from awgbot.bot.texts import fleetwords
from awgbot.proto.errors import ApiError

TAG_MAX: Final = 32                                      # тег выпуска в договоре не длиннее


def asked(tag: str) -> str:
    """Тег с кнопки для операции агента: длиннее тега договора цели быть не может — пусто (агент
    ответит, как на «цели нет», а бот сверяет с целью тег кнопки целиком)."""
    return tag if len(tag) <= TAG_MAX else ""


def dialog(plan: FleetPlan) -> dict[str, Any]:
    """План прежнего вида — то, что читает текст диалога."""
    return {
        "tag": plan.tag,
        "needs_gw": plan.needs_gw,
        "needs_gw_ver": plan.needs_gw_ver,
        "gateways": [{"slot": g.slot, "name": g.name, "label": g.label, "online": g.online, "version": g.version,
                      "want": g.want} for g in plan.gateways],
        "pair_after": fleetwords.pair_after(plan.pair_after) if plan.pair_after is not None else "",
    }


def _step(st: GwStep | None) -> dict[str, Any]:
    """Состояние шлюза в наборе прежним словарём (`upd_state`); команд не было — пусто."""
    if st is None:
        return {}
    return {"run": st.run, "target": st.target, "prev": st.prev, "state": st.state, "step": st.step,
            "error": ft.reason(st.error) if st.error is not None else "", "why": st.why or "", "hold": st.hold,
            "tries": st.tries, "next_at": str(st.next_at or ""), "final": st.final}


def _gw(g: FleetGw) -> dict[str, Any]:
    """Шлюз в наборе прежним словарём строки плана; бот шлюза — для ссылки, без имени — как без бота."""
    return {"slot": int(g.slot), "name": g.name, "label": g.label, "version": g.version, "online": g.online,
            "seen": str(g.seen or ""), "active": g.active, "device": g.device, "upd": g.upd, "release": g.release,
            "participant": g.participant, "agent_bot": {"username": g.bot} if g.bot else {}, "want": g.want,
            "upd_state": _step(g.step)}


def _run(r: FleetRun | None) -> dict[str, Any]:
    """Ход — то, что читает строка шлюза: идёт ли ход и он ли командовал шлюзом; хода нет — пусто."""
    if r is None:
        return {}
    return {"id": r.id, "tag": r.tag, "prev": r.prev, "state": r.state}


def card(got: FleetCard | None) -> dict[str, Any] | None:
    """Шлюз в наборе для карточки слота прежним словарём (`fleet_card`); слота нет — `None`."""
    if got is None:
        return None
    return {"row": _gw(got.row), "release": got.release, "run": _run(got.run)}


async def card_line(agent: Any, slot: int) -> dict[str, Any] | None:
    """Строка набора карточки слота одним чтением агента; у гостевого экземпляра набора нет (это
    дело основы) — строки нет, как у сборки без набора."""
    try:
        got: FleetCard | None = await agent.updates.fleet_card(int(slot))
    except ApiError as e:
        if e.name == "failed" and e.data.get("why") == GUEST:
            return None
        raise
    return card(got)


__all__ = ["TAG_MAX", "asked", "card", "card_line", "dialog"]
