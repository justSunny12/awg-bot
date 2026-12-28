"""Тумблеры и ввод значений настроек — одни правила на все разделы: кнопка тумблера пишет положение, которое несёт;
кнопка без положения и незнакомый ключ — устаревшие; введённое вне границ объявления агенту не уходит; отказ, у которого
есть слова, оставляет ввод живым и говорит причину; два сообщения подряд пишут один раз.

Цена ошибки: второе касание мелкого слова возвращает как было; порог 0 % шлёт алерт каждый такт; отказ записи выглядит
как удача — администратор уверен, что тихие часы стоят, а файл прежний.
"""
from __future__ import annotations

import asyncio
import html
import threading

import pytest

from awgbot.agent.settings.model import UNWRITABLE
from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers.admin import settings as _  # noqa: F401 — разделы объявлены
from awgbot.bot.keyboards.settings import terms as kb
from awgbot.bot.settings import section
from awgbot.bot.store import meta
from awgbot.render import chat
from awgbot.render.settings import mailbox, subs, terms
from awgbot.render.settings import server as server_words
from awgbot.render.textfmt.atoms import Toast, toast_cap
from tests5.bot.profiles import _card
from tests5.bot.settings._stand import stand

QUIET, START, CPU = ("quiet_hours.quiet_hours_enabled", "quiet_hours.quiet_hours_start",
                     "resource_alerts.thresholds_percent.cpu")
HOST, NAME = "app.network.server_host", "app.client_config.server_name"
SECTIONS = [section.of(sec) for sec in sorted(section.known())]


# тумблер со своей операцией (`put`) пишет не ключ — его правило проверяет файл раздела
@pytest.mark.parametrize("sec,key", [(s.sec, t.setting.key) for s in SECTIONS for t in s.toggles if t.put is None])
async def test_the_button_writes_the_position_it_names_and_the_screen_offers_the_other(sockdir, sec, key):
    async with stand(sockdir) as h:
        await h.press(SetCB(sec=sec, act="toggle", key=key, val=kb.OFF))
        await h.press(SetCB(sec=sec, act="toggle", key=key, val=kb.OFF))
        assert h.written == [(key, "false")] * 2, "второе касание не возвращает как было"
        offered = SetCB(sec=sec, act="toggle", key=key, val=kb.ON).pack()
        assert offered in _card.datas(h.shown) and len(h.answers) == 2 and all(said for said, _ in h.answers)


@pytest.mark.parametrize("data", [SetCB(sec="notify", act="toggle", key=QUIET), SetCB(sec="notify", act="toggle", key="a.b", val="on"),
                                  SetCB(sec="notify", act="edit", key="a.b"), SetCB(sec="mon", act="toggle", key=QUIET, val="on")])
async def test_a_button_without_a_position_or_of_an_unknown_key_is_stale(sockdir, data):
    async with stand(sockdir) as h:
        await h.press(data)
        assert h.answers == [(Toast.stale, True)] and h.written == [] and _card.bodies(h.s) == []


@pytest.mark.parametrize("sec,key", [(s.sec, f.setting.key) for s in SECTIONS for f in s.fields])
async def test_every_field_asks_over_its_section_and_cancel_brings_the_section_back(sockdir, sec, key):
    async with stand(sockdir) as h:
        await h.press(SetCB(sec=sec, act="edit", key=key))
        back = f"x:{kb.kind(sec)}:0"
        assert back in _card.datas(h.shown) and await h.waiting()
        await h.press(back)
        assert back not in h.shown and not await h.waiting() and h.written == []


@pytest.mark.parametrize("sec,key,bad,good", [
    ("notify", START, ("24", "-1", "час", "", "２"), "0"), ("notify", CPU, ("0", "101", "80%"), "100"),
    ("notify", "app.gateway.temp_alert_c", ("39", "101"), "40"), ("mon", "app.scheduler.monitor_minutes", ("0", "1441"), "1440"),
    ("subs", "pause.monthly_pause_days", ("32",), "0"), ("srv", "app.client_config.mtu", ("1279", "1501"), "1280"),
    ("srv", NAME, ("", "я" * 65), "я" * 64), ("srv", HOST, ("", "a" * 254), "vpn.example.org")])
async def test_input_beyond_the_declaration_is_asked_again_and_never_reaches_the_agent(sockdir, sec, key, bad, good):
    async with stand(sockdir, **{QUIET: "true"}) as h:      # часы видны, пока тумблер включён: подсвечивается их строка
        await h.s.db.run(meta.set_gateways, True)           # порог температуры — строка шлюзов
        await h.press(SetCB(sec=sec, act="edit", key=key))
        for said in bad:
            await h.say(said)
            assert "⚠️" in h.shown and f"x:{kb.kind(sec)}:0" in _card.datas(h.shown) and await h.waiting(), said
        assert h.written == []
        await h.say(good)
        assert h.written == [(key, good)] and "<mark>" in h.shown and not await h.waiting()


