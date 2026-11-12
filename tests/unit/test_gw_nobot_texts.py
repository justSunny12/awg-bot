"""Шлюз без бота в текстах бота сервера: кто считается шлюзом без бота и как
строки, отправляющие человека в чат бота шлюза, выглядят по слоту без бота.

Правило: бота нет — по решению администратора или у шлюза новой формы канала
со снимком без адаптера Telegram; шлюз новой формы, от которого снимка ещё не
было, — с ботом («нет данных» не значит «бота нет»). У слота с ботом каждая
строка — прежняя, байт в байт: вариант включает только пометка no_bot.

Цена ошибки: карточка слота с ботом, отправляющая к команде на шлюзе, — человек
ищет терминал, а ответить можно было в чате; слот без бота, отправляющий в чат
бота шлюза, — чата нет, вопрос шлюза висит.
"""
from __future__ import annotations

import types

import pytest

from awgbot.bot import gwbot
from awgbot.bot.texts import migration as tm
from awgbot.bot.texts.routing import card, dialogs, join, slots
from awgbot.common import idwire
from awgbot.common.gwchan import id1

ASK = "<code>sudo awg-bot ask</code>"
NEW = ("cfg1", "confirm1", id1.CAP)
PRIOR = ("cfg1", "confirm1")
TG = {"p": idwire.PROVIDER, "handle": "DUMMY_gw_bot", "name": "DUMMY"}


# ── кто без бота ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("off, caps, snap, want", [
    (True, PRIOR, {}, False),                                  # решение записано, а шлюз на связи прежней формой: его бот жив
    (True, (), {}, True),                                      # решение администратора, шлюз ещё не подключался
    (True, NEW, {"adapters": [TG]}, True),                     # решение — и при боте в прежнем снимке
    (False, NEW, {"adapters": []}, True),                      # новая форма, адаптеров нет
    (False, NEW, {"adapters": [TG]}, False),                   # новая форма, бот есть
    (False, NEW, {}, False),                                   # снимка новой формы ещё не было
    (False, NEW, {"agent_bot": {"username": "x"}}, False),     # снимок прежней формы
    (False, PRIOR, {"adapters": []}, False),                   # шлюз прежней формы — не по снимку
    (False, (), None, False),
])
def test_who_is_without_a_bot(off, caps, snap, want):
    assert gwbot.without_bot(off, caps, snap) is want


class _Svc:
    def __init__(self, off=(), caps=None, snaps=None, names=None):
        self.off, self.caps, self.snaps, self.names = set(off), caps or {}, snaps or {}, names or {}
        self.db = types.SimpleNamespace(gateways=lambda: [types.SimpleNamespace(id=n) for n in self.names])

    def gateway_bot_is_off(self, slot):
        return slot in self.off

    def gwlink_agent_caps(self, slot):
        return list(self.caps.get(slot, ()))

    def gwlink_snapshot(self, slot):
        return dict(self.snaps.get(slot, {}))

    def _gw_display(self, gw):
        return self.names[gw.id]


async def test_removable_only_for_the_new_form_with_a_bot():
    svc = _Svc(off={3}, caps={1: NEW, 2: PRIOR, 3: NEW})
    assert [await gwbot.removable(svc, s) for s in (1, 2, 3)] == [True, False, False]


async def test_services_without_the_reads_mean_a_gateway_with_a_bot():
    """Подставные сервисы прежних тестов без этих чтений — слот с ботом: экран прежний."""
    assert await gwbot.no_bot(object(), 1) is False
    assert await gwbot.removable(object(), 1) is False


async def test_mark_and_names():
    svc = _Svc(off={2, 3}, names={1: "«A»", 2: "«B»", 3: "«A»"})
    st = {"gateway": types.SimpleNamespace(id=2)}
    assert (await gwbot.mark(svc, st))["no_bot"] is True
    # одно имя у шлюза с ботом и без — считается шлюзом с ботом: строка прежняя
    assert await gwbot.no_bot_names(svc) == frozenset({"«B»"})


# ── карточка слота: варианты и прежние строки ───────────────────────────────

def _cfg_ch(**cfg) -> dict:
    return {"ever": True, "online": True, "has_snap": True, "agent": "5.0.0", "cfg": cfg}


@pytest.mark.parametrize("cfg", [
    {"wait": ["uplink"], "uplink_fp": "ab12"},
    {"wait": ["mail"]},
    {"wait": ["admin"]},
    {"failed": {"env": "DUMMY"}},
])
def test_channel_questions_point_to_the_command_without_a_bot(cfg):
    ch = _cfg_ch(**cfg)
    with_bot = card.channel_lines(ch, True)
    assert card.channel_lines(ch, True, no_bot=False) == with_bot, "у слота с ботом строки прежние"
    without = card.channel_lines(ch, True, no_bot=True)
    assert without != with_bot
    if "failed" in cfg:
        assert without[1][0].endswith(card.NOT_APPLIED_TAIL_NO_BOT) and with_bot[1][0].endswith(card.NOT_APPLIED_TAIL)
    else:
        assert ASK in without[1][0]


def test_restore_advice_without_a_bot():
    ch = {"ever": True, "online": True, "peer_nets": {"ok": False, "missing": ["192.0.2.0/24"]}}
    with_bot = card.channel_lines(ch, True)[1][0]
    assert card.RESTORE_BTN in with_bot
    without = card.channel_lines(ch, True, no_bot=True)[1][0]
    assert card.RESTORE_NO_BOT in without and card.RESTORE_BTN not in without


