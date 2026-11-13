"""Бот зовёт настоящего агента в процессе (awgbot/agent/serve.py `inproc`, awgbot/bot/agent).

- вызов из обработчика события (настоящие объекты aiogram, промежуточный слой области) проходит
  кодек, права актора и журнал действий: в журнале — `telegram:<номер>` нажавшего, операция и цель;
- двойное нажатие той же кнопки того же сообщения действие второй раз не исполняет: второй ответ —
  прежний исход, строка журнала одна; другое нажатие — новое действие;
- класс `bot` не вправе назвать актора `cli:root` (`denied{why: actor}`), действие вне перечня
  открытых боту ему не видно — тот же `unknown_op`, что у терминала для закрытого действия, — и в
  журнал не идёт; чтения открыты по политике прав, как терминалу;
- на шлюзе ответ на вопрос канала из чата — действие перечня: журнал от аккаунта администратора,
  повтор нажатия — прежний ответ, а не «уже решено»;
- пачка чтений — одна читающая транзакция: запись, закоммиченная между двумя чтениями пачки, в пачку
  не попадает (те же чтения порознь её видят).

Цена ошибки: действие из чата мимо журнала — кто что сделал, не найти; двойное касание, исполненное
дважды, — два профиля или второй ответ «уже решено» на свой же; экран из пачки, собранный из двух
состояний базы, — устройство, которого уже нет в списке.
"""
from __future__ import annotations

import threading
from datetime import datetime, timezone

import pytest
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from awgbot.agent import serve
from awgbot.agent.identity.model import BindingRef
from awgbot.bot.agent import AgentClient, ApiError, Scope, scope
from tests.unit import test_gw_cfg_apply as _apply
from tests.unit import test_gw_id1_admin as _id1

pytestmark = pytest.mark.integration

conf_dir, svc, host, env_file = _apply.conf_dir, _apply.svc, _apply.host, _id1.env_file
ADMIN = 4242
AT = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _press(uid: int, data: str, mid: int = 41) -> CallbackQuery:
    user = User(id=uid, is_bot=False, first_name="U")
    msg = Message(message_id=mid, date=AT, chat=Chat(id=uid, type="private"), text="x", from_user=user)
    return CallbackQuery(id="1", from_user=user, chat_instance="c", data=data, message=msg)


async def _handle(press: CallbackQuery, update_id: int, handler):
    """Событие через промежуточный слой области — как в диспетчере бота."""
    return await Scope()(handler, press, {"event_update": Update(update_id=update_id, callback_query=press)})


def _journal(agent) -> list[tuple[str, str, str, str]]:
    with agent.kernel.tx() as cur:
        return [tuple(r) for r in cur.execute("SELECT actor, op, target, outcome FROM action_log ORDER BY id")]


@pytest.fixture()
def server(services, monkeypatch):
    """Сервер с администратором в Telegram; боту для проверки механизма открыто заведение профиля."""
    monkeypatch.setattr(serve, "BOT_ACTS", serve.BOT_ACTS | {"users.create"})
    services.agent.identity.admin_put([BindingRef(provider="telegram", subject=str(ADMIN), label="A", handle="")])
    return services


# ── сервер ──────────────────────────────────────────────────────────────────

async def test_an_action_from_a_press_goes_through_rights_and_the_action_log(server):
    agent = AgentClient.connect(serve.inproc(server.agent))

    async def create(event, data):
        return await agent.users.create("Вера", 3)

    created = await _handle(_press(ADMIN, "adm:new"), 1, create)
    assert created.profile.name == "Вера"
    assert _journal(server.agent) == [(f"telegram:{ADMIN}", "users.create", "", "ok")]


async def test_a_second_press_of_the_same_button_does_not_act_twice(server):
    agent = AgentClient.connect(serve.inproc(server.agent))

    async def create(event, data):
        return await agent.users.create("Вера", 3)

    first = await _handle(_press(ADMIN, "adm:new"), 1, create)
    again = await _handle(_press(ADMIN, "adm:new"), 2, create)          # то же сообщение, та же кнопка
    assert again == first
    other = await _handle(_press(ADMIN, "adm:new", mid=42), 3, create)  # другое сообщение — другое нажатие
    assert other.profile.id != first.profile.id
    assert [op for _a, op, _t, _o in _journal(server.agent)] == ["users.create", "users.create"]
    names = [p.name for p in server.agent.users.list(0, 50).items]
    assert names.count("Вера") == 2