@pytest.mark.parametrize("sec,key,refusal,why", [
    ("srv", HOST, ("invalid", {"why": "ip_typo"}), server_words.IP_TYPO),
    ("srv", HOST, ("invalid", {"why": "host"}), server_words.NOT_HOST),
    ("subs", "limits.traffic_bonus_gb", ("failed", {"why": "bonus"}), subs.BONUS_BAD),
    ("notify", START, ("failed", {"why": UNWRITABLE, "file": "f", "line": 3}), terms.unwritable("f", 3))])
async def test_a_refusal_with_words_leaves_the_input_open(sockdir, sec, key, refusal, why):
    async with stand(sockdir) as h:
        await h.press(SetCB(sec=sec, act="edit", key=key))
        h.settings.reset("set")
        h.settings.refuse("set", *refusal)
        await h.say("10")
        assert html.escape(why, quote=False) in h.shown and await h.waiting()
        await h.say("11")                                  # ввод жив: повтор доходит до агента
        assert [v for _, v in h.written] == ["10", "11"]


@pytest.mark.parametrize("refusal, said", [
    (("timeout", {}), chat.TIMED_OUT), (("unavailable", {"why": "closed"}), chat.TIMED_OUT),
    (("failed", {"why": "interrupted"}), chat.INTERRUPTED)], ids=["timeout", "closed", "interrupted"])
async def test_an_unknown_outcome_closes_the_input_and_says_so_over_the_section(sockdir, refusal, said):
    """Значение могло и записаться: ввод закрыт, раздел перечитан — в нём то, что стоит, — и следующее сообщение не пишет."""
    async with stand(sockdir, **{QUIET: "true"}) as h:      # строка часов видна, пока тумблер включён
        await h.press(SetCB(sec="notify", act="edit", key=START))
        h.stored[START] = "5"
        h.settings.reset("set")
        h.settings.refuse("set", *refusal)
        await h.say("5")
        assert said.lower() in h.shown.lower() and not await h.waiting()
        assert SetCB(sec="notify", act="edit", key=START).pack() in _card.datas(h.shown), "под словами — сам раздел"
        await h.say("6")
        assert h.written == [(START, "5")]


async def test_two_messages_at_once_write_once(sockdir):
    gate = threading.Event()
    async with stand(sockdir) as h:
        await h.press(SetCB(sec="notify", act="edit", key=START))
        put = h.stored.__setitem__
        real = h.settings

        def slow(key, value):
            assert gate.wait(10)
            put(key, value)
            from awgbot.agent.settings.model import Value
            return Value(key, "str", value)
        real.reset("set")
        real.answer_with("set", slow)
        first = asyncio.create_task(h.say("5"))
        await asyncio.sleep(0.2)
        second = asyncio.create_task(h.say("6"))
        await asyncio.sleep(0.2)
        gate.set()
        await asyncio.gather(first, second)
        assert h.stored[START] == "5" and h.written == [(START, "5")]


async def test_a_toggle_whose_file_cannot_be_written_says_so_and_keeps_the_screen(sockdir):
    async with stand(sockdir) as h:
        h.settings.reset("set")
        h.settings.refuse("set", "failed", {"why": UNWRITABLE, "file": "f", "line": 0})
        await h.press(SetCB(sec="notify", act="toggle", key=QUIET, val=kb.ON))
        assert h.answers == [(toast_cap(terms.unwritable("f", 0)), True)] and _card.bodies(h.s) == []


async def test_mail_alerts_without_a_mailbox_ask_to_connect_it(sockdir):
    async with stand(sockdir) as h:
        h.settings.reset("set")
        h.settings.refuse("set", "failed", {"why": "no_mailbox"})
        await h.press(SetCB(sec="notify", act="toggle", key="notifications.email_fallback", val=kb.ON))
        assert mailbox.FOR_ALERTS in h.shown and "set:email:do:setup:notify" in _card.datas(h.shown)
        await h.press("x:set_notify:0")
        assert mailbox.FOR_ALERTS not in h.shown and "set:ncl:open::" in _card.datas(h.shown)


async def test_a_value_not_taken_is_shown_as_the_acting_one_and_an_absent_one_by_its_default(sockdir):
    """Записанное руками не принято — агент отдаёт действующее; умолчание вместо него было бы неправдой."""
    from awgbot.agent.settings.model import Value
    async with stand(sockdir) as h:
        h.settings.reset("get")
        h.settings.answer_with("get", lambda keys: [Value(k, "int", "71", refused=True) if "cpu" in k else
                                                    Value(k, "null", "") for k in keys])
        await h.s.db.run(meta.set_gateways, True)          # порог температуры — строка шлюзов
        await h.press(SetCB(sec="notify"))
        assert ">71%</tg-button>" in h.shown and ">75 °C</tg-button>" in h.shown
