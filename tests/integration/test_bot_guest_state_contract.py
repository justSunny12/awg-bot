"""Чтение `reserve.guest_state` на проводе класса `bot` (настоящий агент в процессе гостевого экземпляра):
первая строка главной гостя.

- по ответу чтения бот пишет ту же первую строку, что прежде по состоянию прежнего слоя, во всех её
  видах: сервер основы не отвечает, недоступен из РФ, переезд кнопкой и по аварийному коду, основа снова
  в строю при рычаге «по кнопке» и сразу, причины без слов, ничего не прислано, состояние основы не
  словарём;
- чтение идёт в пачке со строкой резерва одной читающей транзакцией — ничего не пишет;
- сборка без тел резерва (шлюз, снимок копии) отвечает пустым видом — как пустой словарь прежде;
- права: администратору, из чата; пользователю — `denied{role}`.

Цена ошибки: строка, разошедшаяся с прежней, — администратор на резерве не видит, почему пользователи
здесь, или подсказки, где рычаг возврата; чтение, которое пишет, — пачка главной падает в читающей
транзакции, и гостевой экземпляр остаётся без главной; пользователь читает состояние пары.
"""
from __future__ import annotations

import pytest

from awgbot.agent import serve
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.reserve import ops as reserve_ops
from awgbot.agent.reserve.guest import view
from awgbot.bot.agent import AgentClient, ApiError, scope
from awgbot.bot.screens import panel as pn
from awgbot.bot.texts.reserve import guest as gt
from awgbot.bot.texts.reserve import mainline
from awgbot.common import config

pytestmark = pytest.mark.integration

ADMIN = config.ADMIN_ID
USER = 5151
SINCE = "2026-10-21T03:12:00+05:00"
BASE = {"name": "Бета", "since": SINCE, "own_name": "Альфа"}

STATES = {
    "dead": {**BASE, "reason": "dead", "primary": {"status": "dead", "since": SINCE}},
    "rf": {**BASE, "reason": "rf", "primary": {"status": "rf"}},
    "button": {**BASE, "reason": "button", "primary": {"status": "suspect"}, "return": "immediate"},
    "code": {**BASE, "reason": "code", "primary": {"status": "dead"}},
    "alive-button": {**BASE, "reason": "dead", "primary": {"status": "alive", "can_return": True}, "return": "button"},
    "alive-immediate": {**BASE, "reason": "dead", "primary": {"status": "alive"}, "return": "immediate"},
    "nogw": {**BASE, "reason": "nogw", "primary": {"status": "alive"}},
    "no-since": {"name": "Бета", "reason": "dead", "primary": {"status": "dead"}},
    "nothing-yet": {},
    "primary-not-a-dict": {**BASE, "reason": "dead", "primary": "alive", "return": "button"},
}


def _client(services) -> AgentClient:
    return AgentClient.connect(serve.inproc(services.agent, guest=True))


async def _as(uid: int, coro_fn):
    with scope(f"telegram:{uid}", None):
        return await coro_fn()


@pytest.fixture()
def guest(services, monkeypatch):
    monkeypatch.setattr(config, "GUEST", True)
    services.ensure_admin_client()
    return services


def _prior_line(services) -> str:
    """Первая строка, как её писала прежняя сборка главной: по словарю прежнего слоя. Состояние основы не
    словарём прежняя сборка не переживала (падала на `.get`), — для него сверяется пустое."""
    d = services.guest_state()
    if not isinstance(d.get("primary"), dict):
        d = {**d, "primary": {}}
    return gt.main_line(d)


@pytest.mark.parametrize("state", STATES.values(), ids=list(STATES))
async def test_the_first_line_by_the_read_is_the_former_first_line(guest, state):
    if state:
        guest.guest_state_in(dict(state))
    got = await _as(ADMIN, _client(guest).reserve.guest_state)
    assert gt.main_line(pn.guest_dict(got)) == _prior_line(guest)


async def test_the_read_goes_with_the_reserve_line_in_one_reading_batch(guest):
    guest.guest_state_in(dict(STATES["dead"]))
    agent = _client(guest)
    with scope(f"telegram:{ADMIN}", None):
        st, here = await agent.batch(agent.reserve.main_status.call(), agent.reserve.guest_state.call())
    assert mainline.main_line(st) == guest.reserve_main_line()
    assert here.name == "Бета" and here.since == SINCE and here.reason == "dead" and here.primary == "dead"


def test_a_build_without_reserve_bodies_answers_an_empty_view():
    r = reserve_ops.Reserve(object(), clock=Clock())
    assert r.guest_state() == view.EMPTY
    assert gt.main_line(pn.guest_dict(view.EMPTY)) == gt.main_line({})


async def test_a_user_is_refused_the_guest_state(guest, make_active_client):
    make_active_client(name="Пользователь", tg_id=USER)
    with pytest.raises(ApiError) as e:
        await _as(USER, _client(guest).reserve.guest_state)
    assert (e.value.name, e.value.data.get("why")) == ("denied", "role"), e.value
