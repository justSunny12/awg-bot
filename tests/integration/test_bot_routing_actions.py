"""Действия РФ-доступа администратора и экраны с его строками — через диспетчер роли над настоящим
агентом (как в сборке процесса).

- выключатель доступа: запись — модулем настроек от нажавшего, наборы сводит реакция агента (один
  раз на запись), замер шлюза — действие `routing.probe` от нажавшего; шлюз не пропускает трафик —
  предупреждение со ссылкой на его карточку;
- «✅ Применить» в «Кому доступен» — `routing.profiles_put` от нажавшего (на выдачу и на отзыв), адресатам
  говорит тело операции событиями; «🔄 Обновить списки» — `routing.lists_refresh` с принуждением;
  «🚀 Развернуть» — `routing.provision`; «▶️ Переключить» на карточке слота — `routing.switch`;
- экран «🛰 Шлюзы», главная администратора, главная и «💳 Подписка» пользователя берут РФ-доступ у
  агента, а не у прежнего слоя;
- с провода класса `bot` эти действия — только администратору; повтор под тем же ключом не исполняет
  второй раз.

Цена ошибки: экран или действие, тихо собранные прежним слоем, байт в байт те же — снимки этого не
видят, а журнал не знает, кто разрешил доступ или переложил трафик; выдача без слов адресатам или
со словами дважды; пользователь, открывший себе выдачу разрешений.
"""
from __future__ import annotations

import pytest

from awgbot.agent import serve
from awgbot.bot.agent import AgentClient, ApiError, scope
from awgbot.bot.callbacks import GwSlotCB, Menu, SetCB
from awgbot.common import config, settings
from awgbot.infra import routing as rt
from awgbot.proto import events as ev
from tests import eventkit
from tests.botagent import dispatcher_of
from tests.botkit import Chat

pytestmark = pytest.mark.integration

UID = 5281
ADMIN = int(config.ADMIN_ID)
ON = "app.routing.enabled"


def _boom(*_a, **_k):
    raise AssertionError("прежний слой позван мимо агента")


def _journal(services, prefix: str = "") -> list[tuple[str, str]]:
    with services.agent.kernel.tx() as cur:
        return [(r[0], r[1]) for r in cur.execute("SELECT actor, op FROM action_log ORDER BY id")
                if str(r[1]).startswith(prefix)]


def _sent(chat: Chat) -> list[str]:
    return [c.body or "" for c in chat.calls if c.head.startswith("+ send")]


def _toasts(chat: Chat) -> list[str]:
    return [c.toast for c in chat.calls if c.toast]


@pytest.fixture()
def admin(services, monkeypatch):
    """Администратор с ролью в идентичности, обвязка доступа развёрнута и прочитана при старте, доступ
    выключен; слот шлюза на его устройстве «NASPi»."""
    monkeypatch.setattr(config, "ROUTING_ENABLED", True)
    services.ensure_admin_client()
    settings.set_value(ON, False)
    pi = services.add_device(services.admin_client().id, "NASPi")
    services.db.gateway_add(pi.device_id, "awglink", 443, "10.99.99.0/30", slot_id=1)
    return services


async def test_the_switch_on_writes_reconciles_once_and_probes_from_the_presser(admin, monkeypatch):
    services = admin
    runs: list[str] = []
    monkeypatch.setattr(services, "reconcile_routing", lambda: runs.append("reconcile"))
    monkeypatch.setattr(services.agent.routing, "routing_status", lambda: (True, ""))
    monkeypatch.setattr(services, "routing_probe", lambda: rt.PROBE_DOWN)
    monkeypatch.setattr(services, "bot_username", "test_bot", raising=False)
    for old in ("set_routing_allowed_many", "routing_update_lists", "routing_provision"):
        monkeypatch.setattr(services, old, _boom)
    chat = Chat(dispatcher_of("client", services), ADMIN)
    await chat.press(SetCB(sec="rt", act="toggle", key=ON).pack())
    assert settings.get(ON) is True                       # выключатель в файле (get_bool держит фейк обвязки)
    assert runs == ["reconcile"], "наборы — реакцией агента на запись, один раз"
    actor = f"telegram:{ADMIN}"
    assert _journal(services, "settings.") + _journal(services, "routing.") == [
        (actor, "settings.set"), (actor, "routing.probe")]
    warn = [b for b in _sent(chat) if "не пропускает трафик наружу" in b]
    assert warn and "start=gw-1" in warn[-1] and "NASPi" in warn[-1], _sent(chat)


