"""fleet.py — данные диалога «⬆️ Обновить до vX?» из ответа агента.

Текст диалога (`texts.fleet.fleet_confirm`) читает план набора прежнего вида — словарём: цель,
нужны ли сначала шлюзы и с какой версии, строки шлюзов (на связи ли, версия сейчас и в цели) и
предупреждение о паре серверов словами. Здесь этот словарь собирается из плана агента
(`updates.fleet_plan`): поля — прежние имена, «что перестанет работать в паре» — словами бота
(texts/fleetwords) по данным агента, пусто — пары нет или ничего не изменится. Причин хода и
шлюзов диалог не показывает — их здесь нет.
"""
from __future__ import annotations

from typing import Any, Final

from awgbot.agent.updates.model import FleetPlan
from awgbot.bot.texts import fleetwords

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


__all__ = ["TAG_MAX", "asked", "dialog"]
