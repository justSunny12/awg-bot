"""«🛟 Резерв», экран роли администратора второго сервера и загородка без кворума на подставном агенте:
диспетчер aiogram, макет Bot API — без базы агента и прежнего слоя.

- раздел: пары нет — раздел без пары из `reserve.unpaired`, пара есть — карточка из `reserve.card`;
  тексты и кнопки — ответ агента, а не файлы и база;
- «🆘 Аварийный код», вопрос «🔄 Сменить код» (без пары — всплывашка, без обращения к действиям),
  экран роли разделом карточки («🛰 Для …») — чтения агента от нажавшего;
- «✏️ Ввести код» под сообщением приглашения: кнопка прежнего приглашения, приглашение пропало,
  резерв ещё не подключился — всплывашки без ввода; можно — приглашение к вводу кода;
- /start в роли: отметка «открыл бот» — действие от того, кто нажал, под ключом события, затем экран
  роли; любой текст и «🔄 Обновить» — тот же экран без действий;
- «🔑 Ввести аварийный код»: приём закрыт — всплывашка без ввода; открыт — приглашение на месте
  экрана; «⬅️ Отмена» — экран роли;
- загородка: агент говорит «лишён кворума» — кнопка вне «🛟 Резерв» отвечает всплывашкой, кнопки
  раздела проходят мимо; чтение не удалось — загородки нет (как у прежней проверки).

Цена ошибки: экран резерва над прежним слоем после перехода на агента; отметка «открыл бот» без ключа
события — повтор /start пишет её дважды, мимо журнала; загородка, закрывающая администратору всё при
сбое чтения, — он не попадёт даже в «🛟 Резерв», чтобы перевести пользователей.
"""
from __future__ import annotations

import pytest
from aiogram import Router

from awgbot.agent.access.model import Who
from awgbot.agent.reserve import model as m
from awgbot.bot.agent import AgentClient, scope
from awgbot.bot.callbacks import Menu, PeerCB, RsvCB
from awgbot.bot.handlers import fenced, peeradmin, peercode
from awgbot.bot.handlers.settings import router as settings_router
from awgbot.bot.keyboards import reserve as rkb
from awgbot.bot.screens import reserve as rs
from awgbot.bot.store import Store
from awgbot.bot.texts.reserve import pairing as pairing_t, peeradmin as pt, quorum as qt, section as st_t
from tests.botkit import Chat, dispatcher
from tests.fakeagent import FakeAgent, fill
from tests.fakeagent_samples import ADMIN_TG

pytestmark = pytest.mark.e2e

PEER_TG = 4343
PEER_WHO = Who(actor=f"telegram:{PEER_TG}", participant=9, roles=["peer_admin"], profile=None, holder=None, held=[],
               name="Peer")
CARD = fill(m.Card, peer=m.CardPeer(name="Beta", host="198.51.100.7"), ready=True, rf_on=True, has_gateway=True,
            peer_state=m.PeerSide(version="4.9.0", ready=True, same_base=False, caps=[]), online=True,
            dir_out=m.Direction(ok=True, why=""), dir_in=m.Direction(ok=True, why=""), out="home", inn="idle",
            seen="ok", healthy_s=300)
PEER_VIEW = fill(m.PeerAdmin, peer=m.PeerRef(name="Alpha"), me="Beta", version="4.9.0", awg_ok=True,
                 link_online=True, my_ready=True, direction_in=m.Direction(ok=True, why=""), seen="ok")


def _detach(*routers: Router) -> tuple[Router, ...]:
    for router in routers:
        router._parent_router = None                 # роутеры модульные: отцепить от диспетчера соседнего теста
    return routers


def _admin(fake: FakeAgent, tmp_path, *routers: Router) -> Chat:
    dp = dispatcher(AgentClient.connect(fake), *_detach(*routers), role="admin", store=Store(str(tmp_path / "ui.db")))
    return Chat(dp, ADMIN_TG)


def _peer(fake: FakeAgent, tmp_path) -> Chat:
    fake.answer("access.whoami", PEER_WHO)
    dp = dispatcher(AgentClient.connect(fake), *_detach(peercode.router, peeradmin.router), role="peer_admin",
                    store=Store(str(tmp_path / "ui.db")))
    return Chat(dp, PEER_TG)


async def _screen(fake: FakeAgent):
    with scope(f"telegram:{ADMIN_TG}", None):
        return await rs.screen(AgentClient.connect(fake), None)


