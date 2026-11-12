"""_announce.py — объявления такта живости: в том же такте, что и действие.

Переключение и резервный слот — событиями очереди (поля — слоты ссылками: номер и имя,
как на экранах); «шлюз недоступен» и «снова в строю» — пока уведомлениями: у такта без
слотов (обвязка без строки слота) шлюз в них не назван, а событию нужен слот.
"""
from __future__ import annotations

import html
from typing import TYPE_CHECKING, Any

from awgbot.agent.kernel.transit import Notification
from awgbot.agent.routing import _texts
from awgbot.proto import events as ev

if TYPE_CHECKING:
    from awgbot.agent.routing.ops import Routing


def _slot(self: "Routing", g: Any) -> dict[str, Any]:
    """Слот полем события: номер и имя с подписью — то, что прежний текст показывал
    экранированным (порт слотов отдаёт имя только так; снятие экранирования — точное)."""
    return {"id": int(g.id), "name": html.unescape(self.p.slots.display_h(g))}


def _rt_announce(self: "Routing", slots: list[Any], results: dict[Any, Any], active: Any, akey: Any,
                 prev_akey: Any, raw_active: str, ups: dict[Any, int], verdict: str, switched_to: Any,
                 refused: bool, ok: bool) -> list[Notification]:
    """Объявления: в том же такте, что и действие."""
    routing = self.p.routing
    admin = self.p.conf().admin_id
    notes: list[Notification] = []
    _a_up_k, a_ann_k = self._rt_keys(akey)
    announced = self.store.get_state(a_ann_k) == "1"
    others = [g for g in slots if g.id != akey]
    if switched_to is not None:
        prev = next((g for g in slots if g.id != switched_to.id
                     and self.store.get_state(self._rt_keys(g.id)[1]) == "1"), None)
        # переехали на резерв — люди с РФ-адресом, это не авария: без звука;
        # критичны только отказы, оставившие людей без РФ-доступа.
        # слот «шлюзы второго сервера» объявляет сам (reserve/rfpeer): «останусь на нём» для не
        # липкого слота неверно
        peer = self.p.reserve.is_peer_slot(switched_to)
        peer_slot = peer is not None and (peer or prev_akey == self._RT_PEER_SLOT)
        if not peer_slot:
            why = results.get(prev.id) if prev else verdict
            fields: dict[str, Any] = {"to": _slot(self, switched_to),
                                      "reason": why if isinstance(why, str) and why else "unknown"}
            if prev is not None:
                fields["from"] = _slot(self, prev)
            self.events.emit(ev.evt_regionalRouting_gateway_switched, "", fields)
    elif ok:
        if announced:
            self.store.set_state(a_ann_k, "0")
            # слот «шлюзы второго сервера» пропал этим тактом (активным записан он, а в слотах его нет):
            # возврат на свой объявляет rfpeer (Т-РТ7), «снова в строю» было бы вторым письмом
            peer_gone = raw_active == str(self._RT_PEER_SLOT) \
                and (active is None or active.id != self._RT_PEER_SLOT)
            if not peer_gone:
                notes.append(Notification(admin, _texts._txt_rt_gw_up(self, active),
                                          kind=ev.evt_regionalRouting_restored, variant="gateway_up"))
    elif not announced and self._rt_unavailable(akey):
        self.store.set_state(a_ann_k, "1")
        if refused:
            text, why = _texts._txt_rt_switch_refused(self, active), "switch_refused"
        else:
            # Разные причины — разный ремонт: «шлюз молчит» чинят на линке,
            # «за шлюзом нет интернета» — на самом шлюзе.
            dead = [g for g in others if self._rt_unavailable(g.id)]
            no_path = verdict == routing.PROBE_NO_PATH
            text = (_texts._txt_rt_gw_no_path(self, active, dead) if no_path
                    else _texts._txt_rt_gw_down(self, active, dead))
            why = "no_path" if no_path else "gateway_down"
        notes.append(Notification(admin, text, critical=True,
                                  kind=ev.evt_regionalRouting_unavailable, variant=why))
    # резерв: молчит всё окно — письмо без звука; ожил — «остаётся в резерве»
    for g in others:
        if self.p.reserve.is_peer_slot(g):
            continue                                      # «шлюзы второго сервера» не отвечают — строка карточки, не письмо
        _u, ann_k = self._rt_keys(g.id)
        g_ann = self.store.get_state(ann_k) == "1"
        if g_ann and ups[g.id] >= self._RT_UP_STREAK:
            if akey == self._RT_PEER_SLOT:
                continue                                  # на шлюзах второго сервера: свой ожил — ждём интервал молча (Т-РТ7 скажет)
            up: dict[str, Any] = {"slot": _slot(self, g)}
            if active is not None:
                up["active"] = _slot(self, active)
            with self.store.tx():                     # отметка и событие — одной записью
                self.store.set_state(ann_k, "0")
                self.events.emit(ev.evt_regionalRouting_standby_up, "", up)
        elif not g_ann and self._rt_dead(g.id):
            # окно — секундами: тактов окна по такту зонда (прежний текст считал минуты так же)
            window = self._rt_window_size() * self.p.settings.get_int("app.routing.probe_seconds", 30)
            down: dict[str, Any] = {"slot": _slot(self, g), "window": max(0, int(window))}
            if active is not None:
                down["active"] = _slot(self, active)
            with self.store.tx():
                self.store.set_state(ann_k, "1")
                self.events.emit(ev.evt_regionalRouting_standby_down, "", down)
    return notes
