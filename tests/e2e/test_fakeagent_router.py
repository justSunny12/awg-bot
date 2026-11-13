"""Сквозной путь обработчика бота к подставному агенту (tests/fakeagent.py, tests/botkit.py).

Тестовый роутер: нажатие кнопки читает устройство и переименовывает его через `data["agent"]` —
клиент агента в данных обработчика; сообщение — то же действие под ключом обновления. События
идут через диспетчер aiogram и макет Bot API, как в бою; базы и службы хоста нет.

- чтение и действие доходят до агента от имени нажавшего (`telegram:<номер>`), действие — под ключом
  события «<чат>:<сообщение>:<данные кнопки>.<n>», чтение ключа не несёт; экран пишет ответ агента;
- второе нажатие той же кнопки того же сообщения действие второй раз не исполняет, ответ тот же;
- пачка чтений одного экрана — один обход агента, действий в ней нет;
- отказ, заданный образцом, доходит до обработчика `ApiError` с кодом и кодовыми словами;
- агент молчит — обработчик получает `AgentDown`, а не отказ агента, и действие не записано.

Цена ошибки: обработчик, который зовёт агента мимо области события, действовал бы без актора (агент
отвергнет) или под чужим ключом — двойное нажатие исполнилось бы дважды; молчание агента, принятое
за отказ, показало бы человеку причину, которой не было.
"""
from __future__ import annotations

import pytest
from aiogram import F, Router
from aiogram.types import CallbackQuery, Message

from awgbot.bot.agent import AgentDown, ApiError
from tests.botkit import Chat, dispatcher
from tests.fakeagent import FakeAgent
from tests.fakeagent_samples import DEVICE, PROFILE, USER_TG

pytestmark = pytest.mark.e2e


def _router() -> Router:
    """Обработчики-заглушки: ответ — кодовая строка исхода, без слов для человека."""
    router = Router()

    @router.callback_query(F.data == "dv:rn")
    async def rename(cb: CallbackQuery, agent) -> None:
        try:
            before = await agent.devices.get(DEVICE)
            after = await agent.devices.rename(DEVICE, "Tablet")
        except AgentDown:
            await cb.message.answer("down")
            return
        except ApiError as e:
            await cb.message.answer(f"refused:{e.name}:{e.data.get('why')}")
            return
        await cb.message.answer(f"ok:{before.name}>{after.name}")

    @router.callback_query(F.data == "pr:card")
    async def card(cb: CallbackQuery, agent) -> None:
        profile, usage = await agent.batch(agent.users.get.call(PROFILE), agent.traffic.month.call(PROFILE))
        await cb.message.answer(f"card:{profile.name}:{usage.month.rx}")

    @router.message(F.text == "rename")
    async def typed(message: Message, agent) -> None:
        await agent.devices.rename(DEVICE, "Tablet")
        await message.answer("ok")

    return router


@pytest.fixture()
def fake():
    agent = FakeAgent("client")
    phone = agent.samples["devices.get"]
    agent.answer("devices.rename", lambda device, name: type(phone)(**{**phone.__dict__, "id": device, "name": name}))
    return agent


def _chat(fake) -> Chat:
    return Chat(dispatcher(fake.client(), _router()), USER_TG)


def _sent(chat: Chat) -> list[str]:
    return [c.body for c in chat.calls if c.head.startswith("+ send")]


async def test_a_press_reads_and_acts_as_the_presser_under_the_key_of_the_press(fake):
    chat = _chat(fake)
    await chat.press("dv:rn")
    assert _sent(chat) == ["ok:Phone>Tablet"], "экран не получил ответ агента"
    actor = f"telegram:{USER_TG}"
    assert [(s.op, s.actor) for s in fake.calls] == [("devices.get", actor), ("devices.rename", actor)]
    assert [(d.op, d.actor, d.idem, d.outcome) for d in fake.acts] == [
        ("devices.rename", actor, fake.acts[0].idem, "ok")], "действие не под ключом нажатия"
    key = fake.acts[0].idem
    assert key.startswith(f"{USER_TG}:1:dv:rn:") and key.endswith(".1"), key
    assert fake.acts[0].args == {"device": DEVICE, "name": "Tablet"}


async def test_a_second_press_of_the_same_button_does_not_act_twice(fake):
    chat = _chat(fake)
    await chat.press("dv:rn")
    await chat.press("dv:rn")                       # то же сообщение, та же кнопка — повтор доставки
    assert _sent(chat) == ["ok:Phone>Tablet", "ok:Phone>Tablet"]
    assert len(fake.acts) == 1, "двойное нажатие исполнило действие дважды"
    assert [s.op for s in fake.calls] == ["devices.get", "devices.rename", "devices.get"]


async def test_a_message_acts_under_the_key_of_its_update(fake):
    chat = _chat(fake)
    number = await chat.say("rename")
    assert _sent(chat) == ["ok"]
    assert [(d.actor, d.idem) for d in fake.acts] == [(f"telegram:{USER_TG}", f"u{number}.1")]


async def test_a_screen_of_several_reads_is_one_batch_without_actions(fake):
    chat = _chat(fake)
    await chat.press("pr:card")
    usage = fake.samples["traffic.month"]
    assert _sent(chat) == [f"card:{fake.samples['users.get'].name}:{usage.month.rx}"]
    assert [s.op for s in fake.calls] == ["users.get", "traffic.month"] and fake.acts == []


async def test_a_refusal_from_the_sample_reaches_the_handler_as_an_api_error(fake):
    fake.refuse("devices.rename", "failed", {"why": "name_taken"})
    chat = _chat(fake)
    await chat.press("dv:rn")
    assert _sent(chat) == ["refused:failed:name_taken"]
    assert [(d.op, d.outcome) for d in fake.acts] == [("devices.rename", "failed")]


async def test_a_silent_agent_reaches_the_handler_as_agent_down(fake):
    chat = _chat(fake)
    fake.silence()
    await chat.press("dv:rn")
    assert _sent(chat) == ["down"], "молчание агента принято за его отказ"
    assert fake.calls == [] and fake.acts == []
