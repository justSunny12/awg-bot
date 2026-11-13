"""Устройство-шлюз в чате: назначение из настроек (своё устройство / новая
машина), смена и снятие без токенов, запасной путь через пересланный claim.
Экраны этих путей и отчёт агента после применения — в эталонах
(tests/screens/admin.txt, gateway.txt); здесь — что меняется в БД, ключах линка
и выданных файлах, и ветки, которых в эталонах нет."""
from __future__ import annotations

import base64
import os

import pytest

from awgbot.bot.callbacks import DeviceCB, GwMarkCB, SetCB
from awgbot.bot.handlers import admin as ah
from awgbot.bot.handlers import settings as sh
from awgbot.common import config, settings
from awgbot.util import gwsign
from awgbot.agent.migration.model import DeviceName, Finished
from tests.botagent import Thin
from tests.conftest import FakeCallback, FakeMessage, FakeState
from tests.e2e.test_gateway_slots_ui import _code_ok, _join_msgs

pytestmark = pytest.mark.e2e


def _thin(services):
    """Обработчик над клиентом агента, позванный напрямую от администратора (tests/botagent.Thin)."""
    from awgbot.common import config as _config
    from tests.botagent import Thin
    services.ensure_admin_client()
    return Thin(services, _config.ADMIN_ID, role="admin")


ADMIN = config.ADMIN_ID
PRIV = base64.b64encode(os.urandom(32)).decode()


def _amsg(bot, text=""):
    return FakeMessage(text=text, chat_id=ADMIN, user_id=ADMIN, bot=bot)


def _acb(bot):
    nav = FakeMessage(chat_id=ADMIN, user_id=ADMIN, bot=bot)
    return FakeCallback(message=nav, user_id=ADMIN, bot=bot), nav


def _labels(markup):
    return [b.text for row in markup.inline_keyboard for b in row]


@pytest.fixture()
def gwsetup(services, fake_awg, make_active_client, monkeypatch):
    """Админ с двумя устройствами; ключ линка подменён; скрипт линка не
    запускается — режимы копятся в списке; бандлы — заглушки."""
    # Профиль админа безлимитный, как в жизни: шлюз считается устройством и
    # занимает слот, поэтому фиксированный лимит фикстуры мешал бы его завести.
    admin = make_active_client(name="Админ", tg_id=ADMIN, device_limit=0)
    phone = services.add_device(admin.id, "phone")
    pi = services.add_device(admin.id, "NASPi")
    modes = []
    monkeypatch.setattr(services, "_link_privkey", lambda gw=None: PRIV)
    monkeypatch.setattr(services, "_run_link_script", lambda mode, env=None: modes.append(mode))
    # токен команды подключения — из конфигов линка, которых в тестах нет
    monkeypatch.setattr(services, "_gwjoin_token", lambda slot, jid, **k: f"AWGJ1.DUMMY{slot.id}")
    monkeypatch.setattr(settings, "set_value", lambda k, v: [k])
    # Токен агента живёт в /etc/awg-bot/env — в тестах держим его в памяти.
    token = {"v": ""}
    monkeypatch.setattr(services, "gw_bot_token", lambda slot=None: token["v"])
    monkeypatch.setattr(services, "set_gw_bot_token", lambda t, slot=None: token.__setitem__("v", t))
    monkeypatch.setattr(config, "ROUTING_ENABLED", True)
    monkeypatch.setattr(settings, "get_bool", lambda k, d=False: True if k == "app.routing.enabled" else d)
    monkeypatch.setattr(services, "routing_status", lambda: (True, "ок"))
    monkeypatch.setattr(services, "routing_link_ok", lambda: False)
    monkeypatch.setattr(services, "_probe_slot", lambda g, active=False: "down")
    monkeypatch.setattr(services.agent.link, "ping", lambda slot: None)
    services.modes = modes
    return admin, services.db.get_device(phone.device_id), services.db.get_device(pi.device_id)


def _slot1(services, device_id):
    return services.db.gateway_add(device_id, "awglink", 443, "10.99.99.0/30", slot_id=1)


