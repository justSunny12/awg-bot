"""_moves.py — экраны и действия хода переезда, возврата, «вернуть без …», пульта, ожидания правок
бота на резерве и гостевого экземпляра (`reserve.move_ask`, `move`, `return_ask`, `return_start`,
`force_ask`, `force`, `evict_ask`, `evict`, `pult_give`, `c9_wait`, `c9_drop`, `rearm_ask`, `rearm`,
`guest_card`, `guest_back`) над прежними телами резерва на пространстве имён `ns`.

Чтения берут то же, что прежние диалоги, теми же телами, и ничего не пишут: свой адрес сервера
(резолв запоминается в состоянии записи) в них не входит — его экран берёт чтением `reserve.dns`.

Действие — вызов тела как есть, с его проверкой и отказом: отказ тела словами — `failed{why:
refused}` с этими словами (`said`), как прежний обработчик показывал текст отказа. Кортежи действий,
которые возвращает тело (слово паре, перерисовка живого сообщения хода, забрать канал бота …),
исполняет прежний исполнитель — портом сборки (`Exec`); операция ждёт его, как прежде ждал
обработчик: экран, который бот рисует после ответа, видит итог действий. Порта нет (сборка без бота)
— действия не исполняются, строка журнала.
"""
from __future__ import annotations

import logging
from typing import Any, Mapping, NoReturn, Protocol, Sequence

from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.reserve.move.model import (NO_LINK, REFUSED, REFUSED_MARKED, STALE, C9Mark, C9Screen, Delivery,
                                             EvictAsk, ForceAsk, GuestCard, GuestPrimary, GuestQuorum, MoveAsk,
                                             MoveLive, RearmAsk, Rearmed, ReturnAsk, Seen)
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.reserve")

# Возврат пользователей с резерва кнопкой у основы — причина эпизода, как у прежнего обработчика
RETURN_WHY = "button"


class Exec(Protocol):
    """Исполнитель действий резерва в процессе бота (прежний исполнитель кортежей и локальный канал
    к гостевому экземпляру): операция зовёт его из своего потока и ждёт итога."""

    def run(self, actions: Sequence[Any]) -> None:
        """Кортежи действий тела — по порядку, как их исполнял прежний обработчик."""

    def guest_link(self) -> bool:
        """Локальный канал к гостевому экземпляру на этом сервере открыт."""

    def rearm(self, word: Mapping[str, Any]) -> Mapping[str, Any] | None:
        """Слово «пиши снова» гостевому экземпляру и его ответ; не ушло или ответа нет — `None`."""

    def back_req(self) -> bool:
        """Гостевой экземпляр — боту резерва: «верни пользователей»; не ушло — `False`."""


def _s(v: Any) -> str:
    return str(v or "")


def _d(v: Any) -> Mapping[str, Any]:
    return v if isinstance(v, Mapping) else {}


def refused(e: ServiceError) -> ApiError:
    """Отказ тела его словами; размеченный тем, кто отказал, — своим кодом (разметку снимает показ)."""
    return ApiError("failed", {"why": REFUSED_MARKED if getattr(e, "html", False) else REFUSED, "said": str(e)})


def _refuse(why: str) -> NoReturn:
    raise refused(ServiceError(why))


def _run(executor: Exec | None, actions: Sequence[Any], what: str) -> None:
    if not actions:
        return
    if executor is None:
        log.warning("резерв: %s — исполнителя действий в этой сборке нет, действия не исполнены", what)
        return
    executor.run(list(actions))


# ── переезд кнопкой ─────────────────────────────────────────────────────────

def _fenced_seen(ns: Any) -> Seen | None:
    """Счёт голосов для диалога переезда — когда сервер лишён кворума или идёт ничья (правило
    прежнего диалога)."""
    count = _d(ns.reserve_quorum_count()) if hasattr(ns, "reserve_quorum_count") else {}
    tie = _d(ns.reserve_quorum_tie_view()) if hasattr(ns, "reserve_quorum_tie_view") else {}
    if count and (count.get("role") == "fenced" or tie):
        return Seen(y=int(count["y"]), v=int(count["v"]))
    return None


