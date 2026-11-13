"""Кнопки хода резерва на подставном агенте: диспетчер aiogram, макет Bot API — без базы агента и
прежнего слоя.

- диалоги переезда, возврата, «вернуть без …», «вернуть всё на …» и «вернуть запись гостю» — тексты
  из ответа агента; причина отказа чтения — всплывашкой, без экрана и без действия;
- «да» — действие агента от нажавшего под ключом события: переезд с чатом и сообщением хода, ответ —
  живое сообщение; рычаг — со словом Telegram о получателе (адрес — только «стоит или нет»), и до
  рычага — проверка, что он вообще возможен (тогда Telegram не спрашивают); после действия —
  карточка; отказ тела — его слова всплывашкой;
- «🗑 Не ждать»: отказ — экран «не ждать» заново и всплывашка; отметки уже нет — карточка и прежняя
  всплывашка;
- «✍️ Вернуть запись гостю»: устарело — карточка и всплывашка, канала нет — только всплывашка; правки
  гостя заменены — всплывашка с их числом и именем второго сервера;
- гостевой экземпляр: возврат, пока основа не готова, — всплывашка; просьба без канала — прежние слова.

Цена ошибки: кнопка над прежним слоем после перехода на агента; действие без ключа события — повтор
нажатия переводит пользователей второй раз; рычаг, спросивший Telegram при невозможном рычаге, — лишний
запрос на аварийной кнопке; адрес вебхука в журнале действий агента.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve import model as m
from awgbot.agent.reserve.move import model as mm
from awgbot.bot.agent import AgentClient
from awgbot.bot.callbacks import RsvCB
from awgbot.bot.handlers.settings import router as settings_router
from awgbot.bot.handlers.settings.reserve import c9wait
from awgbot.bot.screens import rsvmove as rm
from awgbot.bot.store import Store
from awgbot.bot.texts.refusals.reserve import GUEST_NO_LINK
from awgbot.bot.texts.reserve import c9wait as ct, guest as gt, section as st_t
from awgbot.bot.tg import poll
from awgbot.common import config
from tests.botkit import Chat, dispatcher
from tests.fakeagent import FakeAgent, fill
from tests.fakeagent_samples import ADMIN_TG

pytestmark = pytest.mark.e2e

CARD = fill(m.Card, peer=m.CardPeer(name="Beta", host="198.51.100.7"), ready=True, rf_on=True, has_gateway=True,
            peer_state=m.PeerSide(version="4.9.0", ready=True, same_base=False, caps=[]), online=True,
            dir_out=m.Direction(ok=True, why=""), dir_in=m.Direction(ok=True, why=""), out="home", inn="idle",
            seen="ok", healthy_s=300)
MOVE = mm.MoveAsk(why="", name="Beta", record="vpn.example.org", target="198.51.100.7", manual=True)
LIVE = mm.MoveLive(name="Beta", state="leaving", step="pkg", pkg_at="", record="vpn.example.org",
                   target="198.51.100.7", manual=True, reason="", online=0, there=0)
FORCE = mm.ForceAsk(why="", name="Beta", since="2026-11-13T09:40:00+05:00", record="vpn.example.org", manual=True)
HOOK = "https://203.0.113.9:8443/DUMMY"


def _admin(fake: FakeAgent, tmp_path, role: str = "admin") -> Chat:
    settings_router._parent_router = None                 # роутер модульный: отцепить от диспетчера соседнего теста
    fake.answer("reserve.card", CARD)
    dp = dispatcher(AgentClient.connect(fake), settings_router, role=role, store=Store(str(tmp_path / "ui.db")))
    return Chat(dp, ADMIN_TG)


def _shown(chat: Chat):
    return [c for c in chat.calls if c.head.startswith(("+ send", "= edit"))]


def _toasts(chat: Chat) -> list[str]:
    return [c.toast for c in chat.calls if c.toast]


def _card_text() -> str:
    from awgbot.bot.screens import reserve as rs
    return st_t.card_text(rs.card_dict(CARD, {}, {}), "")


# ── диалоги ─────────────────────────────────────────────────────────────────

async def test_the_move_dialog_is_the_read_of_the_agent_and_does_nothing(tmp_path):
    fake = FakeAgent()
    fake.answer("reserve.move_ask", MOVE)
    chat = _admin(fake, tmp_path)
    await chat.press(RsvCB(action="move").pack())
    assert _shown(chat)[-1].body == st_t.move_dialog(rm.move_dict(MOVE))
    assert [s.actor for s in fake.calls if s.op == "reserve.move_ask"] == [f"telegram:{ADMIN_TG}"]
    assert not fake.acts


@pytest.mark.parametrize("action, op, ask", [
    ("move", "reserve.move_ask", mm.MoveAsk(why="«Beta» не на связи")),
    ("back", "reserve.return_ask", mm.ReturnAsk(why="пользователи не у резерва")),
    ("force", "reserve.force_ask", mm.ForceAsk(why="пользователи не у резерва")),
    ("evict", "reserve.evict_ask", mm.EvictAsk(why="пользователей «Beta» здесь нет", name="Beta")),
])
async def test_a_dialog_that_cannot_open_is_the_reason_in_a_toast(tmp_path, action, op, ask):
    fake = FakeAgent()
    fake.answer(op, ask)
    chat = _admin(fake, tmp_path)
    await chat.press(RsvCB(action=action).pack())
    assert _toasts(chat) == [ask.why[:1].upper() + ask.why[1:]] and not _shown(chat) and not fake.acts


async def test_the_return_and_the_force_dialogs_out_of_the_former_layer_have_no_address(tmp_path):
    fake = FakeAgent()
    ret = mm.ReturnAsk(why="", name="Beta", record="vpn.example.org", manual=False)
    fake.answer("reserve.return_ask", ret)
    fake.answer("reserve.force_ask", FORCE)
    chat = _admin(fake, tmp_path)
    await chat.press(RsvCB(action="back").pack())
    assert _shown(chat)[-1].body == st_t.return_dialog(rm.return_dict(ret, ""))
    await chat.press(RsvCB(action="force").pack())
    assert _shown(chat)[-1].body == st_t.force_dialog(rm.force_dict(FORCE, ""))
    assert not fake.acts


# ── «да» — действия агента ──────────────────────────────────────────────────

async def test_confirming_the_move_is_the_action_under_the_event_key_with_the_live_message(tmp_path):
    fake = FakeAgent()
    fake.answer("reserve.move", LIVE)
    chat = _admin(fake, tmp_path)
    await chat.press(RsvCB(action="move_yes").pack())
    [done] = fake.acts
    assert (done.op, done.actor, done.outcome) == ("reserve.move", f"telegram:{ADMIN_TG}", "ok") and done.idem
    assert done.args["chat"] == ADMIN_TG and done.args["message"] >= 1
    assert _shown(chat)[-1].body == st_t.move_live(rm.live_dict(LIVE)) and _shown(chat)[-1].markup is None
    assert _toasts(chat) == ["Перевод начат"]


async def test_a_refusal_of_the_body_is_its_words_in_a_toast(tmp_path):
    fake = FakeAgent()
    fake.refuse("reserve.move", "failed", {"why": mm.REFUSED, "said": "пользователи уже не на этом сервере"})
    chat = _admin(fake, tmp_path)
    await chat.press(RsvCB(action="move_yes").pack())
    assert _toasts(chat) == ["Пользователи уже не на этом сервере"] and not _shown(chat)


@pytest.mark.parametrize("action, op, toast", [
    ("back_yes", "reserve.return_start", "Возврат начат"),
    ("evict_yes", "reserve.evict", "Просьба о возврате отправлена"),
    ("pult_give", "reserve.pult_give", None),
])
async def test_an_action_of_the_card_redraws_the_card(tmp_path, action, op, toast):
    from awgbot.bot.texts.reserve import pult as pult_t
    fake = FakeAgent()
    chat = _admin(fake, tmp_path)
    await chat.press(RsvCB(action=action).pack())
    assert [d.op for d in fake.acts] == [op] and fake.acts[0].idem
    assert _shown(chat)[-1].body == _card_text()
    assert _toasts(chat) == [toast or pult_t.GIVE_TOAST]


async def test_the_lever_asks_telegram_and_gives_only_whether_the_hook_stands(tmp_path, monkeypatch):
    asked = []

    async def webhook_info(bot, why):
        asked.append(why)
        return {"url": HOOK, "pending_update_count": 3, "last_error_date": 1_000_000, "last_error_message": "x"}
    monkeypatch.setattr(poll, "webhook_info", webhook_info)
    fake = FakeAgent()
    fake.answer("reserve.force_ask", FORCE)
    chat = _admin(fake, tmp_path)
    await chat.press(RsvCB(action="force_yes").pack())
    assert asked == ["рычаг «вернуть без резерва»"]
    [done] = fake.acts
    assert done.op == "reserve.force" and done.args == {"seen": mm.Delivery(addressed=True, pending=3, error_at=1_000_000)}
    assert HOOK not in repr(done.args), "адрес вебхука ушёл агенту"
    assert _shown(chat)[-1].body == _card_text() and _toasts(chat) == ["Запись возвращается, Telegram забираю"]


async def test_the_lever_without_an_answer_of_telegram_goes_with_nothing_known(tmp_path, monkeypatch):
    async def webhook_info(bot, why):
        return None
    monkeypatch.setattr(poll, "webhook_info", webhook_info)
    fake = FakeAgent()
    fake.answer("reserve.force_ask", FORCE)
    chat = _admin(fake, tmp_path)
    await chat.press(RsvCB(action="force_yes").pack())
    assert [(d.op, d.args) for d in fake.acts] == [("reserve.force", {"seen": None})]


async def test_an_impossible_lever_does_not_ask_telegram(tmp_path, monkeypatch):
    asked = []

    async def webhook_info(bot, why):
        asked.append(why)
        return None
    monkeypatch.setattr(poll, "webhook_info", webhook_info)
    fake = FakeAgent()
    fake.answer("reserve.force_ask", mm.ForceAsk(why="пользователи не у резерва"))
    chat = _admin(fake, tmp_path)
    await chat.press(RsvCB(action="force_yes").pack())
    assert asked == [] and not fake.acts and _toasts(chat) == ["Пользователи не у резерва"]


# ── «не ждать» ──────────────────────────────────────────────────────────────

MARK = mm.C9Screen(mark=mm.C9Mark(since="2026-11-13T09:00:00+05:00", online=False, down_since="", moved=3,
                                  drop_why=""), name="Beta")


async def test_dropping_the_wait_refused_redraws_the_wait_screen_and_says_why(tmp_path):
    fake = FakeAgent()
    fake.answer("reserve.c9_wait", MARK)
    fake.refuse("reserve.c9_drop", "failed", {"why": mm.REFUSED, "said": "«Beta» на связи и управляет ботом"})
    chat = _admin(fake, tmp_path)
    await chat.press(RsvCB(action="c9_drop").pack())
    assert _shown(chat)[-1].body == ct.screen_text(rm.c9_dict(MARK.mark), "Beta")
    assert _toasts(chat) == ["«Beta» на связи и управляет ботом"]


@pytest.mark.parametrize("dropped, toast", [(True, "Ожидание изменений сброшено"), (False, c9wait.GONE_TOAST)])
async def test_dropping_the_wait_draws_the_card(tmp_path, dropped, toast):
    fake = FakeAgent()
    fake.answer("reserve.c9_drop", dropped)
    chat = _admin(fake, tmp_path)
    await chat.press(RsvCB(action="c9_drop").pack())
    assert _shown(chat)[-1].body == _card_text() and _toasts(chat) == [toast]


# ── вернуть запись гостю ────────────────────────────────────────────────────

async def test_the_rearm_dialog_and_its_stale_state(tmp_path):
    fake = FakeAgent()
    fake.answer("reserve.rearm_ask", mm.RearmAsk(ok=True, name="Beta", at="2026-11-13T09:00:00+05:00", tg=True))
    chat = _admin(fake, tmp_path)
    await chat.press(RsvCB(action="rearm").pack())
    assert _shown(chat)[-1].body == st_t.rearm_dialog("Beta", "2026-11-13T09:00:00+05:00", tg=True)
    fake.answer("reserve.rearm_ask", mm.RearmAsk(ok=False))
    await chat.press(RsvCB(action="rearm").pack())
    assert _shown(chat)[-1].body == _card_text() and _toasts(chat) == [st_t.REARM_STALE]
    assert not fake.acts


@pytest.mark.parametrize("why, card, toast", [(mm.STALE, True, st_t.REARM_STALE), (mm.NO_LINK, False, st_t.REARM_NO_LINK)])
async def test_the_rearm_refused(tmp_path, why, card, toast):
    fake = FakeAgent()
    fake.refuse("reserve.rearm", "failed", {"why": why})
    chat = _admin(fake, tmp_path)
    await chat.press(RsvCB(action="rearm_yes").pack())
    assert _toasts(chat) == [toast]
    assert bool(_shown(chat)) is card


async def test_the_rearm_done_names_the_replaced_edits(tmp_path):
    fake = FakeAgent()
    fake.answer("reserve.rearm", mm.Rearmed(superseded=2, name="Alpha"))
    chat = _admin(fake, tmp_path)
    await chat.press(RsvCB(action="rearm_yes").pack())
    assert _toasts(chat) == [st_t.rearm_done_superseded(2, "Alpha")] and _shown(chat)[-1].body == _card_text()


# ── гостевой экземпляр ──────────────────────────────────────────────────────

GUEST = mm.GuestCard(name="Beta", since="2026-11-13T03:12:00+05:00", own_name="Alpha",
                     primary=mm.GuestPrimary(status="alive", since="2026-11-13T09:40:00+05:00"), online=2,
                     quorum=None, quorum_phase="", record="vpn.example.org", can_return=True)


async def test_the_guest_return_dialog_and_its_refusals(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "GUEST", True)
    fake = FakeAgent("guest")                              # гостевой экземпляр — по возможности в привете агента
    fake.answer("reserve.guest_card", GUEST)
    chat = _admin(fake, tmp_path)
    await chat.press(RsvCB(action="back").pack())
    assert _shown(chat)[-1].body == gt.return_dialog(rm.guest_dict(GUEST))
    fake.refuse("reserve.guest_back", "failed", {"why": mm.NO_LINK})
    await chat.press(RsvCB(action="back_yes").pack())
    assert _toasts(chat) == [GUEST_NO_LINK]
    fake.answer("reserve.guest_card", fill(mm.GuestCard, quorum=None))
    await chat.press(RsvCB(action="back").pack())
    assert _toasts(chat)[-1] == "Сервер ещё не в строю — вернуть пользователей пока нельзя"


async def test_the_guest_return_request_redraws_the_guest_card(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "GUEST", True)
    fake = FakeAgent("guest")                              # гостевой экземпляр — по возможности в привете агента
    fake.answer("reserve.guest_card", GUEST)
    chat = _admin(fake, tmp_path)
    await chat.press(RsvCB(action="back_yes").pack())
    assert [d.op for d in fake.acts] == ["reserve.guest_back"]
    assert _shown(chat)[-1].body == gt.card_text(rm.guest_dict(GUEST))
    assert _toasts(chat) == ["Просьба о возврате отправлена"]