async def test_the_confirmed_switch_off_reconciles_by_the_reaction(admin, monkeypatch):
    services = admin
    settings.set_value(ON, True)
    runs: list[str] = []
    monkeypatch.setattr(services, "reconcile_routing", lambda: runs.append("reconcile"))
    chat = Chat(dispatcher_of("client", services), ADMIN)
    await chat.press(SetCB(sec="rt", act="do", key="off!").pack())
    assert settings.get(ON) is False and runs == ["reconcile"]
    assert _journal(services, "routing.") == [], "выключение шлюз не замеряет"


async def test_the_grant_is_one_act_per_direction_and_its_body_tells_the_people(admin, make_active_client,
                                                                                monkeypatch):
    services = admin
    settings.set_value(ON, True)
    monkeypatch.setattr(services, "set_routing_allowed_many", _boom)
    vera = make_active_client(name="Вера", tg_id=UID)
    oleg = make_active_client(name="Олег", tg_id=UID + 1)
    services.set_routing_allowed(oleg.id, True)
    eventkit.take(services)
    chat = Chat(dispatcher_of("client", services), ADMIN)
    await chat.press(SetCB(sec="rt_users", act="open").pack())
    await chat.press(SetCB(sec="rt", act="do", key="allow", val=str(vera.id)).pack())
    await chat.press(SetCB(sec="rt", act="do", key="allow", val=str(oleg.id)).pack())
    await chat.press(SetCB(sec="rt", act="do", key="allow_apply").pack())
    assert _journal(services, "routing.profiles_put") == [(f"telegram:{ADMIN}", "routing.profiles_put")] * 2
    assert (services.db.get_client(vera.id).routing_allowed, services.db.get_client(oleg.id).routing_allowed) == (1, 0)
    said = sorted((k, r) for k, _v, r, _p in eventkit.said(services))
    assert said == [(ev.evt_regionalRouting_access_granted, "user"), (ev.evt_regionalRouting_access_revoked, "user")]


async def test_lists_now_are_one_forced_act(admin, monkeypatch):
    services = admin
    settings.set_value(ON, True)
    forced: list[bool] = []
    monkeypatch.setattr(services, "routing_update_lists", _boom)
    monkeypatch.setattr(services.agent.routing, "routing_update_lists", lambda force=False: forced.append(force) or 7)
    chat = Chat(dispatcher_of("client", services), ADMIN)
    await chat.press(SetCB(sec="rt_params", act="open").pack())
    await chat.press(SetCB(sec="rt", act="do", key="lists_refresh").pack())
    assert forced == [True]
    assert _journal(services, "routing.") == [(f"telegram:{ADMIN}", "routing.lists_refresh")]
    assert any("✅ Списки обновлены: 7 записей" in (c.body or "") for c in chat.calls)


async def test_provisioning_is_an_act_of_the_agent(admin, monkeypatch):
    services = admin
    monkeypatch.setattr(services, "routing_provision", _boom)
    monkeypatch.setattr(services.agent.routing, "routing_provision", lambda: "link: awglink up")
    chat = Chat(dispatcher_of("client", services), ADMIN)
    await chat.press(SetCB(sec="rt", act="do", key="provision").pack())
    assert _journal(services, "routing.") == [(f"telegram:{ADMIN}", "routing.provision")]
    assert any(b.startswith("✅ РФ-доступ развёрнут на сервере") for b in _sent(chat)), _sent(chat)


async def test_a_refused_script_is_its_output_in_the_result(admin, monkeypatch):
    from awgbot.agent.kernel.transit import ServiceError
    services = admin

    def refused():
        raise ServiceError("линк до шлюза не отработал:\nСТОП: линк")
    monkeypatch.setattr(services.agent.routing, "routing_provision", refused)
    chat = Chat(dispatcher_of("client", services), ADMIN)
    await chat.press(SetCB(sec="rt", act="do", key="provision").pack())
    said = [b for b in _sent(chat) if "РФ-доступ не развёрнут" in b]
    assert said and "СТОП: линк" in said[-1], _sent(chat)