def move_ask(ns: Any) -> MoveAsk:
    why = _s(ns.reserve_move_check())
    if why:
        return MoveAsk(why=why)
    return MoveAsk(why="", name=_s(ns.reserve_peer_name()), record=_s(ns.reserve_dns_name()),
                   target=_s(ns.reserve_peer_ip()), manual=not ns.reserve_dns_automatic(), quorum=_fenced_seen(ns))


def move_live(ns: Any) -> MoveLive:
    """Живое сообщение хода — телом прежнего сообщения (оно резолвит и свой адрес: зовётся из действия)."""
    d = _d(ns.reserve_move_live())
    return MoveLive(name=_s(d.get("name")), state=_s(d.get("state")), step=_s(d.get("step")),
                    pkg_at=_s(d.get("pkg_at")), record=_s(d.get("record")), target=_s(d.get("target")),
                    manual=bool(d.get("manual")), reason=_s(d.get("reason")), online=int(d.get("online") or 0),
                    there=int(d.get("there") or 0))


def move(ns: Any, chat: int, message: int) -> MoveLive:
    try:
        ns.reserve_move_start(int(chat), int(message))
    except ServiceError as e:
        raise refused(e) from e
    return move_live(ns)


# ── возврат у основы ────────────────────────────────────────────────────────

def return_ask(ns: Any) -> ReturnAsk:
    why = _s(ns.reserve_return_check())
    if why:
        return ReturnAsk(why=why)
    return ReturnAsk(why="", name=_s(ns.reserve_peer_name()), record=_s(ns.reserve_dns_name()),
                     manual=not ns.reserve_dns_automatic())


def return_start(ns: Any, executor: Exec | None) -> None:
    try:
        actions = ns.reserve_return_start(RETURN_WHY)
    except ServiceError as e:
        raise refused(e) from e
    _run(executor, actions, "возврат пользователей")


# ── вернуть пользователей без второго сервера ───────────────────────────────

def force_ask(ns: Any) -> ForceAsk:
    why = _s(ns.reserve_force_check())
    if why:
        return ForceAsk(why=why)
    back = _d(ns.reserve_quorum_back_view()) if hasattr(ns, "reserve_quorum_back_view") else {}
    return ForceAsk(why="", name=_s(ns.reserve_peer_name()), since=_s(ns.reserve_down_since()),
                    record=_s(ns.reserve_dns_name()), manual=not ns.reserve_dns_automatic(),
                    jrn=bool(ns.reserve_jrn_moved()),
                    quorum=Seen(y=int(back.get("y") or 0), v=int(back.get("v") or 0)) if back.get("known") else None)


def _delivery_said(seen: Delivery | None) -> Mapping[str, Any] | None:
    """Ответ сервиса доставки — словарём прежнего вида, который принимает вторая проверка рычага:
    адрес приёма важен только тем, стоит ли он; не ответил — `None` (не отказ)."""
    if seen is None:
        return None
    return {"url": "set" if seen.addressed else "", "pending_update_count": int(seen.pending),
            "last_error_date": int(seen.error_at)}


def force(ns: Any, executor: Exec | None, seen: Delivery | None) -> None:
    """Рычаг: возможен ли вообще (тело рычага проверяет сам), вторая проверка — словом сервиса
    доставки (бот на втором сервере отвечает — отказ), затем тело рычага."""
    try:
        ns.reserve_force_webhook_check(_delivery_said(seen))
        actions = ns.reserve_force_home()
    except ServiceError as e:
        raise refused(e) from e
    _run(executor, actions, "возврат без второго сервера")


# ── вернуть пользователей второго сервера к нему (у резерва) ────────────────

def evict_ask(ns: Any) -> EvictAsk:
    return EvictAsk(why=_s(ns.reserve_evict_check()), name=_s(ns.reserve_peer_name()))


def evict(ns: Any, executor: Exec | None) -> None:
    """Проверка — заново (пока диалог висел, всё могло смениться), затем просьба основе."""
    why = _s(ns.reserve_evict_check())
    if why:
        _refuse(why)
    _run(executor, [("send", "evict", {})], "просьба о возврате")


# ── пульт у основы ──────────────────────────────────────────────────────────

