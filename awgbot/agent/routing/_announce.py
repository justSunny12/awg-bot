"""_announce.py — объявления такта живости: в том же такте, что и действие.

Все объявления — событиями очереди (поля — слоты ссылками: номер и имя, как на
экранах). У такта без слотов (обвязка без строки слота) шлюз в «недоступен» и
«снова в строю» не назван: слот события — пустая ссылка (номер 0), шаблон тогда
говорит «шлюз» без имени, как прежний текст.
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


# активного слота нет (обвязка без строки слота): шлюз не назван
_UNNAMED: dict[str, Any] = {"id": 0, "name": ""}


def _slot_or_none(self: "Routing", g: Any) -> dict[str, Any]:
    return _slot(self, g) if g is not None else dict(_UNNAMED)


def _unavailable(self: "Routing", active: Any, why: str, dead: list[Any]) -> dict[str, Any]:
    """Поля «РФ-доступ недоступен»: то, из чего прежний текст брал слова (активный слот,
    лежащие резервные, второй сервер без согласия на запасной РФ-доступ)."""
    fields: dict[str, Any] = {"slot": _slot_or_none(self, active)}
    if why == "switch_refused":
        fields["minutes"] = _texts._rt_refused_minutes(self)
        return fields
    if dead:
        fields["also"] = [_slot(self, g) for g in dead]
    if why == "gateway_down" and active is not None and self.p.slots.virtual(active):
        fields["virtual"] = True                    # «шлюзы «Beta» не отвечают»
    peer, peer_why = _texts._rt_rfpeer(self)
    if peer:
        fields["peer"] = peer
    if peer_why:
        fields["peer_why"] = peer_why
    return fields


def _rt_announce(self: "Routing", slots: list[Any], results: dict[Any, Any], active: Any, akey: Any,
                 prev_akey: Any, raw_active: str, ups: dict[Any, int], verdict: str, switched_to: Any,
                 refused: bool, ok: bool) -> list[Notification]:
    """Объявления: в том же такте, что и действие."""
    routing = self.p.routing
    notes: list[Notification] = []                    # прежняя форма ответа: всё сказано событиями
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
            # слот «шлюзы второго сервера» пропал этим тактом (активным записан он, а в слотах его нет):
            # возврат на свой объявляет rfpeer (Т-РТ7), «снова в строю» было бы вторым письмом
            peer_gone = raw_active == str(self._RT_PEER_SLOT) \
                and (active is None or active.id != self._RT_PEER_SLOT)
            with self.store.tx():                     # отметка и событие — одной записью
                self.store.set_state(a_ann_k, "0")
                if not peer_gone:
                    self.events.emit(ev.evt_regionalRouting_restored, "gateway_up",
                                     {"slot": _slot_or_none(self, active)})
    elif not announced and self._rt_unavailable(akey):
        dead: list[Any] = []
        if refused:
            why = "switch_refused"
        else:
            # Разные причины — разный ремонт: «шлюз молчит» чинят на линке,
            # «за шлюзом нет интернета» — на самом шлюзе.
            dead = [g for g in others if self._rt_unavailable(g.id)]
            why = "no_path" if verdict == routing.PROBE_NO_PATH else "gateway_down"
        fields = _unavailable(self, active, why, dead)
        with self.store.tx():
            self.store.set_state(a_ann_k, "1")
            if why == "switch_refused":
                self.events.emit(ev.evt_regionalRouting_unavailable, "switch_refused", fields)
            elif why == "no_path":
                self.events.emit(ev.evt_regionalRouting_unavailable, "no_path", fields)
            else:
                self.events.emit(ev.evt_regionalRouting_unavailable, "gateway_down", fields)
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
