"""Экраны бота шлюза над агентом шлюза (awgbot/bot/handlers/gateway, bot/screens/gwbot) и то, что
дописано в договор шлюза под них (awgbot/agent/gw/{api,ops,model}.py).

- вопрос с сервера, собранный из вида договора (`Question`), — те же байты, что прежний словарь
  вопроса: ключи линка (с ценой и без), аплинк, аккаунты администратора, почта, копия настроек
  трёх видов;
- снимок панели, «🩺 Здоровье» и «🔀 VPN-транзит» из вида (доли — обратно в дробь) — те же байты,
  что из прежнего снимка, на полном снимке и на снимке прежнего выпуска;
- аплинк, который не встал, отвечает как кончилось и почему не вернулся прежний: итог в чате —
  прежними словами каждого исхода;
- `gw.question_drop_stale` снимает вопрос, поправленный руками, и говорит, снят ли; `gw.admin_mark`
  отмечает диалог администратора с ботом шлюза (условие доставки событий ему); оба — действия бота
  от `telegram:<номер>` в журнале, пользователю — `denied{role}`; номеров сообщений чата в договоре
  нет;
- панель и раздел SSH-доступа идут через агента: прежние методы сервисов экраном не зовутся.

Цена ошибки: поле вопроса, потерянное видом, — «Добавятся:» без аккаунтов или отпечаток «—», и
человек принимает чужих администраторов вслепую; «не поднялся — вернул прежний» вместо «прежний
вернуть не удалось» — человек не идёт в «🩺 Здоровье», а связь с сервером уже под угрозой; экран,
тихо оставшийся на прежнем слое, падает у людей, когда прежний слой снимут.
"""
from __future__ import annotations

import json

import pytest

import awgbot.common.config as cfg
from awgbot.agent import serve
from awgbot.bot import texts
from awgbot.bot.agent import AgentClient, ApiError, scope
from awgbot.bot.handlers import gateway as gh
from awgbot.bot.handlers.gateway import gwask
from awgbot.bot.screens import gwbot
from awgbot.common.gwchan import id1
from awgbot.domain import gwcfg
from awgbot.domain.gateway import GatewayServices, GwStatus
from awgbot.infra.db import Database
from tests import gwbotkit
from tests.conftest import FakeCallback, FakeMessage, FakeState
from tests.e2e.test_gateway_confirm_ui import _asked
from tests.screens.shots_gateway_common import _UPLINK_VALUE
from tests.unit import test_gw_cfg_apply as _apply
from tests.unit.test_agent_gw_views import _bare, _full
from awgbot.domain.gateway.agentmods import gw

pytestmark = pytest.mark.integration

conf_dir = _apply.conf_dir
host = _apply.host
ADMIN = cfg.ADMIN_ID
ADMINS_NEW = [{"p": "telegram", "s": "5550001112", "h": "anna_admin"}]


@pytest.fixture()
def svc(tmp_path, conf_dir, host, monkeypatch):
    d = Database(tmp_path / "gw.db")
    d.init_schema()
    s = GatewayServices(d)
    monkeypatch.setattr(s, "cached_status", lambda max_age: GwStatus(link_up=True, handshake_age=5.0))
    s.db.admin_sync(ADMIN)
    yield s
    d.close()


@pytest.fixture()
def agent(svc):
    return AgentClient.connect(serve.inproc(svc.agent))


def _journal(svc) -> list[tuple[str, str, str]]:
    with svc.agent.kernel.tx() as cur:
        return [tuple(r) for r in cur.execute("SELECT actor, op, outcome FROM action_log ORDER BY id")]


def _uplink(svc, monkeypatch, mine: str = "f00d" * 4) -> str:
    """Вопрос об аплинке: сервер прислал своё, стоящее — другое."""
    monkeypatch.setattr(svc, "cfg_uplink_print", lambda cached=False: mine)
    value = dict(_UPLINK_VALUE)
    server = gwcfg.uplink_print(value["conf"], value["pubkey"], value["prev_pubkey"])
    gw(svc).cfg.hold("uplink", value, server, 18, "9c41" * 4)
    return server


