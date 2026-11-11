"""Рычаг «сразу», а возврат держит только интервал между переключениями
(`reserve.min_interval_minutes` от последнего переключения): основа здорова
положенный срок — кнопка «↩️ Вернуть пользователей» есть (`can_return`, у
основы и у гостя по `st`), интервал вышел — возврат начинается сам; карточка
называет, до какого момента держит интервал.

Цена ошибки: после переезда по кворуму администратор полчаса ничего не может
сделать из чата — кнопки возврата нет, а гость обещает «возвращаю»; кнопка,
оставшаяся после выхода интервала, — второй возврат поверх начатого.
"""
from __future__ import annotations

import pytest

from awgbot.common import settings
from awgbot.domain.services.reserve import outbound
from awgbot.util import timeutil

from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv


def _healthy_for(w, seconds: float) -> list:
    acts: list = []
    end = w.clock.t + seconds
    while w.clock.t < end:
        acts += w.svc.reserve_out_tick()
        w.clock.advance(3)
    return acts


@pytest.fixture()
def away(mv):
    """Пользователи у резерва, шлюзов нет, рычаг «сразу», переключение было 10 минут назад."""
    mv.rsv.gw = False
    settings.set_value("reserve.return", "immediate")
    rm.go_away(mv.svc)
    rm.st_in(mv.svc, **{"in": "serving"})
    mv.svc.rsv_update("rsv_out", last_switch=timeutil.to_iso(timeutil.shift(timeutil.now(), -10 * 60)))
    return mv


def test_while_the_interval_holds_the_return_button_is_there(away):
    svc = away.svc
    assert _healthy_for(away, outbound.HEALTHY_S - 30) == [] and not svc.reserve_can_return(), \
        "кнопка раньше положенного срока здоровья"
    live = [a for a in _healthy_for(away, 60) if a == ("live",)]
    assert svc.reserve_out() == "away", "интервал держит — сам не возвращается"
    assert svc.reserve_can_return() is True and len(live) == 1, "кнопка возврата не появилась (или экран перерисован не раз)"
    assert svc.reserve_st_body()["can_return"] is True, "гость не узнает, что кнопка есть"


def test_when_the_interval_runs_out_the_return_starts_by_itself(away):
    svc = away.svc
    _healthy_for(away, outbound.HEALTHY_S + 30)
    assert svc.reserve_can_return() is True
    svc.rsv_update("rsv_out", last_switch=timeutil.to_iso(timeutil.shift(timeutil.now(), -31 * 60)))
    acts = _healthy_for(away, 6)
    assert ("send", "back_req", {}) in acts and svc.reserve_out() == "returning"
    assert svc.rsv_get("rsv_out")["return_why"] == "auto"
    assert svc.reserve_can_return() is False, "кнопка осталась после начала возврата"


def test_an_unhealthy_primary_drops_the_button_held_by_the_interval(away):
    svc = away.svc
    _healthy_for(away, outbound.HEALTHY_S + 30)
    svc.db.set_state("last_server_ok", "0")
    svc.reserve_out_tick()
    assert svc.reserve_can_return() is False and svc.reserve_st_body()["can_return"] is False


def test_the_card_names_the_interval_that_holds_the_return(away):
    from awgbot.bot.texts.reserve.section.card import card_text
    svc = away.svc
    assert svc.reserve_card_data()["ret_hold"] == {}, "до кнопки удержания нет"
    _healthy_for(away, outbound.HEALTHY_S + 30)
    d = svc.reserve_card_data()
    until = timeutil.to_iso(timeutil.shift(timeutil.parse_iso(svc.rsv_get("rsv_out")["last_switch"]), 30 * 60))
    same_day = timeutil.parse_iso(until).astimezone(timeutil.TZ).date() == timeutil.now().astimezone(timeutil.TZ).date()
    assert d["ret_hold"] == {"until": until, "today": same_day, "minutes": 30}, d["ret_hold"]
    text = card_text(d)
    at = timeutil.iso_clock(until) if same_day else timeutil.iso_dt(until)   # за полночь — с датой
    want = (f"Возврат пользователей: сразу, как только этот сервер в строю 5 минут; сейчас — кнопкой: "
            f"автоматически не раньше {at}, не чаще раза в 30 минут.")
    assert want in text, text
    settings.set_value("reserve.return", "button")
    assert svc.reserve_card_data()["ret_hold"] == {}, "рычаг «по кнопке» — интервал ничего не держит"