def test_more_and_keep_lines():
    cfg = {"declined": ["mail"]}
    assert card.cfg_more_lines(cfg, no_bot=False) == card.cfg_more_lines(cfg)
    assert card.cfg_more_lines(cfg, no_bot=True) != card.cfg_more_lines(cfg)
    for asked in ("device", "same", ""):
        keep = {"state": "asked", "asked": asked}
        assert card.keep_line(keep, {"username": "DUMMY_gw_bot"}, no_bot=False) == card.keep_line(
            keep, {"username": "DUMMY_gw_bot"})
        without = card.keep_line(keep, {"username": "DUMMY_gw_bot"}, no_bot=True)
        assert without.endswith(ASK) and "t.me" not in without
    assert card.keep_line({"state": "saved", "at": ""}, no_bot=True) == card.keep_line({"state": "saved", "at": ""})


def test_smb_and_lists_failure_details_without_a_bot():
    svc = {"own": 0, "peer": 1, "state": "failed", "error": "DUMMY"}
    assert card.services_line(svc) == card.services_line(svc, no_bot=False)
    assert "sudo awg-bot call gw.health" in card.services_line(svc, no_bot=True)
    own = {"vpn": 1, "state": "failed", "error": "DUMMY"}
    assert card.own_lists_line(own) == card.own_lists_line(own, no_bot=False)
    assert "sudo awg-bot call gw.health" in card.own_lists_line(own, no_bot=True)
    assert slots._slot_note("old_agent", None, "", "x", "y", no_bot=True) == slots._slot_note("old_agent", None, "", "x", "y")


def _gw_state(**over) -> dict:
    gw = types.SimpleNamespace(id=1, link_if="awglink", link_port=443, lan_subnets=[], lan_mode=0, label="")
    dev = types.SimpleNamespace(name="NASPi", traffic_rx_month=0, traffic_tx_month=0)
    return {"gateway": gw, "device": dev, "rekey": {"state": "asked", "fp": "ab12"},
            "agent_bot": {"username": "DUMMY_gw_bot", "name": "DUMMY"}, **over}


def test_the_card_of_a_slot_with_a_bot_is_the_prior_one():
    st = _gw_state()
    assert card.gateway_card_text({**st, "no_bot": False}, [st]) == card.gateway_card_text(st, [st])


def test_the_card_without_a_bot_has_its_line_and_no_bot_link():
    st = _gw_state(no_bot=True)
    text = card.gateway_card_text(st, [st])
    assert card.NO_BOT_LINE in text and "DUMMY_gw_bot" not in text
    assert ASK in text                                        # ключи линка ждут ответа командой
    assert card.NO_BOT_LINE not in card.gateway_card_text(_gw_state(), [_gw_state()])


# ── диалоги, итоги и сообщения подключения ──────────────────────────────────

def test_keys_dialog_and_notes():
    st = _gw_state(active=True)
    assert dialogs.gateway_keys_ask({**st, "no_bot": False}, True) == dialogs.gateway_keys_ask(st, True)
    assert ASK in dialogs.gateway_keys_ask({**st, "no_bot": True}, True)
    assert dialogs.gateway_keys_note(True) == dialogs.GATEWAY_KEYS_SENT
    assert dialogs.gateway_keys_note(False) == dialogs.GATEWAY_KEYS_QUEUED
    assert ASK in dialogs.gateway_keys_note(True, True) and ASK in dialogs.gateway_keys_note(False, True)


def test_router_placeholder_without_a_bot():
    base = dialogs.gateway_router_text("NASPi", "192.0.2.0/24")
    assert dialogs.gateway_router_text("NASPi", "192.0.2.0/24", no_bot=False) == base
    assert dialogs.gateway_router_text("NASPi", "192.0.2.0/24", no_bot=True) != base
    with_addr = dialogs.gateway_router_text("NASPi", "192.0.2.0/24", "192.0.2.10")
    assert dialogs.gateway_router_text("NASPi", "192.0.2.0/24", "192.0.2.10", no_bot=True) == with_addr


def test_bot_off_texts_escape_the_name():
    assert "&lt;b&gt;" in dialogs.gateway_bot_off_ask("<b>")
    for online in (True, False):
        assert "&lt;b&gt;" in dialogs.gateway_bot_off_done("<b>", online) and ASK in dialogs.gateway_bot_off_done("x", online)
    assert dialogs.gateway_bot_off_done("x", True) != dialogs.gateway_bot_off_done("x", False)


def test_join_texts_without_a_bot_do_not_promise_the_bot():
    st = {"name": "Шлюз 2", "kind": "new"}
    off = {**st, "bot": "off"}
    assert join.join_accepted(off) != join.join_accepted(st)
    assert join.join_done(st, "1.2.3", "DUMMY_gw_bot").count("DUMMY_gw_bot") == 1
    done = join.join_done(off, "1.2.3", "DUMMY_gw_bot")
    assert "DUMMY_gw_bot" not in done and ASK in done and "v1.2.3" in done


def test_migration_finish_without_a_bot():
    old = [("«NASPi»", {"username": "DUMMY_gw_bot", "name": "DUMMY"})]
    base = tm.migration_finish_confirm([], old)
    assert tm.migration_finish_confirm([], old, no_bot=frozenset()) == base
    text = tm.migration_finish_confirm([], old, no_bot=frozenset({"«NASPi»"}))
    assert "DUMMY_gw_bot" not in text and ASK in text
    assert text.splitlines()[0] == base.splitlines()[0]
