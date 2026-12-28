"""«🖥 Сервер AWG» и «🔒 Свой резолвер»: DNS — одна строка на два поля конфига; служба хоста молчит — экран открывается;
решение о своём резолвере с экрана и с уведомления; переезд, который сейчас не начать, назван причиной.

Цена ошибки: вторым адресом в конфиге остался публичный — запросы уходят мимо своего резолвера; половина правки DNS
записана, а экран говорит об отказе; решение с уведомления потеряно.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.migration.model import Generation, MigrationState
from awgbot.bot import screens
from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers.admin.settings import root
from awgbot.bot.keyboards.settings import resolver as kb
from awgbot.bot.middleware import ADMIN
from awgbot.render.panel import admin as panel_words
from awgbot.render.settings import resolver as words
from awgbot.render.settings import server as server_words
from awgbot.render.settings import terms
from tests5.bot.profiles import _card
from tests5.bot.settings._stand import MAIN, MID, PUBLIC, stand

DNS1, DNS2 = "app.client_config.dns1", "app.client_config.dns2"
HOST_DOWN = ("unavailable", {"via": "core", "code": "unavailable"})
MOVE_KIND = ("set_mig_prep", ADMIN)


@pytest.mark.parametrize("said,pair", [("10.8.1.1", ("10.8.1.1", "10.8.1.1")), ("1.1.1.1, 8.8.8.8", ("1.1.1.1", "8.8.8.8")),
                                       ("1.1.1.1 8.8.8.8", ("1.1.1.1", "8.8.8.8"))])
async def test_one_address_goes_to_both_fields_and_the_second_is_written_first(sockdir, said, pair):
    async with stand(sockdir) as h:
        await h.press(SetCB(sec="srv", act="edit", key=DNS1))
        await h.say(said)
        assert h.written == [(DNS2, pair[1]), (DNS1, pair[0])]


@pytest.mark.parametrize("said,why", [("1.1.1.1, 8.8.8.8, 9.9.9.9", server_words.DNS_COUNT), (",", "Пусто"),
                                      ("1.1.1.1, 192.0.2.999", server_words.not_ip("192.0.2.999")),
                                      ("2001:db8::1", server_words.not_ip("2001:db8::1"))])
async def test_what_is_not_one_or_two_addresses_is_asked_again(sockdir, said, why):
    async with stand(sockdir) as h:
        await h.press(SetCB(sec="srv", act="edit", key=DNS1))
        await h.say(said)
        assert why in h.shown and await h.waiting() and h.written == []


@pytest.mark.parametrize("refusal,back", [(("failed", {"why": "unwritable"}), True), (("timeout", {}), False)])
async def test_the_first_address_not_written_brings_the_second_back(sockdir, refusal, back):
    """Исход неизвестен — первый мог и записаться: возвращать второй значило бы развести пару самим."""
    async with stand(sockdir, **{DNS1: "10.8.1.1", DNS2: "10.8.1.1"}) as h:
        await h.press(SetCB(sec="srv", act="edit", key=DNS1))
        h.settings.reset("set")
        h.settings.answer_with("set", lambda key, value: h.settings.get([key])[0])
        h.settings.refuse("set", *refusal)
        h.settings.answer_with("set", lambda key, value: h.settings.get([key])[0])
        await h.say("1.1.1.1")
        assert h.written == [(DNS2, "1.1.1.1"), (DNS1, "1.1.1.1")] + ([(DNS2, "10.8.1.1")] if back else [])
        assert await h.waiting() is back, "повтор — только когда известно, что не записано"


async def test_a_silent_host_service_leaves_the_server_screen_open(sockdir):
    async with stand(sockdir) as h:
        h.modules["peers"].reset("ifaces_strict").refuse("ifaces_strict", *HOST_DOWN)
        h.modules["health"].reset("awg_module").refuse("awg_module", *HOST_DOWN)
        h.modules["migration"].reset("generation").refuse("generation", *HOST_DOWN)
        await h.press(SetCB(sec="srv"))
        assert terms.UNREAD in h.shown and server_words.UNKNOWN in h.shown
        assert f"set:srv:edit:{DNS1}:" in _card.datas(h.shown)


async def test_a_port_that_differs_from_the_settings_is_named(sockdir):
    async with stand(sockdir) as h:
        h.modules["peers"].reset("ifaces_strict").answer("ifaces_strict", [replace(MAIN, declared=51820)])
        await h.press(SetCB(sec="srv"))
        assert server_words.port_differs(51820, 43125) in h.shown


@pytest.mark.parametrize("state,generation,reason", [
    (MigrationState(stage="running", window="awg1"), None, "переезд уже идёт"),
    (MigrationState(stage="running", window="awg1"), 2, "идёт переезд на поколение 2"),
    (MigrationState(stage="prepared", window="awg1"), None, "второй интерфейс уже поднят"),
    (MigrationState(stage="preparing"), None, "второй интерфейс как раз поднимается"),
    (MigrationState(stage="off", restart="awg1"), None, "служба ждёт перезапуска")])
async def test_a_move_that_cannot_start_is_said_on_both_screens_without_its_button(sockdir, state, generation, reason):
    async with stand(sockdir) as h:
        h.modules["migration"].reset("state").answer("state", state).reset("generation").answer(
            "generation", Generation(applied=1, target=2, pending=False, aim=generation))
        await h.press(SetCB(sec="srv"))
        assert reason in h.shown and "set:mig_prep:open::" not in _card.datas(h.shown)
        await h.press(SetCB(sec="dns"))
        assert reason in h.shown and kb.decide(kb.NOW).pack() not in _card.datas(h.shown)
        h.s.tg.sent.clear()
        await h.press(kb.decide(kb.NOW))                   # кнопка прежнего экрана: решение записано, причина — окном
        assert [c["value"] for c in h.modules["resolver"].calls_of("decision_put")] == ["pending"]
        [(said, alert)] = h.answers
        assert reason in said and alert and "set:srv:" in "".join(_card.datas(h.shown))


async def test_moving_now_writes_the_decision_and_opens_the_preparation(sockdir, monkeypatch):
    async def move(_ref, **_):
        return "<p>move</p>", screens.InlineKeyboardMarkup(inline_keyboard=[])
    monkeypatch.setitem(screens._BUILDERS, MOVE_KIND, move)
    async with stand(sockdir) as h:
        await h.press(SetCB(sec="dns"))
        await h.press(kb.decide(kb.NOW))
        assert [c["value"] for c in h.modules["resolver"].calls_of("decision_put")] == ["pending"]
        assert h.shown == "<p>move</p>" and h.answers[-1] == ("", False)


@pytest.mark.parametrize("key,value,said", [(kb.LATER, "pending", words.LATER), (kb.NEVER, "dismissed", words.NEVER)])
@pytest.mark.parametrize("mid", [MID, MID + 1], ids=["screen", "notification"])
async def test_a_decision_is_written_from_the_screen_and_from_the_notification(sockdir, key, value, said, mid):
    """С уведомления экран приходит новым меню, а само оно теряет кнопки решений."""
    async with stand(sockdir) as h:
        await h.press(kb.decide(key), mid=mid)
        assert [c["value"] for c in h.modules["resolver"].calls_of("decision_put")] == [value]
        assert h.answers == [(said, False)] and "set:srv:edit:" in "".join(_card.datas(h.shown))
        methods = [m.__api_method__ for m in h.s.tg.sent]
        assert ("editMessageReplyMarkup" in methods) == (mid != MID)


async def test_a_resolver_already_own_opens_the_server(sockdir):
    async with stand(sockdir) as h:
        h.modules["resolver"].reset("users").answer("users", replace(PUBLIC, dns1="10.8.1.1", dns2="10.8.1.1", mode="private"))
        await h.press(SetCB(sec="dns"))
        assert server_words.OWN in h.shown and words.NOW_PUBLIC not in h.shown


async def test_the_root_opens_without_what_could_not_be_read(sockdir, monkeypatch):
    """Корень — куда идут чинить: ни одно из прочих чтений не отвечает, интерфейсы молчат дольше отведённого — разделы
    стоят дверями, прочитанное сказано."""
    monkeypatch.setattr(root, "HOST_WAIT_S", 0.2)
    async with stand(sockdir) as h:
        for name, ops in (("updates", ("installed", "state")), ("firewall", ("filter",)), ("backups", ("state",))):
            for op in ops:
                h.modules[name].reset(op).refuse(op, "failed", {"why": "script"})
        h.modules["notify.mail"].reset("box").refuse("box", "failed", {"why": "script"})

        def hang():
            import time
            time.sleep(1.0)
            return [MAIN]
        h.modules["peers"].reset("ifaces_strict").answer_with("ifaces_strict", hang)
        await h.press(SetCB(sec="root"))
        doors = _card.datas(h.shown)
        assert [d for d in doors if d.startswith("set:")] == [f"set:{s}:open::" for s in (
            "notify", "srv", "rt", "fw", "email", "subs", "backup", "mon", "svc", "upd")]
        assert "свой DNS выкл" in h.shown and "порт" not in h.shown and "не подключена" not in h.shown
        assert "отсрочка 14 дн." in h.shown and "1-го в 12:00" in h.shown and "ключевой фразы" not in h.shown


async def test_the_root_says_there_are_no_gateways_only_while_there_are_none(sockdir):
    from awgbot.bot.store import meta
    async with stand(sockdir) as h:
        for name, ops in (("updates", ("installed", "state")), ("firewall", ("filter",)), ("backups", ("state",))):
            for op in ops:
                h.modules[name].reset(op).refuse(op, "failed", {"why": "script"})
        await h.press(SetCB(sec="root"))
        assert panel_words.GATEWAYS in h.shown
        await h.s.db.run(meta.set_gateways, True)
        h.s.gate.forget(None)
        await h.press(SetCB(sec="root"))
        assert panel_words.GATEWAYS not in h.shown
