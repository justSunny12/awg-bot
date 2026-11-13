"""Экраны профиля у администратора через диспетчер над настоящим агентом (как в сборке процесса):
охрана входа, мост реестра экранов и действие из чата в журнале агента.

- «✏️ Изменить» по кнопке собирается над агентом (сборка экрана над агентом позвана с ответом «кто я»
  нажавшего), прежний слой экрана не строит;
- после ввода имени (запись — прежним слоем) возврат в «✏️ Изменить» реестр тоже собирает над агентом;
- новое приглашение из чата — действие агента от `telegram:<номер>` администратора, в журнале — с
  целью-профилем; экран приглашения несёт новый код;
- блокировка профиля и вопрос об удалении — экраны над агентом.

Цена ошибки: мост, который не видит данных охраны, молча рисует экран прежним слоем — экран тот же,
но прежний слой снова держит его живым; действие мимо журнала — кто перевыпустил приглашение, не найти.
"""
from __future__ import annotations

import pytest

from awgbot.bot.callbacks import BlockCB, ClientCB
from awgbot.bot.screens import profiles as pf
from awgbot.common import config
from tests.botagent import dispatcher_of
from tests.botkit import Chat

pytestmark = pytest.mark.integration


def _journal(services) -> list[tuple[str, str, str, str]]:
    """Действия журнала, кроме записи имени аккаунта на входе (её пишет охрана входа)."""
    with services.agent.kernel.tx() as cur:
        rows = cur.execute("SELECT actor, op, target, outcome FROM action_log ORDER BY id")
        return [tuple(r) for r in rows if r[1] != "identity.label_put"]


@pytest.fixture()
def chat(services):
    services.ensure_admin_client()
    return Chat(dispatcher_of("client", services), config.ADMIN_ID)


def _spy(monkeypatch, name: str) -> list:
    """Вызовы сборки экрана `name` модуля экранов профиля: номер профиля по порядку."""
    built: list = []
    real = getattr(pf, name)

    async def spy(agent, number, *a, **kw):
        built.append(int(number))
        return await real(agent, number, *a, **kw)
    monkeypatch.setattr(pf, name, spy)
    return built


async def test_the_edit_screen_and_the_return_after_a_rename_are_built_over_the_agent(
        services, chat, make_active_client, monkeypatch):
    c = make_active_client(name="Ксюша", tg_id=5260)
    built = _spy(monkeypatch, "edit_screen")
    await chat.press(ClientCB(action="edit", client_id=c.id))
    await chat.press(ClientCB(action="edit_name", client_id=c.id))
    await chat.say("Ксения")
    assert services.db.get_client(c.id).name == "Ксения"
    assert built == [c.id, c.id], "«✏️ Изменить» собрал прежний слой"
    assert "Ксения" in [x for x in chat.calls if x.head.startswith("+ send")][-1].body


async def test_a_new_invite_from_the_chat_is_journaled_with_the_profile(services, chat):
    pending = services.create_client("Ксюша", 2, "month")
    await chat.press(ClientCB(action="regen_invite", client_id=pending.client_id))
    assert _journal(services) == [(f"telegram:{config.ADMIN_ID}", "users.invite", f"profile:{pending.client_id}", "ok")]
    sent = [x for x in chat.calls if x.head.startswith("+ send")]
    assert sent and pending.invite_code not in sent[-1].body and "start=C" in sent[-1].body


async def test_the_block_and_delete_questions_are_built_over_the_agent(services, chat, make_active_client,
                                                                     monkeypatch):
    c = make_active_client(name="Ксюша", tg_id=5261)
    profiles, deletes = _spy(monkeypatch, "profile"), _spy(monkeypatch, "delete_screen")
    await chat.press(BlockCB(target="cli", action="menu_block", ref=c.id))
    await chat.press(ClientCB(action="delete", client_id=c.id))
    assert profiles == [c.id] and deletes == [c.id]
    assert _journal(services) == []