def _reads(fake: FakeAgent) -> list[str]:
    return [s.op for s in fake.calls if s.op != "access.whoami"]


def _shown(chat: Chat):
    return [c for c in chat.calls if c.head.startswith(("+ send", "= edit"))]


def _labels(markup) -> list[str]:
    return [b.text for row in markup.inline_keyboard for b in row]


def _toasts(chat: Chat) -> list[str]:
    return [c.toast for c in chat.calls if c.toast]


# ── раздел ──────────────────────────────────────────────────────────────────

async def test_without_a_pair_the_section_is_the_unpaired_read():
    fake = FakeAgent()
    text, markup = await _screen(fake)
    s = fake.samples["reserve.unpaired"]
    assert text == st_t.section_text(rs.section_dict(s))
    assert _labels(markup) == _labels(rkb.section(s.ready, invite_live=s.invite_live, accepting=s.accepting))
    assert _reads(fake) == ["reserve.card", "reserve.unpaired"]


async def test_with_a_pair_the_card_is_the_card_read():
    fake = FakeAgent()
    fake.answer("reserve.card", CARD)
    text, markup = await _screen(fake)
    assert text == st_t.card_text(rs.card_dict(CARD, {}, {}), "")
    assert _labels(markup) == _labels(rkb.card(ready=True, rf_on=True, has_gateway=True, ret_immediate=False,
                                               name="Beta", can_move=True, can_evict=True, can_return=False,
                                               self_admin=False, can_force=True, pult=False, can_rearm=False))
    assert _reads(fake) == ["reserve.card"], "раздел без пары читается и при паре"


# ── кнопки карточки ─────────────────────────────────────────────────────────

async def test_the_emergency_screen_and_the_new_code_question_read_the_agent(tmp_path):
    fake = FakeAgent()
    fake.answer("reserve.emergency", m.Emergency(paired=True, has_code=True, shown_at="", peer_name="Beta",
                                                 peer_bot="beta_vpn_bot"))
    chat = _admin(fake, tmp_path, settings_router)
    await chat.press(RsvCB(action="emerg").pack())
    shown = _shown(chat)[-1]
    assert shown.body == st_t.emergency_text(True, "")
    assert any(getattr(b, "url", None) == "https://t.me/beta_vpn_bot" for row in shown.markup.inline_keyboard for b in row)
    await chat.press(RsvCB(action="new_code").pack())
    assert _shown(chat)[-1].body == st_t.new_code_dialog("Beta")
    assert not fake.acts, "вопрос смены кода что-то сделал"


async def test_the_new_code_question_without_a_pair_is_a_toast(tmp_path):
    fake = FakeAgent()
    chat = _admin(fake, tmp_path, settings_router)
    await chat.press(RsvCB(action="new_code").pack())
    assert _toasts(chat) and not _shown(chat) and not fake.acts


async def test_the_role_section_of_the_card_is_the_role_screen_with_back(tmp_path):
    fake = FakeAgent()
    fake.answer("reserve.peer_admin", PEER_VIEW)
    chat = _admin(fake, tmp_path, settings_router)
    await chat.press(RsvCB(action="role").pack())
    shown = _shown(chat)[-1]
    assert shown.body == pt.screen(rs.peer_admin_dict(PEER_VIEW))
    assert _labels(shown.markup) == _labels(rkb.peer_admin(code_needed=False, in_card=True))
    assert [s.actor for s in fake.calls if s.op == "reserve.peer_admin"] == [f"telegram:{ADMIN_TG}"]


@pytest.mark.parametrize("pairing, pid, toast", [
    (m.Pairing(id="0123", wait="ask"), "9999", pairing_t.CODE_GONE),     # кнопка прежнего приглашения
    (m.Pairing(id="", wait="gone"), "", pairing_t.CODE_GONE),
    (m.Pairing(id="0123", wait="wait"), "0123", pairing_t.CODE_WAIT),
])
async def test_enter_code_that_cannot_be_entered_is_a_toast_and_no_input(tmp_path, pairing, pid, toast):
    fake = FakeAgent()
    fake.answer("reserve.pairing", pairing)
    chat = _admin(fake, tmp_path, settings_router)
    await chat.press(RsvCB(action="code", pid=pid).pack())
    assert _toasts(chat) == [toast] and not [c for c in chat.calls if c.head.startswith("+ send")]


