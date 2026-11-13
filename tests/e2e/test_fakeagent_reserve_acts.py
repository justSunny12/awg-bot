"""Действия раздела «🛟 Резерв» на подставном агенте: диспетчер aiogram, макет Bot API — без базы агента и
прежнего слоя.

- тумблер готовности при паре — диалог без действия, «Выключить» — действие; без пары — сразу действие,
  всплывашка со строкой пакетов зоны; «Шлюзы для резерва» в эпизоде — диалог, «Выключить» — действие с
  согласием сразу; рычаг возврата — запись противоположного режима;
- «🔑 Показать код»: сообщение с кодом в чат нажатия и отметка показа после него; кода нет — всплывашка
  без отметки; «🔄 Сменить код» — новый код со словами «почему», экран кода — чтением агента;
- «📤 Пригласить»: строка — в сообщении приглашения, его номер — агенту; код: каждый итог — свой ответ
  человеку, «третий неверный» правит сообщение приглашения; отмена кнопкой прежнего приглашения —
  всплывашка без правок;
- «🗑 Удалить резерв»: нельзя — всплывашка без действия; можно — диалог, «Да» — действие и уведомление
  с именем второго сервера;
- «🌐 DNS-запись»: экран — чтение агента; провайдер, токен, проверка — действия, токен с ошибкой —
  переспрос словами агента;
- каждое действие — от нажавшего под ключом события.

Цена ошибки: диалог с последствиями пропущен и пара снята одним нажатием; отметка «код показан» без
сообщения с кодом; ответ «код верный» на неверный код.
"""
from __future__ import annotations

import pytest
from aiogram import Router

from awgbot.agent.reserve.acts import model as a
from awgbot.agent.reserve.views import model as v
from awgbot.bot.agent import AgentClient
from awgbot.bot.callbacks import RsvCB
from awgbot.bot.handlers.settings import router as settings_router
from awgbot.bot.handlers.settings.reserve import codemsg
from awgbot.bot.store import Store
from awgbot.bot.texts.reserve import notices, pairing as pt, section as st_t
from tests.botkit import Chat, dispatcher
from tests.fakeagent import FakeAgent, fill
from tests.fakeagent_samples import ADMIN_TG

pytestmark = pytest.mark.e2e

TOGGLES = fill(a.Toggles, paired=True, peer="Beta", ready=True, rf_mine=True, ret_immediate=True)


def _admin(fake: FakeAgent, tmp_path, monkeypatch) -> Chat:
    async def no_delete(*a, **k):
        return None
    monkeypatch.setattr(codemsg, "_delete_later", no_delete)
    router: Router = settings_router
    router._parent_router = None                     # роутер модульный: отцепить от диспетчера соседнего теста
    dp = dispatcher(AgentClient.connect(fake), router, role="admin", store=Store(str(tmp_path / "ui.db")))
    return Chat(dp, ADMIN_TG)


def _acts(fake: FakeAgent) -> list[str]:
    return [d.op for d in fake.acts]


def _toasts(chat: Chat) -> list[str]:
    return [c.toast for c in chat.calls if c.toast]


def _bodies(chat: Chat, head: str) -> list[str]:
    return [c.body for c in chat.calls if c.head.startswith(head)]


# ── тумблеры ─────────────────────────────────────────────────────────────────

async def test_readiness_off_with_a_pair_asks_first_and_yes_acts(tmp_path, monkeypatch):
    fake = FakeAgent()
    fake.answer("reserve.toggles", TOGGLES)
    chat = _admin(fake, tmp_path, monkeypatch)
    await chat.press(RsvCB(action="ready").pack())
    assert _bodies(chat, "= edit")[-1] == st_t.ready_off_dialog("Beta") and not fake.acts
    fake.answer("reserve.ready_put", a.ReadyPut(tools="", busy="идёт переезд"))
    await chat.press(RsvCB(action="ready_off_yes").pack())
    [done] = fake.acts
    assert (done.op, done.args, done.actor) == ("reserve.ready_put", {"on": False}, f"telegram:{ADMIN_TG}")
    assert done.idem and _toasts(chat)[-1] == "Готовность выключена — вступит после возврата"


async def test_readiness_on_without_a_pair_acts_at_once_and_names_the_tools(tmp_path, monkeypatch):
    fake = FakeAgent()
    fake.answer("reserve.toggles", fill(a.Toggles, ready=False))
    fake.answer("reserve.ready_put", a.ReadyPut(tools="ставлю dnsmasq", busy=""))
    chat = _admin(fake, tmp_path, monkeypatch)
    await chat.press(RsvCB(action="ready").pack())
    assert [(d.op, d.args) for d in fake.acts] == [("reserve.ready_put", {"on": True})]
    assert _toasts(chat)[-1] == st_t.ready_on_toast("ставлю dnsmasq")


