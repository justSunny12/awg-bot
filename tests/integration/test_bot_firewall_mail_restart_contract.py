"""Действия фильтра входа, записи ящика почты и перезапуска AWG с провода класса `bot` (настоящий агент в
процессе).

- включение и выключение фильтра, адрес в список и из списка, подтверждение и откат проверки входа,
  запись ящика мастером и перезапуск AWG сервера открыты боту: что вокруг них (слово шлюзам, «SMB в
  туннеле», своя правка настроек, итог снятой пробы, сверка блокировок после перезапуска) делают тела;
- действие администратора из чата — в журнале действий от `telegram:<номер>` нажавшего; повтор нажатия
  под тем же ключом второй раз не исполняется;
- пользователю и постороннему эти действия закрыты (`denied{role}`), в журнал не идут;
- то, что модуль фильтра даёт только терминалу и ключу API (начало пробы, сверка таблицы, прочие
  порты), боту не открыто.

Цена ошибки: действие из чата мимо журнала — кто снял фильтр или перезапустил AWG, не найти; двойное
касание — два перезапуска AWG подряд; пользователь, включивший фильтр входа сервера, — запертый сервер.
"""
from __future__ import annotations

import pytest

from awgbot.agent import serve
from awgbot.agent.firewall.model import Added, By, Off, Removed, RolledBack, TrialEnd
from awgbot.agent.identity.model import BindingRef
from awgbot.agent.notify.mail.model import Box, Draft
from awgbot.bot.agent import AgentClient, ApiError, scope
from awgbot.proto.types import Port
from tests.fakeagent import MOMENT

pytestmark = pytest.mark.integration

ADMIN, USER = 4242, 5150
OPENED = {"firewall.enable", "firewall.disable", "firewall.allow_add", "firewall.allow_remove", "firewall.confirm",
          "firewall.rollback", "notify.mail.put", "health.restart_awg"}
CLOSED = {"firewall.trial_start", "firewall.sync", "firewall.open_ports_put", "firewall.trial_attach",
          "firewall.tick", "firewall.told", "health.refresh", "notify.mail.send"}
END = TrialEnd(id=3, outcome="confirmed", kind="on", allow=["203.0.113.7"], was=None, now=["203.0.113.7"],
               by=By(channel="terminal", user="admin"), ended_by=None, msg=0, told=True, until=MOMENT)
DRAFT = Draft(login="box@example.org", password="DUMMY", imap_host="imap.example.org", imap_port=Port(993),
              smtp_host="smtp.example.org", smtp_port=Port(587))


def _journal(services) -> list[tuple[str, str, str]]:
    with services.agent.kernel.tx() as cur:
        rows = cur.execute("SELECT actor, op, outcome FROM action_log ORDER BY id")
        return [tuple(r) for r in rows if r[1] != "identity.label_put"]


def _bodies(services, monkeypatch, done: list[str]) -> None:
    """Тела действий — записью вызова и ответом по договору: службы хоста и почтового сервера здесь нет."""
    agent = services.agent
    for module, op, answer in (
            (agent.firewall, "enable", None), (agent.firewall, "disable", Off(trial=None)),
            (agent.firewall, "allow_add", Added(entries=["203.0.113.7"])),
            (agent.firewall, "allow_remove", Removed(allow=[], trial=None)),
            (agent.firewall, "confirm", END), (agent.firewall, "rollback", RolledBack(end=END, fresh=False)),
            (agent.health, "restart_awg", None),
            (agent.mail, "put", Box(login=DRAFT.login, imap_host=DRAFT.imap_host, imap_port=DRAFT.imap_port,
                                    smtp_host=DRAFT.smtp_host, smtp_port=DRAFT.smtp_port))):
        monkeypatch.setattr(module, op, lambda *_a, _op=op, _answer=answer, **_k: done.append(_op) or _answer)


def _client(services) -> AgentClient:
    """Клиент агента над `services.agent` с администратором `ADMIN`. Диспетчер агента берёт методы
    модулей при сборке: подмены тел — до неё."""
    services.agent.identity.admin_put([BindingRef(provider="telegram", subject=str(ADMIN), label="A", handle="")])
    return AgentClient.connect(serve.inproc(services.agent))


async def _as(uid: int, key: str | None, coro_fn):
    with scope(f"telegram:{uid}", key):
        return await coro_fn()


def _calls(agent: AgentClient) -> dict:
    return {
        "firewall.enable": lambda: agent.firewall.enable(),
        "firewall.disable": lambda: agent.firewall.disable(),
        "firewall.allow_add": lambda: agent.firewall.allow_add(["203.0.113.7"]),
        "firewall.allow_remove": lambda: agent.firewall.allow_remove(["203.0.113.7"]),
        "firewall.confirm": lambda: agent.firewall.confirm(3),
        "firewall.rollback": lambda: agent.firewall.rollback(3),
        "notify.mail.put": lambda: agent.mail.put(DRAFT),
        "health.restart_awg": lambda: agent.health.restart_awg(),
    }


def test_the_actions_are_open_to_the_bot_and_the_terminal_ones_are_not():
    assert OPENED <= serve.BOT_ACTS
    assert not CLOSED & serve.BOT_ACTS


async def test_the_admin_acts_from_the_chat_and_the_journal_names_him(services, monkeypatch):
    done: list[str] = []
    _bodies(services, monkeypatch, done)
    agent = _client(services)
    calls = _calls(agent)
    for n, op in enumerate(sorted(OPENED)):
        await _as(ADMIN, f"1:{n}:a", calls[op])
    actor = f"telegram:{ADMIN}"
    assert [(a, op, o) for a, op, o in _journal(services)] == [(actor, op, "ok") for op in sorted(OPENED)]
    assert len(done) == len(OPENED)


@pytest.mark.parametrize("op", ["firewall.disable", "health.restart_awg", "notify.mail.put"])
async def test_a_repeated_press_does_not_act_twice(services, monkeypatch, op):
    done: list[str] = []
    _bodies(services, monkeypatch, done)
    agent = _client(services)
    call = _calls(agent)[op]
    await _as(ADMIN, "1:20:x", call)
    await _as(ADMIN, "1:20:x", call)
    assert len(done) == 1
    assert [o for _a, o, _r in _journal(services)] == [op]


@pytest.mark.parametrize("op", sorted(OPENED))
async def test_a_user_and_a_stranger_are_refused_by_role(services, make_active_client, monkeypatch, op):
    done: list[str] = []
    _bodies(services, monkeypatch, done)
    make_active_client(name="Вера", tg_id=USER)
    agent = _client(services)
    call = _calls(agent)[op]
    for uid in (USER, 7777):
        with pytest.raises(ApiError) as e:
            await _as(uid, f"1:3{uid}:{op}", call)
        assert (e.value.name, e.value.data.get("why")) == ("denied", "role")
    assert _journal(services) == [] and done == []