async def test_the_bot_class_names_no_terminal_actor(server):
    agent = AgentClient.connect(serve.inproc(server.agent))
    with scope("cli:root", "k"):
        with pytest.raises(ApiError) as e:
            await agent.access.whoami()
    assert (e.value.name, e.value.data.get("why")) == ("denied", "actor")
    with scope(f"telegram:{ADMIN}", "k"):
        who = await agent.access.whoami()
    assert who.actor == f"telegram:{ADMIN}" and "admin" in who.roles


async def test_an_action_outside_the_bot_list_is_unseen_and_not_journaled(services):
    services.agent.identity.admin_put([BindingRef(provider="telegram", subject=str(ADMIN), label="A", handle="")])
    agent = AgentClient.connect(serve.inproc(services.agent))
    assert "users.holder_ensure" not in serve.BOT_ACTS
    with scope(f"telegram:{ADMIN}", "k"):
        with pytest.raises(ApiError) as e:
            await agent.users.holder_ensure(1, "Вера")
        page = await agent.users.list()
    assert e.value.name == "unknown_op"
    assert page.items == () or all(p.name != "Вера" for p in page.items)
    assert _journal(services.agent) == []


async def test_a_call_outside_an_event_has_no_actor(services):
    agent = AgentClient.connect(serve.inproc(services.agent))
    with pytest.raises(ApiError) as e:
        await agent.access.whoami()
    assert (e.value.name, e.value.data.get("why")) == ("denied", "actor")


# ── пачка ───────────────────────────────────────────────────────────────────

def _armed(services, monkeypatch, uid: int):
    """Первое чтение «кто я» после себя предъявляет приглашение аккаунта `uid` из другой нити и
    ждёт, пока запись закоммитится."""
    code = services.create_client("Ксюша", 3, "year").invite_code
    real = services.agent.access.whoami
    fired: list[bool] = []

    def whoami():
        got = real()
        if not fired:
            fired.append(True)
            writer = threading.Thread(target=lambda: services.activate_client(code, uid))
            writer.start()
            writer.join(10)
            assert not writer.is_alive(), "запись между чтениями не закоммитилась"
        return got
    monkeypatch.setattr(services.agent.access, "whoami", whoami)


async def test_a_batch_of_reads_sees_one_state_of_the_base(services, monkeypatch):
    uid = 5150
    _armed(services, monkeypatch, uid)
    agent = AgentClient.connect(serve.inproc(services.agent))
    with scope(f"telegram:{uid}", None):
        before, during = await agent.batch(agent.access.whoami.call(), agent.access.whoami.call())
        after = await agent.access.whoami()
    assert before.roles == during.roles == [] and before.participant is None and during.participant is None
    assert "user" in after.roles, "запись между чтениями не дошла до базы"


async def test_the_same_reads_one_by_one_see_the_write(services, monkeypatch):
    uid = 5151
    _armed(services, monkeypatch, uid)
    agent = AgentClient.connect(serve.inproc(services.agent))
    with scope(f"telegram:{uid}", None):
        before = await agent.access.whoami()
        during = await agent.access.whoami()
    assert before.roles == [] and "user" in during.roles


# ── шлюз ────────────────────────────────────────────────────────────────────

async def test_the_gateway_answer_from_the_chat_is_journaled_and_kept_under_its_key(svc, host, env_file):
    want = _id1._asked(svc, [_id1.tg("222")])
    agent = AgentClient.connect(serve.inproc(svc.agent))
    assert agent.caps == frozenset({"gateway"})

    async def keep(event, data):
        return await agent.gw.answer("admin", want, False)

    first = await _handle(_press(111, "gw:ask:admin:keep"), 1, keep)
    again = await _handle(_press(111, "gw:ask:admin:keep"), 2, keep)
    assert again == first, "повтор нажатия получил другой ответ"
    assert svc.cfg_questions() == [] and _id1._telegram(svc) == ["111"]
    assert [(a, op, o) for a, op, _t, o in _journal(svc.agent)] == [("telegram:111", "gw.answer", "ok")]


async def test_an_action_of_the_gateway_outside_the_list_is_unseen_for_the_bot(svc, host):
    agent = AgentClient.connect(serve.inproc(svc.agent))
    assert "identity.admin_code" in serve.GW_ACTS and "identity.admin_code" not in serve.BOT_ACTS
    with scope("telegram:111", "k"):
        with pytest.raises(ApiError) as e:
            await agent.identity.admin_code("first")
    assert e.value.name == "unknown_op"