def _gw_dev_id(services):
    gw = services.active_gateway()
    return gw.device_id if gw else None


def _docs(nav):
    return [s for s in nav.sent if s[0] == "document"]


async def test_settings_assign_existing_device_goes_the_full_way(services, fake_bot, gwsetup):
    """Своё устройство → подтверждение → токен агента: до токена ничего не
    выпущено, после — команда подключения (линк на ключах токена), до кода
    ничего не назначено; верный код — устройство в слоте. Новый шлюз в
    «Шлюзах» не зелёный, пока не поднялся, — эталон adm.rt.one.fresh."""
    _, phone, pi = gwsetup
    cb, nav = _acb(fake_bot)
    await _thin(services)(sh.gateway_pick, cb, GwMarkCB(action="pick", device_id=pi.id))
    st = FakeState()
    cb, nav = _acb(fake_bot)
    await _thin(services)(sh.gateway_mark_yes, cb, GwMarkCB(action="mark_yes", device_id=pi.id), state=st)
    assert _gw_dev_id(services) is None, "назначено до токена"
    msg = _amsg(fake_bot, "123456789:AA-token-value-long-enough-here")
    await _thin(services)(sh.gateway_token_received, msg, st)
    assert services.modes == ["--join-stage"], "линк — на ключах токена"
    assert _gw_dev_id(services) is None, "назначено до кода"
    assert len(_join_msgs(msg)) == 1 and not _docs(msg), msg.sent
    _code_ok(services, 1)
    assert _gw_dev_id(services) == pi.id


async def test_settings_change_gateway_rekeys_and_gives_plain_first_run_file(services, fake_bot, gwsetup):
    """Шлюз был, выбрали другое устройство: линк слота сразу на ключах
    команды (прежние — в .join-prev на случай отмены), до кода шлюз прежний;
    верный код — устройство заменено; никаких токенов старому шлюзу."""
    _, phone, pi = gwsetup
    _slot1(services, pi.id)
    cb, nav = _acb(fake_bot)
    await _thin(services)(sh.gateway_pick, cb, GwMarkCB(action="pick", device_id=phone.id, slot=1))
    # токен бота слота — один на слот: у слота его ещё нет, спрашивается
    st = FakeState()
    cb, nav = _acb(fake_bot)
    await _thin(services)(sh.gateway_mark_yes, cb, GwMarkCB(action="mark_yes", device_id=phone.id, slot=1), state=st)
    assert _gw_dev_id(services) == pi.id, "до токена шлюз прежний"
    msg = _amsg(fake_bot, "123456789:AA-token-value-long-enough-here")
    await _thin(services)(sh.gateway_token_received, msg, st)
    nav = msg
    assert services.modes == ["--join-stage"]
    assert _gw_dev_id(services) == pi.id, "до кода шлюз прежний"
    assert services.gwjoin(1)["kind"] == "replace" and services.gwjoin_replacing(1)
    assert len(_join_msgs(nav)) == 1 and not _docs(nav), nav.sent
    _code_ok(services, 1)
    assert _gw_dev_id(services) == phone.id
    assert services.db.get_device(pi.id).is_gateway == 0
    assert not any("GW1:" in (s[1] or "") for s in nav.sent), "токенов в новой схеме нет"