async def test_switching_traffic_by_hand_is_an_act_of_the_agent(admin, monkeypatch):
    services = admin
    settings.set_value(ON, True)
    pi4 = services.add_device(services.admin_client().id, "Pi4")
    services.db.gateway_add(pi4.device_id, "awglink2", 8443, "10.99.99.4/30", slot_id=2)
    monkeypatch.setattr(services, "gateway_switch", _boom)
    monkeypatch.setattr(rt.marking, "switch_active", lambda iface: None)
    chat = Chat(dispatcher_of("client", services), ADMIN)
    await chat.press(GwSlotCB(action="switch_yes", slot=2).pack())
    assert _journal(services, "routing.") == [(f"telegram:{ADMIN}", "routing.switch")]
    assert services.db.get_state(services._RT_ACTIVE_KEY) == "2"
    assert _toasts(chat)[-1].startswith("Трафик идёт через Pi4"), _toasts(chat)


async def test_a_switch_to_a_missing_slot_is_said_in_the_old_words(admin):
    chat = Chat(dispatcher_of("client", admin), ADMIN)
    await chat.press(GwSlotCB(action="switch_yes", slot=9).pack())
    assert _toasts(chat)[-1] == "Такого шлюза нет"


async def test_the_gateways_screen_reads_the_access_from_the_agent(admin, monkeypatch):
    services = admin
    settings.set_value(ON, True)
    for old in ("routing_status", "routing_lists_info", "routing_provisioned", "gateway_peer_nets_info"):
        monkeypatch.setattr(services, old, _boom)
    chat = Chat(dispatcher_of("client", services), ADMIN)
    await chat.press(SetCB(sec="rt", act="open").pack())
    body = [c.body or "" for c in chat.calls if c.body][-1]
    assert body.startswith("🛰 <b>Шлюзы</b>") and "NASPi" in body, body


async def test_the_main_screens_read_the_access_from_the_agent(admin, make_active_client, monkeypatch):
    services = admin
    settings.set_value(ON, True)
    vera = make_active_client(name="Вера", tg_id=UID)
    services.set_routing_allowed(vera.id, True)
    services.add_device(vera.id, "Телефон")
    for old in ("routing_client_visible", "routing_health_for_client", "routing_profile_on", "routing_admin_status"):
        monkeypatch.setattr(services, old, _boom)
    dp = dispatcher_of("client", services)
    admin_chat, user_chat = Chat(dp, ADMIN), Chat(dp, UID)
    await admin_chat.press(Menu(action="main").pack())
    await user_chat.press(Menu(action="main").pack())
    await user_chat.press(Menu(action="info").pack())
    assert [c for c in admin_chat.calls if c.body] and [c for c in user_chat.calls if c.body]
    user_screens = [c for c in user_chat.calls if c.markup is not None]
    labels = [b.text for c in user_screens for row in c.markup.inline_keyboard for b in row]
    assert any("РФ-доступ" in label for label in labels), labels


# ── провод класса bot ────────────────────────────────────────────────────────

def _client(services) -> AgentClient:
    return AgentClient.connect(serve.inproc(services.agent))


@pytest.mark.parametrize("op, args", [("probe", ()), ("profiles_put", ([1], True, True)),
                                      ("lists_refresh", (True,)), ("provision", ()), ("switch", (1,))])
async def test_the_acts_are_open_to_the_bot_for_the_administrator_only(admin, make_active_client, op, args):
    services = admin
    make_active_client(name="Вера", tg_id=UID)
    assert f"routing.{op}" in serve.BOT_ACTS
    agent = _client(services)
    with scope(f"telegram:{UID}", None), pytest.raises(ApiError) as e:
        await getattr(agent.routing, op)(*args)
    assert (e.value.name, e.value.data.get("why")) == ("denied", "role")


async def test_a_repeated_grant_under_the_same_key_is_not_executed_twice(admin, make_active_client, monkeypatch):
    services = admin
    vera = make_active_client(name="Вера", tg_id=UID)
    runs: list[int] = []
    real = services.agent.routing.profiles_put
    monkeypatch.setattr(services.agent.routing, "profiles_put",
                        lambda profiles, allowed, notify=False: runs.append(1) or real(profiles, allowed, notify))
    agent = _client(services)
    for _ in range(2):
        with scope(f"telegram:{ADMIN}", "1:60:a"):
            await agent.routing.profiles_put([vera.id], True, True)
    assert len(runs) == 1 and len(eventkit.said(services)) == 1