async def test_gateways_for_the_reserve_in_an_episode_ask_and_yes_recounts_at_once(tmp_path, monkeypatch):
    fake = FakeAgent()
    fake.answer("reserve.toggles", fill(a.Toggles, paired=True, peer="Beta", rf_mine=True,
                                        rf_peer_use="2026-11-13T14:05:00+03:00"))
    chat = _admin(fake, tmp_path, monkeypatch)
    await chat.press(RsvCB(action="rfmine").pack())
    assert _bodies(chat, "= edit")[-1] == st_t.rfmine_off_dialog("Beta", "2026-11-13T14:05:00+03:00")
    assert not fake.acts
    await chat.press(RsvCB(action="rfmine_off").pack())
    assert [(d.op, d.args) for d in fake.acts] == [("reserve.rf_mine_put", {"on": False, "now": True})]


async def test_the_return_lever_writes_the_other_mode(tmp_path, monkeypatch):
    fake = FakeAgent()
    fake.answer("reserve.toggles", TOGGLES)
    chat = _admin(fake, tmp_path, monkeypatch)
    await chat.press(RsvCB(action="ret").pack())
    assert [(d.op, d.args) for d in fake.acts] == [("reserve.return_put", {"immediate": False})]
    assert _toasts(chat)[-1] == "Возврат пользователей: по кнопке"


# ── аварийный код ────────────────────────────────────────────────────────────

async def test_show_code_sends_it_to_the_chat_and_marks_it_after(tmp_path, monkeypatch):
    fake = FakeAgent()
    fake.answer("reserve.code_show", a.CodeShown(code="DUMMY-CODE", email=False, why=""))
    chat = _admin(fake, tmp_path, monkeypatch)
    await chat.press(RsvCB(action="show_code").pack())
    assert _bodies(chat, "+ send")[-1] == notices.code_issued("DUMMY-CODE")
    assert _acts(fake) == ["reserve.code_show", "reserve.code_shown"]
    assert _toasts(chat)[-1] == "Код отправлен отдельным сообщением"


async def test_no_code_is_a_toast_and_nothing_is_marked(tmp_path, monkeypatch):
    fake = FakeAgent()
    fake.refuse("reserve.code_show", "failed", {"why": a.NO_CODE})
    chat = _admin(fake, tmp_path, monkeypatch)
    await chat.press(RsvCB(action="show_code").pack())
    assert _toasts(chat) == ["Кода нет — он появится после подключения резерва"]
    assert _acts(fake) == ["reserve.code_show"] and not _bodies(chat, "+ send")


async def test_a_new_code_says_why_and_redraws_the_code_screen(tmp_path, monkeypatch):
    fake = FakeAgent()
    fake.answer("reserve.code_renew", a.CodeShown(code="DUMMY-NEW", email=True, why="по кнопке «🔄 Сменить код»"))
    fake.answer("reserve.emergency", v.Emergency(paired=True, has_code=True, shown_at="", peer_name="Beta", peer_bot=""))
    chat = _admin(fake, tmp_path, monkeypatch)
    await chat.press(RsvCB(action="new_code_yes").pack())
    assert _bodies(chat, "+ send")[-1] == notices.code_renewed("DUMMY-NEW", "по кнопке «🔄 Сменить код»")
    assert _acts(fake) == ["reserve.code_renew", "reserve.code_shown"]
    assert _bodies(chat, "= edit")[-1] == st_t.emergency_text(True, "")


# ── приглашение и код ────────────────────────────────────────────────────────

INVITE = fill(a.InviteMsg, id="0123456789abcdef", state="waiting", expires="2026-11-13T13:00:00+03:00")


async def test_invite_puts_the_line_in_the_message_and_tells_the_agent_which_message(tmp_path, monkeypatch):
    fake = FakeAgent()
    fake.answer("reserve.invite", a.Invited(invite=INVITE, token="AWGP1.DUMMY", stale=[]))
    chat = _admin(fake, tmp_path, monkeypatch)
    await chat.press(RsvCB(action="invite").pack())
    sent = _bodies(chat, "+ send")
    assert sent and "AWGP1.DUMMY" in sent[-1]
    assert _acts(fake) == ["reserve.invite", "reserve.invite_message_put"]
    put = fake.acts[-1]
    assert put.args["chat"] == ADMIN_TG and put.args["message"]