async def test_enter_code_when_it_can_be_entered_asks_for_it(tmp_path):
    fake = FakeAgent()
    fake.answer("reserve.pairing", m.Pairing(id="0123", wait="ask"))
    chat = _admin(fake, tmp_path, settings_router)
    await chat.press(RsvCB(action="code", pid="0123").pack())
    assert [c.body for c in chat.calls if c.head.startswith("+ send")] == [pairing_t.CODE_PROMPT]
    assert not fake.acts


# ── роль администратора второго сервера ─────────────────────────────────────

async def test_start_marks_the_account_under_the_event_key_and_draws_the_role_screen(tmp_path):
    fake = FakeAgent()
    fake.answer("reserve.peer_admin", PEER_VIEW)
    chat = _peer(fake, tmp_path)
    await chat.say("/start")
    [done] = fake.acts
    assert (done.op, done.actor, done.outcome) == ("reserve.peer_admin_opened", f"telegram:{PEER_TG}", "ok")
    assert done.idem, "отметка «открыл бот» без ключа события"
    assert _shown(chat)[-1].body == pt.screen(rs.peer_admin_dict(PEER_VIEW))
    await chat.say("привет")
    await chat.press(PeerCB(action="refresh").pack())
    assert len(fake.acts) == 1, "текст и «🔄 Обновить» что-то сделали"
    assert [c.body for c in _shown(chat)][-2:] == [pt.screen(rs.peer_admin_dict(PEER_VIEW))] * 2


async def test_the_code_button_with_the_window_closed_is_a_toast_and_no_input(tmp_path):
    fake = FakeAgent()
    chat = _peer(fake, tmp_path)
    await chat.press(PeerCB(action="code").pack())
    assert _toasts(chat) and not _shown(chat)
    await chat.say("AAAA-BBBB")                       # ввода нет — текст уходит общему ответу роли
    assert _shown(chat)[-1].body == pt.screen(rs.peer_admin_dict(fake.samples["reserve.peer_admin"]))


async def test_the_code_button_with_the_window_open_asks_in_place_and_cancel_returns(tmp_path):
    fake = FakeAgent()
    prompt = m.CodePrompt(open=True, peer="Alpha", me="Beta", since="2026-11-13T10:00:00+03:00", code_by="link",
                          record="vpn.example.org")
    fake.answer("reserve.code_prompt", prompt)
    fake.answer("reserve.peer_admin", PEER_VIEW)
    chat = _peer(fake, tmp_path)
    await chat.press(PeerCB(action="code").pack())
    assert _shown(chat)[-1].head.startswith("= edit") and _shown(chat)[-1].body == pt.code_prompt(rs.code_prompt_dict(prompt))
    await chat.press(PeerCB(action="code_cancel").pack())
    assert _shown(chat)[-1].body == pt.screen(rs.peer_admin_dict(PEER_VIEW))
    await chat.say("/start")                          # ввод закрыт отменой — /start снова экран роли с отметкой
    assert [d.op for d in fake.acts] == ["reserve.peer_admin_opened"]


# ── загородка без кворума ───────────────────────────────────────────────────

async def test_the_fenced_admin_gets_the_toast_outside_the_reserve_section(tmp_path):
    fake = FakeAgent()
    fake.answer("reserve.fenced", True)
    chat = _admin(fake, tmp_path, fenced.router)
    await chat.press(Menu(action="online").pack())
    assert _toasts(chat) == [qt.ADMIN_FENCED]
    before = len([s for s in fake.calls if s.op == "reserve.fenced"])
    await chat.press(RsvCB(action="emerg").pack())
    assert len(_toasts(chat)) == 1, "кнопка раздела «🛟 Резерв» загорожена"
    assert len([s for s in fake.calls if s.op == "reserve.fenced"]) == before, "кнопка раздела спросила ограждение"


@pytest.mark.parametrize("answer", [False, "refuse"])
async def test_not_fenced_or_a_failed_read_lets_the_admin_through(tmp_path, answer):
    fake = FakeAgent()
    if answer == "refuse":
        fake.refuse("reserve.fenced", "unavailable", {"via": "core"})
    else:
        fake.answer("reserve.fenced", answer)
    chat = _admin(fake, tmp_path, fenced.router)
    await chat.press(Menu(action="online").pack())
    assert not _toasts(chat), "без ограждения — всплывашка загородки"
    assert [s.actor for s in fake.calls if s.op == "reserve.fenced"] == [f"telegram:{ADMIN_TG}"]