def pult_give(ns: Any, executor: Exec | None) -> None:
    try:
        actions = ns.reserve_pult_give()
    except ServiceError as e:
        raise refused(e) from e
    _run(executor, actions, "отдача бота второму серверу")


# ── ожидание правок бота на резерве ─────────────────────────────────────────

def c9_wait(ns: Any) -> C9Screen:
    v = _d(ns.reserve_c9_wait_view())
    mark = C9Mark(since=_s(v.get("since")), online=bool(v.get("online")), down_since=_s(v.get("down_since")),
                  moved=int(v.get("moved") or 0), drop_why=_s(v.get("drop_why"))) if v else None
    return C9Screen(mark=mark, name=_s(ns.reserve_peer_name()))


def c9_drop(ns: Any, executor: Exec | None) -> bool:
    """«🗑 Не ждать»: `False` — отметки уже нет (снята фактом или прежним нажатием). Сводки,
    которые тело отдаёт уведомлениями, — исполнителю (тело говорит событиями, список пуст)."""
    try:
        notes = ns.reserve_c9_drop()
    except ServiceError as e:
        raise refused(e) from e
    if notes is None:
        return False
    if notes:
        _run(executor, [("notify", list(notes))], "сводки «не ждать»")
    return True


# ── вернуть запись гостевому экземпляру (у резерва) ─────────────────────────

def rearm_ask(ns: Any) -> RearmAsk:
    if ns.reserve_guest_rearm_check():
        return RearmAsk(ok=False)
    ro = _d(ns.reserve_guest_ro_view())
    return RearmAsk(ok=True, name=_s(ns.reserve_peer_name()), at=_s(ro.get("at")),
                    tg=bool(ns.reserve_guest_rearm_tg_view()))


def rearm(ns: Any, executor: Exec | None) -> Rearmed:
    """Канал к гостю — до всего (без него слово не уйти); условия заново и снятие факта — одним
    шагом тела (второе нажатие слова гостю не даёт); слово гостю и его ответ; не ушло или ответа
    нет — факт обратно. Имя второго сервера — как записано у пары, только когда оно нужно словам."""
    if executor is None or not executor.guest_link():
        raise ApiError("failed", {"why": NO_LINK})
    took = ns.reserve_guest_rearm_take()
    if took is None:
        raise ApiError("failed", {"why": STALE})
    got = executor.rearm(dict(took["word"][1]))
    if got is None:
        ns.reserve_guest_rearm_undo(took["ro"])
        raise ApiError("failed", {"why": NO_LINK})
    superseded = int(got.get("superseded") or 0)
    name = _s(_d(ns.reserve_peer()).get("name")) if superseded else ""
    return Rearmed(superseded=superseded, name=name)


# ── гостевой экземпляр ──────────────────────────────────────────────────────

def guest_card(ns: Any) -> GuestCard:
    d = _d(ns.guest_state())
    primary = _d(d.get("primary"))
    q = _d(ns.reserve_quorum_count()) if hasattr(ns, "reserve_quorum_count") else {}
    phase = _s(ns.reserve_quorum_guest_phase()) if hasattr(ns, "reserve_quorum_guest_phase") else ""
    try:
        record = _s(ns.reserve_dns_name())
    except Exception:                                     # noqa: BLE001 — как у прежней карточки: записи нет
        record = ""
    return GuestCard(name=_s(d.get("name")), since=_s(d.get("since")), own_name=_s(d.get("own_name")),
                     primary=GuestPrimary(status=_s(primary.get("status")), since=_s(primary.get("since"))),
                     online=int(ns.guest_devices_online() or 0),
                     quorum=GuestQuorum(y=int(q["y"]), v=int(q.get("v") or 0), t=int(q.get("t") or 0))
                     if q and "y" in q else None,
                     quorum_phase=phase, record=record, can_return=bool(ns.guest_can_return()))


def guest_back(executor: Exec | None) -> None:
    if executor is None or not executor.back_req():
        raise ApiError("failed", {"why": NO_LINK})


__all__ = ["RETURN_WHY", "Exec", "c9_drop", "c9_wait", "evict", "evict_ask", "force", "force_ask", "guest_back",
           "guest_card", "move", "move_ask", "move_live", "pult_give", "rearm", "rearm_ask", "refused",
           "return_ask", "return_start"]