@pytest.mark.parametrize("result, left, reply", [
    ("wait", 0, pt.CODE_WAIT),
    ("gone", 0, pt.CODE_GONE),
    ("refused", 0, pt.CODE_REFUSED),
    ("ok", 0, "✅ Код верный — подключаю второй сервер, итог будет в сообщении приглашения"),
])
async def test_every_code_result_has_its_reply(tmp_path, monkeypatch, result, left, reply):
    fake = FakeAgent()
    fake.answer("reserve.pairing", v.Pairing(id=INVITE.id, wait="ask"))
    fake.answer("reserve.pair_code", a.PairCode(result=result, left=left,
                                                invite=fill(a.InviteMsg, id=INVITE.id, msg=[ADMIN_TG, 5])))
    chat = _admin(fake, tmp_path, monkeypatch)
    await chat.press(RsvCB(action="code", pid=INVITE.id).pack())
    await chat.say("K7F2QX")
    assert _bodies(chat, "+ send")[-1] == reply
    assert [d.args for d in fake.acts if d.op == "reserve.pair_code"] == [{"text": "K7F2QX"}]
    edits = [c for c in chat.calls if c.head.startswith("= edit") and c.body == pt.CODE_REFUSED]
    assert bool(edits) is (result == "refused"), "сообщение приглашения не получило итог «трижды»"


async def test_cancel_under_a_previous_invitation_is_a_toast(tmp_path, monkeypatch):
    fake = FakeAgent()
    fake.refuse("reserve.invite_cancel", "failed", {"why": a.FOREIGN})
    chat = _admin(fake, tmp_path, monkeypatch)
    await chat.press(RsvCB(action="cancel", pid="9999").pack())
    assert _toasts(chat) == [pt.CODE_GONE] and not _bodies(chat, "= edit")
    assert [d.args for d in fake.acts] == [{"pid": "9999"}]


# ── удаление пары ────────────────────────────────────────────────────────────

async def test_unpair_refused_is_a_toast_and_allowed_asks_then_acts(tmp_path, monkeypatch):
    fake = FakeAgent()
    fake.answer("reserve.toggles", fill(a.Toggles, paired=True, peer="Beta", unpair_why="сначала верни их"))
    chat = _admin(fake, tmp_path, monkeypatch)
    await chat.press(RsvCB(action="unpair").pack())
    assert _toasts(chat) == ["Сначала верни их"] and not fake.acts
    fake.answer("reserve.toggles", fill(a.Toggles, paired=True, peer="Beta", dns_set=True))
    await chat.press(RsvCB(action="unpair").pack())
    assert _bodies(chat, "= edit")[-1] == st_t.unpair_dialog("Beta", {}, dns=True) and not fake.acts
    fake.answer("reserve.unpair", "Beta")
    await chat.press(RsvCB(action="unpair_yes").pack())
    assert _acts(fake) == ["reserve.unpair"] and _bodies(chat, "+ send")[-1] == notices.unpaired("Beta")


# ── «🌐 DNS-запись» ──────────────────────────────────────────────────────────

async def test_the_dns_screen_and_its_acts_go_through_the_agent(tmp_path, monkeypatch):
    fake = FakeAgent()
    fake.answer("reserve.dns", fill(v.DnsScreen, provider="cloudflare", provider_label="Cloudflare",
                                    name="vpn.example.org"))
    chat = _admin(fake, tmp_path, monkeypatch)
    await chat.press(RsvCB(action="dns").pack())
    assert "vpn.example.org" in _bodies(chat, "= edit")[-1] and not fake.acts
    await chat.press(RsvCB(action="dns_prov").pack())
    await chat.press(RsvCB(action="dns_token").pack())
    fake.refuse("reserve.dns_token_put", "failed", {"why": a.SAID, "detail": "это не похоже на токен"})
    await chat.say("плохой токен")
    assert _bodies(chat, "+ send")[-1].startswith("⚠️ Это не похоже на токен")
    fake.answer("reserve.dns_token_put", None)
    fake.answer("reserve.dns_check", a.DnsCheck(ok=True, text="Запись vpn.example.org: сейчас 203.0.113.5"))
    await chat.say("DUMMY-token")
    assert _acts(fake) == ["reserve.dns_provider_next", "reserve.dns_token_put", "reserve.dns_token_put",
                           "reserve.dns_check"]
    assert "✅ Запись vpn.example.org: сейчас 203.0.113.5" in _bodies(chat, "+ send")
    assert all(d.actor == f"telegram:{ADMIN_TG}" and d.idem for d in fake.acts)
