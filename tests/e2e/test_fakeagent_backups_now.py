"""«💾 Сделать сейчас» и копия, присланная в чат, на подставном агенте: диспетчер разделов сервера и
панели администратора, макет Bot API, хранилище бота во временном каталоге — без базы агента.

- «Сделать сейчас»: состояние копий одним чтением от нажавшего; фразы нет или копия ждёт (смена ключей
  линка, подключение шлюза, приглашение второго сервера) — всплывашка без снятия; иначе «Готовлю…»,
  снятие, файлы — документами из дескрипторов модуля копий с подписью, дошёл хоть один — доставка
  (`make_delivered`), раздел перерисован; канал «почта» — письмо (`mail`), ушло — «отправлена на», не
  ушло — словами почты, файлов в чат нет; все действия без ключа повтора — второе нажатие того же
  сообщения снимает новую копию;
- файл в чате: узнанная копия убрана из чата и уходит агенту дескриптором (байты — те же), годная —
  вопрос с планом и кнопкой с отпечатком из ответа агента; прежний вопрос — под кат; отказ осмотра —
  «Файл не принят» словами отказа; файл, не похожий на копию, агента не видит.

Цена ошибки: копия мимо агента — без прав и журнала; второе нажатие, отданное из записи повтора, —
копии нет, а человек думает, что есть; файл копии, оставшийся в чате, — ключи всех устройств в истории
переписки.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from awgbot.agent.access.model import Who
from awgbot.agent.backups import model as bm
from awgbot.bot import sections, store, texts
from awgbot.bot.agent import AgentClient
from awgbot.bot.handlers.admin import panel
from awgbot.bot.roles import MAIN
from awgbot.bot.texts.settings.backup import BACKUP_PREPARING, backup_busy_toast, backup_no_phrase, restore_plan_text
from tests.botkit import Chat, dispatcher
from tests.fakeagent import MOMENT, FakeAgent, fill, pipe_with
from tests.fakeagent_samples import ADMIN, ADMIN_TG
from tests.screens import harness

pytestmark = pytest.mark.e2e

ACTOR = f"telegram:{ADMIN_TG}"
NOW = MAIN.cb.pack("backup", "do", "now")
NAMES = ["awg-bot-backup-main-20261111_120000.tgz.enc", "awg-bot-backup-main-20261111_120001.tgz.enc"]
FILE = "awg-bot-backup-main-20261005_140000.tgz.enc"
FP = "0123456789ab"


class Legacy:
    """Прежний слой — только то, что роутерам нужно для сборки и хранилища; к копиям он не ходит."""

    def __init__(self, base: Path) -> None:
        self.db = type("Db", (), {"path": str(base)})()

    def gateway_rekey_slots(self):
        return []

    def gateway_token_slots(self):
        return []


def _world(fake: FakeAgent, tmp_path: Path, *routers) -> Chat:
    fake.answer("access.whoami", Who(actor=ACTOR, participant=ADMIN, roles=["admin"], profile=None, holder=None,
                                     held=[], name="A"))
    old = Legacy(tmp_path / "bot.db")
    for r in routers:
        r._parent_router = None                    # роутер модульный: отцепить от диспетчера соседнего теста
    dp = dispatcher(AgentClient.connect(fake), sections.make_router(MAIN), *routers, role="admin",
                    store=store.of(old))
    dp["services"] = old
    return Chat(dp, ADMIN_TG)


def _ops(fake: FakeAgent) -> list[str]:
    return [s.op for s in fake.calls if s.op.startswith("backups.")]


def _toasts(chat: Chat) -> list[str]:
    return [c.toast for c in chat.calls if c.toast]


def _heads(chat: Chat) -> list[str]:
    return [c.head.split(" #")[0] for c in chat.calls]


def _bodies(chat: Chat) -> list[str]:
    return [c.body or "" for c in chat.calls if c.head.startswith("+ send")]


@pytest.fixture()
def fake():
    f = FakeAgent("client")
    f.answer("backups.make", fill(bm.Made, names=NAMES, made_at=MOMENT, caption=fill(bm.Caption)))
    f.answer("backups.open", lambda name: pipe_with(f"DUMMY-{name}".encode()))
    return f


# ── «💾 Сделать сейчас» ───────────────────────────────────────────────────────

async def test_without_a_phrase_it_is_a_toast_and_no_copy(fake, tmp_path):
    fake.answer("backups.state", fill(bm.BackupsState, encryption=False, has_slots=True))
    chat = _world(fake, tmp_path)
    await chat.press(NOW)
    assert _ops(fake) == ["backups.state"] and fake.acts == []
    assert _toasts(chat) == [backup_no_phrase(True)]


@pytest.mark.parametrize("busy", [bm.Busy(kind="rekey", slot=1, name="NASPi"),
                                  bm.Busy(kind="join", slot=2, name="Pi4"),
                                  bm.Busy(kind="pair", slot=None, name="")])
async def test_a_copy_waiting_for_a_gateway_or_the_pair_is_a_toast(fake, tmp_path, busy):
    fake.answer("backups.state", fill(bm.BackupsState, encryption=True, busy=busy))
    chat = _world(fake, tmp_path)
    await chat.press(NOW)
    assert _ops(fake) == ["backups.state"] and fake.acts == []
    assert _toasts(chat) == [backup_busy_toast(busy.kind, busy.name)]


async def test_the_files_go_to_the_chat_from_the_module_and_the_delivery_is_told(fake, tmp_path):
    sent: list[bytes] = []
    real = harness.StubSession._answer

    def answer(self, method):
        if type(method).__name__ == "SendDocument":
            sent.append(method.document.data)
        return real(self, method)
    chat = _world(fake, tmp_path)
    chat.session._answer = answer.__get__(chat.session)
    await chat.press(NOW)
    assert _toasts(chat)[0] == BACKUP_PREPARING
    assert _ops(fake)[:4] == ["backups.state", "backups.make", "backups.open", "backups.open"]
    assert [s.args["name"] for s in fake.calls if s.op == "backups.open"] == NAMES
    assert sent == [f"DUMMY-{n}".encode() for n in NAMES]
    assert [(d.op, d.actor, d.args, d.idem) for d in fake.acts] == [
        ("backups.make", ACTOR, {}, None), ("backups.make_delivered", ACTOR, {"made_at": MOMENT}, None)]
    assert _heads(chat).count("+ document") == 2 and _heads(chat)[-1] == "= edit", "раздел после копии не нарисован"


async def test_a_file_the_module_cannot_open_is_said_and_nothing_is_delivered(fake, tmp_path):
    fake.refuse("backups.open", "failed", {"why": bm.NO_FILE})
    chat = _world(fake, tmp_path)
    await chat.press(NOW)
    assert "+ document" not in _heads(chat)
    assert [d.op for d in fake.acts] == ["backups.make"]
    assert all(b.startswith("⚠️ Резервная копия не отправлена в чат: ") for b in _bodies(chat))
    assert len(_bodies(chat)) == 2 and _heads(chat)[-1] == "= edit"


async def test_a_copy_refused_for_the_phrase_is_the_line_of_the_toast(fake, tmp_path):
    fake.answer("backups.state", fill(bm.BackupsState, encryption=True, has_slots=False))
    fake.refuse("backups.make", "failed", {"why": bm.NO_PHRASE})
    chat = _world(fake, tmp_path)
    await chat.press(NOW)
    assert _bodies(chat) == [backup_no_phrase(False)]
    assert "= edit" not in _heads(chat), "раздел перерисован после отказа снятия"


async def test_by_mail_the_copy_is_mailed_and_said_without_files(fake, tmp_path):
    fake.answer("backups.state", fill(bm.BackupsState, encryption=True, channel="email"))
    fake.answer("backups.mail", "box@example.org")
    chat = _world(fake, tmp_path)
    await chat.press(NOW)
    assert [(d.op, d.args) for d in fake.acts] == [("backups.make", {}),
                                                   ("backups.mail", {"made_at": MOMENT, "names": NAMES})]
    assert "backups.open" not in _ops(fake) and "+ document" not in _heads(chat)
    assert _bodies(chat) == [texts.backup_mailed("box@example.org", 2)] and _heads(chat)[-1] == "= edit"


async def test_a_mail_not_sent_is_said_in_the_mail_words_and_no_file_goes_to_the_chat(fake, tmp_path):
    fake.answer("backups.state", fill(bm.BackupsState, encryption=True, channel="email"))
    fake.refuse("backups.mail", "failed", {"why": bm.MAIL, "detail": "SMTP 535 <bad>"})
    chat = _world(fake, tmp_path)
    await chat.press(NOW)
    assert _bodies(chat) == ["🔴 SMTP 535 &lt;bad&gt;"]
    assert "backups.open" not in _ops(fake) and _heads(chat)[-1] == "= edit"


async def test_a_second_press_of_the_same_message_makes_a_new_copy(fake, tmp_path):
    fake.refuse("backups.make", "failed", {"why": "DUMMY"})
    chat = _world(fake, tmp_path)
    await chat.press(NOW)
    await chat.press(NOW)                          # сообщение не перерисовано: тот же ключ отдал бы прежний исход
    assert [d.op for d in fake.acts] == ["backups.make", "backups.make"]
    assert all(d.idem is None for d in fake.acts)


# ── файл копии в чате ────────────────────────────────────────────────────────

async def _send_file(chat: Chat, name: str, data: bytes) -> int:
    mid = chat.session.next_id()
    fid = f"DUMMYFILE{mid}"
    chat.session.files[fid] = data
    doc = {"file_id": fid, "file_unique_id": fid, "file_name": name, "file_size": len(data)}
    upd = harness.message_update(mid, chat.session, chat.uid, chat.name, None, mid, document=doc)
    await chat.dp.feed_update(chat.bot, upd)
    return mid


async def test_a_copy_goes_to_the_agent_as_a_descriptor_and_the_question_carries_its_fingerprint(fake, tmp_path):
    seen: list[tuple[bytes, str]] = []
    plan = fill(bm.RestorePlan, created_at="2026-10-05T14:00:00+03:00")

    def inspect(blob, filename):
        seen.append((os.read(blob, 1 << 20), filename))
        return bm.Inspection(fp=FP, created_at=plan.created_at, plan=plan)
    fake.answer("backups.inspect", inspect)
    chat = _world(fake, tmp_path, panel.router)
    mid = await _send_file(chat, FILE, b"AWGBK1-DUMMY-copy")
    assert seen == [(b"AWGBK1-DUMMY-copy", FILE)]
    assert [(d.op, d.actor, d.idem) for d in fake.acts] == [("backups.inspect", ACTOR, f"u{mid}.1")]
    assert f"- delete #{mid}" in [c.head for c in chat.calls], "копия с ключами осталась в чате"
    ask = [c for c in chat.calls if c.head.startswith("+ send")][-1]
    assert ask.body == restore_plan_text(plan, harness.BOT_USERNAME)
    assert ask.markup == sections.backup.restore_confirm_kb(MAIN, FP)
    ctx = chat.dp.fsm.get_context(bot=chat.bot, chat_id=ADMIN_TG, user_id=ADMIN_TG)
    data = await ctx.get_data()
    assert data["restore_fp"] == FP and data["restore_qtext"] == ask.body


async def test_a_second_copy_puts_the_first_question_under_a_cut(fake, tmp_path):
    chat = _world(fake, tmp_path, panel.router)
    await _send_file(chat, FILE, b"AWGBK1-DUMMY-1")
    first = [c for c in chat.calls if c.head.startswith("+ send")][-1]
    await _send_file(chat, FILE, b"AWGBK1-DUMMY-2")
    first_mid = int(first.head.split("#")[1].split()[0])
    edits = [c for c in chat.calls if c.head == f"= edit #{first_mid}"]
    assert edits and edits[-1].body == texts.stale_finisher(texts.RESTORE_REPLACED, first.body or "")


async def test_a_refused_copy_is_said_in_the_words_of_the_inspection(fake, tmp_path):
    fake.refuse("backups.inspect", "failed", {"why": bm.WRONG_PHRASE})
    chat = _world(fake, tmp_path, panel.router)
    mid = await _send_file(chat, FILE, b"AWGBK1-DUMMY-copy")
    from awgbot.bot.texts.refusals import backups as words
    assert _bodies(chat) == [texts.restore_rejected(words.WRONG_PHRASE)]
    assert f"- delete #{mid}" in [c.head for c in chat.calls]


async def test_a_file_not_like_a_copy_never_reaches_the_agent(fake, tmp_path):
    chat = _world(fake, tmp_path, panel.router)
    mid = await _send_file(chat, "photos.tgz", b"DUMMY")
    assert _ops(fake) == [] and f"- delete #{mid}" not in [c.head for c in chat.calls]
    assert _bodies(chat) == [texts.restore_rejected("не похоже на резервную копию сервера AWG")]