async def test_settings_new_machine_asks_for_the_agent_token_once(services, fake_bot, gwsetup, monkeypatch):
    """Токен бота-агента спрашивается ЗДЕСЬ и один раз: он уедет шлюзу каналом
    после кода, и установка на шлюзе не задаст ни одного вопроса.
    Приглашение сразу, без подтверждения, — эталон adm.rt.new_ask; при
    известном токене не спрашивается — adm.rt.new_yes.known."""
    _, phone, pi = gwsetup
    stored: dict = {}
    monkeypatch.setattr(services, "gw_bot_token", lambda slot=None: stored.get("t", ""))
    monkeypatch.setattr(services, "set_gw_bot_token",
                        lambda t, slot=None: stored.__setitem__("t", t))
    # новый слот — сразу к токену, без промежуточного подтверждения
    st = FakeState()
    cb, nav = _acb(fake_bot)
    await _thin(services)(sh.gateway_new_ask, cb, GwMarkCB(action="new_ask"), state=st)
    assert _gw_dev_id(services) is None, "без токена ничего не создаём"

    msg = _amsg(fake_bot, "123456789:AA-token-value-long-enough-here")
    await _thin(services)(sh.gateway_token_received, msg, st)
    assert services.modes == ["--join-stage"]
    assert stored["t"].startswith("123456789:")
    assert len(_join_msgs(msg)) == 1 and not _docs(msg), msg.sent
    assert services.gwjoin(1)["device"] == "new", "устройство — только после кода"
    _code_ok(services, 1)
    gw = services.db.get_device(_gw_dev_id(services) or 0)
    assert gw is not None and gw.name == "Шлюз" and gw.id not in (phone.id, pi.id)

    # Токен уже есть — второй раз не спрашиваем: сразу команда
    services.db.gateway_delete(1)
    services.agent.join.save(1, {})
    cb, nav = _acb(fake_bot)
    st2 = FakeState()
    await _thin(services)(sh.gateway_new_yes, cb, GwMarkCB(action="new_yes"), state=st2)
    assert await st2.get_state() is None, "известный токен спрошен заново"
    assert services.gwjoin(1).get("state") == "waiting", f"команда не выпущена: {nav.sent}"


async def test_remove_gateway_from_settings_and_card(services, fake_bot, gwsetup):
    """«Убрать шлюз» (единственный): флаг снят, ключи сменены, маршрутизация
    выключена; карточка устройства снова обычная; повторное снятие —
    сообщение, а не падение. Итог снятия и «и так не назначен» с «⬅️ Назад»
    в «Шлюзы» — эталоны adm.gw.remove_yes.old и adm.gw.remove_yes.none."""
    _, phone, pi = gwsetup
    _slot1(services, pi.id)
    cb, nav = _acb(fake_bot)
    await _thin(services)(sh.gateway_remove_yes, cb, GwMarkCB(action="remove_yes"))
    assert _gw_dev_id(services) is None
    assert services.modes == ["--rekey"]
    assert not any("GW1:" in (s[1] or "") for s in nav.sent)
    cb, nav = _acb(fake_bot)
    from tests.botagent import Thin
    services.ensure_admin_client()
    await Thin(services, ADMIN, role="admin")(ah.admin_device_open, cb, DeviceCB(action="open", device_id=pi.id),
                                              state=FakeState())
    _, markup = next((s[1], s[2]) for s in nav.sent if s[0] == "edit_text")
    assert any("Удалить" in b.text for row in markup.inline_keyboard for b in row)
    # повторное снятие — сообщение, а не падение
    cb, nav = _acb(fake_bot)
    await _thin(services)(sh.gateway_remove_yes, cb, GwMarkCB(action="remove_yes"))
    assert [s for s in nav.sent if s[0] == "edit_text"], "повторное снятие ничего не ответило"
    assert _gw_dev_id(services) is None and services.modes == ["--rekey"], "повторное снятие что-то тронуло"


def test_claim_marks_only_while_no_other_gateway_is_assigned(services, gwsetup):
    """claim (агент присылает его каналом): помечает, когда шлюза нет; при
    назначенном другом шлюзе — отказ с отсылкой в карточку, шлюз прежний."""
    from awgbot.domain.services import ServiceError
    _, phone, pi = gwsetup
    assert services.gateway_claim(gwsign.sign(PRIV, "claim", pi.public_key))["status"] == "marked"
    assert _gw_dev_id(services) == pi.id
    with pytest.raises(ServiceError, match="Заменить устройство можно в карточке шлюза"):
        services.gateway_claim(gwsign.sign(PRIV, "claim", phone.public_key))
    assert _gw_dev_id(services) == pi.id, "claim другого устройства сменил назначенный шлюз"