def _keep(svc, why: str, other: bool = False) -> None:
    svc.db.set_state(svc._KEEP_ASK_KEY, json.dumps(
        {"why": why, "other": other, "from": "2026-10-05T14:00:00+03:00", "at": "2026-10-04T21:10:00+03:00",
         "hash": "ab12" * 4, "items": {"conf": {"app.gateway.temp_alert_c": 68}, "fw": {}, "mail": None}},
        ensure_ascii=False))


def _same_text(svc, section: str) -> None:
    q = next(q for q in svc.agent.gw.questions() if q.section == section)
    assert texts.cfg_question_text(gwbot.question_shape(q)) == texts.cfg_question_text(svc.cfg_question(section))


# ── вопрос из вида = прежний вопрос ──────────────────────────────────────────

@pytest.mark.parametrize("carries", [False, True], ids=["idle", "carries"])
def test_the_link_invitation_from_the_view_is_the_bytes_of_the_former_question(svc, host, monkeypatch, carries):
    _asked(svc)
    monkeypatch.setattr(svc, "carries_traffic", lambda: carries)
    _same_text(svc, "link")


def test_the_uplink_and_admin_questions_from_the_view_are_the_bytes_of_the_former(svc, monkeypatch):
    _uplink(svc, monkeypatch)
    gw(svc).cfg.hold("admin", ADMINS_NEW, id1.admin_print(ADMINS_NEW), 18, "9c41" * 4)
    _same_text(svc, "uplink")
    _same_text(svc, "admin")
    q = next(q for q in svc.agent.gw.questions() if q.section == "admin")
    assert [(b.subject, b.handle) for b in q.adds] == [("5550001112", "anna_admin")]
    assert [b.subject for b in q.drops] == [str(ADMIN)]


def test_the_mail_question_from_the_view_is_the_bytes_of_the_former(svc):
    svc.email_save("own@example.org", "DUMMY-own", "imap.example.org", 993, "smtp.example.org", 587)
    svc.apply_cfg(_apply._doc(mail=_apply.MAIL))
    _same_text(svc, "mail")


@pytest.mark.parametrize("why, other", [("restore", False), ("restore", True), ("device", False), ("same", False)])
def test_the_settings_copy_question_from_the_view_is_the_bytes_of_the_former(svc, why, other):
    _keep(svc, why, other)
    section = svc.keep_section()
    _same_text(svc, section)


# ── снимок панели из вида = прежний снимок ───────────────────────────────────

@pytest.mark.parametrize("make", [_full, _bare], ids=["full", "former_release"])
def test_the_panel_health_and_transit_from_the_shape_are_the_bytes_of_the_snapshot(make):
    from awgbot.agent.gw import _views
    st = make()
    shaped = gwbot.status_shape(_views.status(st))
    upd = {"state": "updating", "target": "v4.9.0"}
    chan = {"online": True, "role": "active"}
    assert texts.gateway_panel(shaped, upd, chan, ["admin"], "gwbot") == texts.gateway_panel(st, upd, chan, ["admin"],
                                                                                             "gwbot")
    assert texts.gateway_health(shaped) == texts.gateway_health(st)
    assert texts.gateway_transit_text(shaped, [], None, bot="gwbot") == texts.gateway_transit_text(st, [], None,
                                                                                                   bot="gwbot")
    assert gwbot.has_problems(shaped) == gwbot.has_problems(st)


# ── ответ об аплинке: как кончилось ──────────────────────────────────────────

@pytest.mark.parametrize("how, back, want", [
    ("reverted", "", "⚠️ Новый конфиг аплинка не поднялся — вернул прежний"),
    ("revert_failed", "DUMMY: нет места на диске",
     "🔴 Новый конфиг аплинка не поднялся, прежний вернуть не удалось: DUMMY: нет места на диске. "
     "Загляни в «🩺 Здоровье»; связь с сервером AWG может пропасть"),
    ("refused", "", "⚠️ Новый конфиг аплинка не применён: DUMMY-отказ"),
], ids=["reverted", "revert_failed", "refused"])
def test_a_failed_uplink_answer_says_how_it_ended_in_the_former_words(svc, monkeypatch, how, back, want):
    server = _uplink(svc, monkeypatch)
    monkeypatch.setattr(svc, "cfg_uplink_apply",
                        lambda value: {"ok": False, "error": "DUMMY-отказ", "state": how, "back_why": back})
    answer = svc.agent.gw.answer("uplink", server, True)
    assert (answer.state, answer.how, answer.back_why) == ("failed", how, back)
    assert texts.cfg_answer_text("uplink", True, gwask._note(answer)) == want


