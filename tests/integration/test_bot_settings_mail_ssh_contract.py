"""Действия «✉️ E-mail» и «🅿️ Порт» с провода класса `bot` (настоящий агент в процессе).

- проверка записанного ящика, тестовое письмо, отключение ящика и смена порта входа открыты боту;
  запись ящика и действия фильтра входа — нет (вокруг них прежний слой делает своё);
- действие администратора из чата — в журнале действий от `telegram:<номер>` нажавшего, отказ —
  тоже; повтор нажатия под тем же ключом второй раз не исполняется;
- пользователю и постороннему действия ящика и порта закрыты (`denied{role}`), в журнал не идут;
- чтения раздела (ящик, итог проверки, куда слать код; состояние фильтра, порт и владелец sshd)
  администратору открыты.

Цена ошибки: действие из чата мимо журнала — кто отключил ящик или сменил порт, не найти; двойное
касание — два тест-письма или две смены порта; пользователь, сменивший порт входа сервера, —
запертый сервер.
"""
from __future__ import annotations

import pytest

from awgbot.agent import serve
from awgbot.agent.identity.model import BindingRef
from awgbot.proto.types import Port
from awgbot.bot.agent import AgentClient, ApiError, scope

pytestmark = pytest.mark.integration

ADMIN, USER = 4242, 5150
OPENED = {"notify.mail.check", "notify.mail.send_test", "notify.mail.forget", "sshaccess.port_change"}
CLOSED = {"notify.mail.put", "firewall.enable", "firewall.disable", "firewall.allow_add", "firewall.allow_remove",
          "firewall.confirm", "firewall.rollback"}


def _journal(services) -> list[tuple[str, str, str]]:
    with services.agent.kernel.tx() as cur:
        rows = cur.execute("SELECT actor, op, outcome FROM action_log ORDER BY id")
        return [tuple(r) for r in rows if r[1] != "identity.label_put"]


def _client(services) -> AgentClient:
    """Клиент агента над `services.agent` с администратором `ADMIN`. Диспетчер агента берёт методы
    модулей при сборке: подмены тел — до неё."""
    services.agent.identity.admin_put([BindingRef(provider="telegram", subject=str(ADMIN), label="A", handle="")])
    return AgentClient.connect(serve.inproc(services.agent))


async def _as(uid: int, key: str | None, coro_fn):
    with scope(f"telegram:{uid}", key):
        return await coro_fn()


def test_the_mail_and_port_actions_are_open_to_the_bot_and_the_rest_is_not():
    assert OPENED <= serve.BOT_ACTS
    assert not CLOSED & serve.BOT_ACTS


async def test_the_admin_acts_from_the_chat_and_the_journal_names_him(services, monkeypatch):
    monkeypatch.setattr(services.agent.sshaccess, "port_change", lambda port: Port(22))
    agent = _client(services)
    with pytest.raises(ApiError) as e:
        await _as(ADMIN, "1:10:a", lambda: agent.mail.check())
    assert (e.value.name, e.value.data.get("why")) == ("failed", "no_box")
    assert await _as(ADMIN, "1:11:b", lambda: agent.mail.forget()) is False
    assert await _as(ADMIN, "1:12:c", lambda: agent.sshaccess.port_change(2222)) == 22
    actor = f"telegram:{ADMIN}"
    journal = _journal(services)
    assert [(a, op) for a, op, _o in journal] == [(actor, "notify.mail.check"), (actor, "notify.mail.forget"),
                                                  (actor, "sshaccess.port_change")]
    assert journal[0][2] != "ok" and journal[1][2] == journal[2][2] == "ok"


async def test_a_repeated_press_does_not_act_twice(services, monkeypatch):
    changed: list[int] = []
    monkeypatch.setattr(services.agent.sshaccess, "port_change", lambda port: changed.append(int(port)) or Port(22))
    agent = _client(services)
    first = await _as(ADMIN, "1:20:x", lambda: agent.sshaccess.port_change(2222))
    again = await _as(ADMIN, "1:20:x", lambda: agent.sshaccess.port_change(2222))
    assert first == again == 22 and changed == [2222]
    assert [op for _a, op, _o in _journal(services)] == ["sshaccess.port_change"]


@pytest.mark.parametrize("act", ["check", "send_test", "forget", "port"])
async def test_a_user_and_a_stranger_are_refused_by_role(services, make_active_client, act):
    make_active_client(name="Вера", tg_id=USER)
    agent = _client(services)

    def call():
        if act == "port":
            return agent.sshaccess.port_change(2222)
        return getattr(agent.mail, act)()
    for uid in (USER, 7777):
        with pytest.raises(ApiError) as e:
            await _as(uid, f"1:3{uid}:{act}", call)
        assert (e.value.name, e.value.data.get("why")) == ("denied", "role")
    assert _journal(services) == []


async def test_the_admin_reads_the_section_in_one_batch(services, monkeypatch):
    from awgbot.agent.sshaccess.model import PortFact, SshdOwner
    monkeypatch.setattr(services.agent.sshaccess, "port",
                        lambda: PortFact(conf=Port(22), listening=Port(22), ports=[Port(22)], drift=False, known=True))
    monkeypatch.setattr(services.agent.sshaccess, "owner",
                        lambda: SshdOwner(kind="", where="", port=None, detail="", files=[]))
    agent = _client(services)
    box, mark, where, port, owner = await _as(ADMIN, None, lambda: agent.batch(
        agent.mail.box.call(), agent.mail.last_check.call(), agent.mail.resume_where.call(),
        agent.sshaccess.port.call(), agent.sshaccess.owner.call()))
    assert box is None and mark.state == "none" and where.enabled is False
    assert port.listening == 22 and owner.kind == ""
