"""rsvmove.py — диалоги хода переезда и возврата, экран «не ждать» и карточка резерва гостевого
экземпляра над модулем резерва агента.

Тексты резерва читают данные диалогов словарями прежних сборщиков (`reserve_move_dialog_data`,
`reserve_move_live`, `reserve_return_dialog_data`, `reserve_force_dialog_data`,
`reserve_c9_wait_view`, `guest_screen_data`). Здесь эти словари собираются из видов договора — те же
ключи, что читают тексты, значения как есть; свой адрес сервера в диалогах возврата экран берёт
чтением «🌐 DNS-записи» (`reserve.dns`) и подставляет сюда. Тексты не меняются.
"""
from __future__ import annotations

from typing import Any

from awgbot.agent.reserve.move.model import (REFUSED, REFUSED_MARKED, C9Mark, ForceAsk, GuestCard, MoveAsk,
                                             MoveLive, ReturnAsk)
from awgbot.bot import ui
from awgbot.bot.keyboards import reserve as rkb
from awgbot.bot.texts.reserve import guest as gt
from awgbot.proto.errors import ApiError


def refused(e: ApiError) -> str:
    """Всплывашка отказа тела его словами (`failed{why: refused}`) — как прежний обработчик показывал
    текст отказа; иной отказ — наверх."""
    if e.name == "failed" and e.data.get("why") in (REFUSED, REFUSED_MARKED):
        return ui.toast_cap(e)
    raise e


def move_dict(a: MoveAsk) -> dict[str, Any]:
    d: dict[str, Any] = {"name": a.name, "record": a.record, "target": a.target, "manual": a.manual}
    if a.quorum is not None:
        d["quorum"] = {"y": a.quorum.y, "v": a.quorum.v}
    return d


def live_dict(v: MoveLive) -> dict[str, Any]:
    return {"name": v.name, "state": v.state, "step": v.step, "pkg_at": v.pkg_at, "record": v.record,
            "target": v.target, "manual": v.manual, "reason": v.reason, "online": v.online, "there": v.there}


def return_dict(a: ReturnAsk, own: str) -> dict[str, Any]:
    return {"name": a.name, "record": a.record, "own": own, "manual": a.manual}


def force_dict(a: ForceAsk, own: str) -> dict[str, Any]:
    return {"name": a.name, "since": a.since, "record": a.record, "own": own, "manual": a.manual, "jrn": a.jrn,
            "quorum": {} if a.quorum is None else {"y": a.quorum.y, "v": a.quorum.v}}


def c9_dict(m: C9Mark | None) -> dict[str, Any]:
    if m is None:
        return {}
    return {"since": m.since, "online": m.online, "down_since": m.down_since, "moved": m.moved, "drop_why": m.drop_why}


def guest_dict(c: GuestCard, own_ip: str = "") -> dict[str, Any]:
    return {"name": c.name, "since": c.since, "own_name": c.own_name,
            "primary": {"status": c.primary.status, "since": c.primary.since}, "online": c.online,
            "quorum": {} if c.quorum is None else {"y": c.quorum.y, "v": c.quorum.v, "t": c.quorum.t},
            "quorum_phase": c.quorum_phase, "record": c.record, "own_ip": own_ip}


async def guest_parts(agent: Any) -> tuple[str, Any]:
    """(текст, клавиатура) карточки «🛟 Резерв» гостевого экземпляра."""
    c = await agent.reserve.guest_card()
    return gt.card_text(guest_dict(c)), rkb.guest_card(can_return=c.can_return)


__all__ = ["c9_dict", "force_dict", "guest_dict", "guest_parts", "live_dict", "move_dict", "refused", "return_dict"]