# ── дописанные действия ──────────────────────────────────────────────────────

async def test_a_question_changed_by_hand_is_dropped_by_an_action_of_the_bot(svc, agent, monkeypatch):
    _uplink(svc, monkeypatch)
    actor = f"telegram:{ADMIN}"
    with scope(actor, "k-stale-1"):
        assert await agent.gw.question_drop_stale("uplink") is False, "не устаревший вопрос снят"
    monkeypatch.setattr(svc, "cfg_uplink_print", lambda cached=False: "beef" * 4)    # поправили руками
    with scope(actor, "k-stale-2"):
        assert await agent.gw.question_drop_stale("uplink") is True
    assert svc.cfg_questions() == [] and svc.cfg_keep() == {}, "снят с памяткой или не снят"
    assert _journal(svc) == [(actor, "gw.question_drop_stale", "ok")] * 2


async def test_start_of_the_administrator_marks_the_dialog_with_the_gateway_bot(svc, agent, monkeypatch):
    monkeypatch.setattr(svc.agent.attn, "_token", lambda: "123456:DUMMY")
    assert svc.agent.attn.own_channel() is False
    actor = f"telegram:{ADMIN}"
    with scope(actor, "k-mark-1"):
        assert await agent.gw.admin_mark(ADMIN) is True
    with scope(actor, "k-mark-2"):
        assert await agent.gw.admin_mark(ADMIN) is False, "отметка записана второй раз"
    assert svc.agent.attn.own_channel() is True
    assert _journal(svc) == [(actor, "gw.admin_mark", "ok")] * 2


@pytest.mark.parametrize("call", ["question_drop_stale", "admin_mark"])
async def test_a_user_of_the_gateway_bot_is_refused_the_new_actions_by_role(svc, agent, call):
    arg = "uplink" if call == "question_drop_stale" else 999
    with scope("telegram:999", "k-x"), pytest.raises(ApiError) as e:
        await getattr(agent.gw, call)(arg)
    assert (e.value.name, e.value.data) == ("denied", {"why": "role"})


def test_no_message_numbers_go_into_the_gateway_contract():
    """Какое сообщение чата что показывает — отметка интерфейса в хранилище бота, не факт шлюза."""
    import inspect

    from awgbot.agent.gw.api import Api
    from awgbot.proto.ops import ops_of
    for name, fn in ops_of(Api, "gw").items():
        params = set(inspect.signature(fn).parameters)
        assert not params & {"chat", "message", "chat_id", "message_id", "msg"}, name


# ── экраны идут через агента ─────────────────────────────────────────────────

_LEGACY = ("cfg_questions", "cfg_question", "upd_panel", "link_server_bot", "ssh_screen",
           "lan_own_lists", "lan_virtual", "own_status", "keep_mark_msg")


async def test_the_panel_questions_and_the_ssh_section_do_not_call_the_former_services(svc, fake_bot, monkeypatch):
    svc.email_save("own@example.org", "DUMMY-own", "imap.example.org", 993, "smtp.example.org", 587)
    svc.apply_cfg(_apply._doc(mail=_apply.MAIL))
    thin = gwbotkit.thin(svc)
    seen: list[str] = []
    real = svc.agent.mon.panel_status                     # снимок панели — телом модуля шлюза
    monkeypatch.setattr(svc.agent.mon, "panel_status", lambda fresh: seen.append("status") or real(fresh))

    def _poison(name):
        def boom(*a, **kw):
            raise AssertionError(f"экран позвал прежний {name}")
        return boom
    for name in _LEGACY:
        monkeypatch.setattr(svc, name, _poison(name))
    msg = FakeMessage(chat_id=ADMIN, user_id=ADMIN, bot=fake_bot)
    cb = FakeCallback(message=msg, user_id=ADMIN, bot=fake_bot)
    await thin(gh.gw_panel, cb, FakeState())
    await thin(gh.gw_cfg_ask, cb, FakeState())
    await thin(gh.gw_ssh_section, cb, FakeState())
    assert seen == ["status"], seen
    assert any("Почта на шлюзе отличается" in str(s[1]) for s in msg.sent if s[0] == "edit_text"), msg.sent