def test_candidates_are_the_admins_devices_without_the_current_gateway(services, gwsetup, make_active_client):
    _, phone, pi = gwsetup
    client = make_active_client(name="Клиент", tg_id=779)
    services.add_device(client.id, "x")                   # чужое устройство — не кандидат
    assert {d.id for d in services.gateway_candidates()} == {phone.id, pi.id}
    _slot1(services, pi.id)
    assert _gw_dev_id(services) == pi.id
    assert [d.id for d in services.gateway_candidates()] == [phone.id], "текущий шлюз в кандидатах не нужен"
    services.gateway_device_replace(1, phone.id)
    assert _gw_dev_id(services) == phone.id
    assert [d.id for d in services.gateway_candidates()] == [pi.id]


async def test_migration_finish_sends_no_file_to_the_gateway(services, fake_bot, gwsetup, monkeypatch):
    """Финал переезда: двойник шлюза получил флаг и новые ключи — конфиг
    аплинка шлюзу везёт документ, файла нет ни при каком исходе."""
    _, phone, pi = gwsetup
    _slot1(services, pi.id)
    monkeypatch.setattr(services, "migration_available", lambda: True)
    monkeypatch.setattr(services, "migration_running", lambda: True)
    services.ensure_admin_client()                     # администратор — участник: экран переезда ему
    monkeypatch.setattr(services.agent.migration, "finish", lambda: Finished(pairs=1, dropped=[], failed=[]))
    cb, nav = _acb(fake_bot)
    await Thin(services, config.ADMIN_ID, role="admin")(sh.migration_action, cb,
                                                        SetCB(sec="mig", act="do", key="finish!"))
    assert not any(s[0] == "document" for s in nav.sent), "после финала переезда выдан файл"
    monkeypatch.setattr(services.agent.migration, "finish",
                        lambda: Finished(pairs=0, dropped=[], failed=[DeviceName(profile="DUMMY", device="x")]))
    cb, nav = _acb(fake_bot)
    await Thin(services, config.ADMIN_ID, role="admin")(sh.migration_action, cb,
                                                        SetCB(sec="mig", act="do", key="finish!"))
    assert not any(s[0] == "document" for s in nav.sent), "с ошибками финала файл не выдаём"


# ── шлюз и РФ-доступ ─────────────────────────────────────────────────────────

def test_gateway_device_is_out_of_ru_access(services, gwsetup, monkeypatch):
    """Шлюзу РФ-доступ не нужен никогда: его российский трафик на ВПС вернулся
    бы по линку на ту же шлюз. Назначение снимает флаг, а список
    переключателей, счётчики и набор маркировки шлюз не видят — даже если флаг
    остался от прежней версии, где шлюз в списке был (и первым)."""
    admin, phone, pi = gwsetup
    monkeypatch.setattr(services, "reconcile_routing", lambda: None)
    services.set_routing_device(pi.id, True)
    services.set_routing_device(phone.id, True)
    assert services.db.get_device(pi.id).routing_on == 1
    assert {d.id for d in services.routing_devices(admin.id)} == {phone.id, pi.id}

    _slot1(services, pi.id)
    # даже с флагом, оставшимся от прежней версии, — не в списке, не в наборе и не в счёте
    assert services.db.get_device(pi.id).routing_on == 1
    assert [d.id for d in services.routing_devices(admin.id)] == [phone.id], "шлюза в списке нет"
    assert services.routing_device_counts(admin.id) == (1, 1)
    assert pi.address not in sum(services.db.routing_active_addresses(ADMIN).values(), [])
    # «✅ Применить» раздела с отметкой шлюза (id из старой клавиатуры), выдача
    # разрешения владельцу и тумблер по id — шлюз не трогают
    services.db.update_device_fields(pi.id, routing_on=0)
    services.set_routing_devices({pi.id: True, phone.id: True})
    assert services.db.get_device(pi.id).routing_on == 0
    services.db.set_owner_devices_routing(admin.id, True)
    assert services.db.get_device(pi.id).routing_on == 0
    services.set_routing_device(pi.id, True)
    assert services.db.get_device(pi.id).routing_on == 0
