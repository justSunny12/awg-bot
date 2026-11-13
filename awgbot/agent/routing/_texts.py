"""_texts.py — тексты уведомлений маршрутизации: шлюз лёг, ожил, переключён, резерв,
источники списков, реконсиляция.

Слова — в `render/regional` (их же рисуют шаблоны событий); здесь — прежние имена:
имена слотов готовой разметкой от модуля слотов (ссылка на карточку и
экранированное имя), сроки и причины — из состояния и настроек модуля.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Sequence

from awgbot.render import regional as _render

if TYPE_CHECKING:
    from awgbot.agent.routing.ops import Routing


_e = _render._e

_TXT_RT_INFRA_BAD = _render.INFRA_BAD
_TXT_RT_INFRA_OK = _render.INFRA_OK
_TXT_RT_SRC_STALE = _render.SRC_STALE
_TXT_RT_SRC_DOWN = _render.SRC_DOWN
_TXT_RT_SRC_GONE = _render.SRC_GONE
_TXT_RT_SRC_OK = _render.SRC_OK


def _rt_effect_line() -> str:
    """Что именно почувствуют пользователи, пока маркировка снята."""
    return _render.effect_line()


def _txt_rt_gw_down(self: "Routing", active: Any = None, also: Sequence[Any] = ()) -> str:
    """also — резервные слоты, которые тоже лежат: их строка идёт сразу за
    первой фразой, до объяснения эффекта. Подсказки про файл конфигурации нет
    (решение пользователя 17.10.2026): параметры линка меняются только по
    каналу, разъехаться они могут лишь нештатно — аварийный путь в README."""
    links = [self.p.slots.link(g) for g in also]
    peer, why = _rt_rfpeer(self)
    if active is not None and self.p.slots.virtual(active):
        return _render.gw_down(None, virtual_name=self.p.slots.display_h(active), also=links, peer=peer, peer_why=why)
    return _render.gw_down(self.p.slots.link(active) if active is not None else None, also=links, peer=peer,
                           peer_why=why)


def _rt_rfpeer(self: "Routing") -> tuple[str, str]:
    """(второй сервер, почему запасного РФ-доступа через него нет); пусто — хвоста нет."""
    why = self.p.reserve.no_backup_why() or ""
    return (self.p.reserve.peer_name() if why else ""), why


def _rt_rfpeer_tail(self: "Routing") -> str:
    """Т-РТ9: почему запасного РФ-доступа через второй сервер нет (пара есть, согласия нет)."""
    return _render.rfpeer_tail(*_rt_rfpeer(self))


def _txt_rt_gw_no_path(self: "Routing", active: Any = None, also: Sequence[Any] = ()) -> str:
    link = self.p.slots.link(active) if active is not None else None
    links = [self.p.slots.link(g) for g in also]
    peer, why = _rt_rfpeer(self)
    return _render.gw_no_path(link, also=links, peer=peer, peer_why=why)


def _txt_rt_gw_up(self: "Routing", active: Any = None) -> str:
    return _render.gw_up(self.p.slots.link(active) if active is not None else None)


def _txt_rt_switched(self: "Routing", prev: Any, new: Any, verdict: Any) -> str:
    s = self.p.slots
    return _render.switched(s.link(prev) if prev else None, s.link(new), s.display_h(new),
                            s.display_h(prev) if prev else None, s.card_link(new),
                            verdict == self.p.routing.PROBE_NO_PATH)


def _rt_refused_minutes(self: "Routing") -> int:
    """Сколько минут прошло с переключения на слот, который снова перестал отвечать
    (момент переключения не разобрать — порог между переключениями из настроек)."""
    raw = self.store.get_state(self._RT_SWITCHED_KEY) or ""
    try:
        return max(1, int(self.elapsed(raw) // 60))
    except ValueError:
        return self.p.settings.get_int("app.routing.failover.min_interval_minutes", 10)


def _txt_rt_switch_refused(self: "Routing", active: Any) -> str:
    return _render.switch_refused(self.p.slots.link(active), _rt_refused_minutes(self),
                                  self.p.slots.card_link(active))


def _txt_rt_standby_also_down(self: "Routing", dead: Sequence[Any]) -> str:
    return _render.standby_also_down([self.p.slots.link(g) for g in dead])


def _txt_rt_standby_down(self: "Routing", g: Any, active: Any, ticks: int) -> str:
    mins = max(1, ticks * self.p.settings.get_int("app.routing.probe_seconds", 30) // 60)
    return _render.standby_down(self.p.slots.link(g), mins, self.p.slots.display_h(active) if active else None)


def _txt_rt_standby_up(self: "Routing", g: Any, active: Any) -> str:
    return _render.standby_up(self.p.slots.link(g), self.p.slots.display_h(active) if active else None)
