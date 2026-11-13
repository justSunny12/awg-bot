"""«💾 Бэкапы» и восстановление из чата на подставном агенте: диспетчер разделов сервера, макет Bot API,
хранилище бота во временном каталоге — без базы агента и службы хоста.

- раздел — одна пачка от нажавшего: состояние копий модуля копий и настройки раздела; текст и
  клавиатура показывают ответ агента (фраза, шлюзы, строки слотов, автобэкапы, канал), а не файлы;
- «🔐 Шифрование» — состояние копий от нажавшего;
- канал «на e-mail» — ящик и фраза одной пачкой: ящика нет — вопрос с «✉️ Подключить ящик», фразы
  нет — всплывашка, иначе запись канала;
- ключевая фраза из чата — `backups.phrase_set` от приславшего под ключом сообщения; короткая —
  переспрос без обращения к агенту;
- «♻️ Восстановить»: чтение «можно ли» до ответа на нажатие («уже восстанавливаю», «файл уже не у
  меня», замок установки — без подготовки); подготовка без ключа повтора — повторное нажатие после
  отказа подготовки пробует снова; «восстанавливаю» — до запуска; отказ запуска службой хоста —
  её словами, и отложенная копия убирается; второе нажатие, пока первое не кончилось, — «уже
  восстанавливаю» без второго обращения к агенту.

Цена ошибки: раздел по файлам мимо агента; повтор кнопки после «GitHub не ответил» отдаёт тот же
отказ сутки; запуск раньше «восстанавливаю» — служба остановится, а человек не узнает, что идёт;
двойное нажатие — две подготовки разом.
"""
from __future__ import annotations

import asyncio
import threading
from pathlib import Path

import pytest

from awgbot.agent.access.model import Who
from awgbot.agent.backups import model as bm
from awgbot.agent.notify.mail.model import Box
from awgbot.agent.settings import model as sm
from awgbot.bot import sections, store, texts, ui
from awgbot.bot.agent import AgentClient
from awgbot.bot.roles import MAIN
from awgbot.bot.screens import backups as bscreen
from awgbot.bot.sections import conf
from awgbot.bot.texts.refusals import backups as refusal_words
from awgbot.bot.texts.settings.backup import restore_not_launched
from awgbot.common import settings
from awgbot.proto.types import Port
from tests.botkit import Chat, dispatcher
from tests.fakeagent import FakeAgent, fill
from tests.fakeagent_samples import ADMIN, ADMIN_TG

pytestmark = pytest.mark.e2e

ACTOR = f"telegram:{ADMIN_TG}"
FP = "0123456789ab"
RESTORE = MAIN.cb.pack("backup", "do", "restore!", FP)
BOX = Box(login="box@example.org", imap_host="imap.example.org", imap_port=Port(993), smtp_host="smtp.example.org",
          smtp_port=Port(587))


class Legacy:
    """Прежний слой — только то, что разделу нужно для сборки роутера; к копиям он не ходит."""

    def __init__(self, base: Path) -> None:
        self.db = type("Db", (), {"path": str(base)})()

    def gateway_rekey_slots(self):
        return []

    def gateway_token_slots(self):
        return []


def _world(fake: FakeAgent, tmp_path: Path) -> Chat:
    fake.answer("access.whoami", Who(actor=ACTOR, participant=ADMIN, roles=["admin"], profile=None, holder=None,
                                     held=[], name="A"))
    old = Legacy(tmp_path / "bot.db")
    dp = dispatcher(AgentClient.connect(fake), sections.make_router(MAIN), role="admin", store=store.of(old))
    dp["services"] = old
    return Chat(dp, ADMIN_TG)


def _values(**held):
    def get(keys):
        return [sm.Value(key=k, kind=type(held[k]).__name__, text=str(held[k]).lower()
                         if isinstance(held[k], bool) else str(held[k])) if k in held
                else sm.Value(key=k, kind="absent", text="") for k in keys]
    return get


def _ops(fake: FakeAgent) -> list[tuple[str, str | None]]:
    return [(s.op, s.actor) for s in fake.calls if s.op != "access.whoami"]


def _sent(chat: Chat):
    return [c for c in chat.calls if c.head.startswith(("+ send", "= edit"))]


def _toasts(chat: Chat) -> list[str]:
    return [c.toast for c in chat.calls if c.toast]


def _bodies(chat: Chat) -> list[str]:
    return [c.body or "" for c in chat.calls if c.head.startswith("+ send")]


@pytest.fixture()
def fake():
    return FakeAgent("client")


# ── раздел ───────────────────────────────────────────────────────────────────

async def test_the_section_is_one_batch_of_the_presser_and_shows_the_agent(fake, tmp_path):
    state = bm.BackupsState(encryption=True, channel="telegram", has_slots=True, last_month="",
                            slots=[bm.SlotRow(slot=2, name="Pi4", label="", state="offline",
                                              seen="2026-10-12T09:00:00+03:00", keep_at="2026-10-12T08:40:00+03:00")],
                            busy=None, event_at=None)
    fake.answer("backups.state", state)
    fake.answer("settings.get", _values(**{bscreen.ENABLED: True, bscreen.CHANNEL: "email", bscreen.DAY: 5,
                                           bscreen.HOUR: 3}))
    settings.set_value(bscreen.CHANNEL, "telegram")              # файлы говорят другое — экран им не верит
    settings.set_value(bscreen.DAY, 1)
    chat = _world(fake, tmp_path)
    await chat.press(MAIN.cb.pack("backup"))
    assert _ops(fake) == [("backups.state", ACTOR), ("settings.get", ACTOR)]
    assert list(fake.calls[-1].args["keys"]) == list(bscreen.KEYS)
    body = _sent(chat)[-1].body or ""
    assert "Каждое 5-е число" in body and "на e-mail" in body
    assert "«Pi4» не на связи с 12.10" in body
    labels = [b.text for row in _sent(chat)[-1].markup.inline_keyboard for b in row]
    assert "📨 Куда: E-mail" in labels and any(t.startswith("✏️ 5-е, 03:00") for t in labels)


async def test_without_a_phrase_the_section_is_one_button_and_no_slot_lines(fake, tmp_path):
    fake.answer("backups.state", fill(bm.BackupsState, encryption=False, has_slots=True,
                                      slots=[bm.SlotRow(slot=1, name="Pi", label="", state="waiting", seen=None,
                                                        keep_at=None)]))
    chat = _world(fake, tmp_path)
    await chat.press(MAIN.cb.pack("backup"))
    last = _sent(chat)[-1]
    assert last.markup == sections.backup.keyboard(MAIN, False)
    assert "Pi" not in (last.body or "") and "ключи линков шлюзов" in (last.body or "")


async def test_the_encryption_screen_reads_the_state_of_the_presser(fake, tmp_path):
    chat = _world(fake, tmp_path)
    await chat.press(MAIN.cb.pack("backup", "do", "enc"))
    assert _ops(fake) == [("backups.state", ACTOR)]
    assert _sent(chat)[-1].body == texts.backup_encryption_text("passphrase", MAIN)


# ── канал «на e-mail» ────────────────────────────────────────────────────────

async def test_the_mail_channel_without_a_mailbox_asks_to_connect_one(fake, tmp_path):
    fake.answer("settings.get", _values(**{bscreen.CHANNEL: "telegram"}))
    chat = _world(fake, tmp_path)
    await chat.press(MAIN.cb.pack("backup", "cycle", bscreen.CHANNEL))
    assert ("notify.mail.box", ACTOR) in _ops(fake) and ("backups.state", ACTOR) in _ops(fake)
    assert fake.acts == []
    assert _sent(chat)[-1].body == texts.email_not_configured("backup")


async def test_the_mail_channel_without_a_phrase_is_refused_by_a_toast(fake, tmp_path):
    fake.answer("settings.get", _values(**{bscreen.CHANNEL: "telegram"}))
    fake.answer("notify.mail.box", BOX)
    fake.answer("backups.state", fill(bm.BackupsState, encryption=False))
    chat = _world(fake, tmp_path)
    await chat.press(MAIN.cb.pack("backup", "cycle", bscreen.CHANNEL))
    assert fake.acts == [] and _toasts(chat)[-1] == texts.backup_needs_encryption(MAIN)


async def test_the_mail_channel_with_a_mailbox_and_a_phrase_is_written(fake, tmp_path):
    fake.answer("settings.get", _values(**{bscreen.CHANNEL: "telegram"}))
    fake.answer("notify.mail.box", BOX)
    chat = _world(fake, tmp_path)
    await chat.press(MAIN.cb.pack("backup", "cycle", bscreen.CHANNEL))
    assert [(d.op, d.actor, d.args) for d in fake.acts] == [
        ("settings.set", ACTOR, {"key": bscreen.CHANNEL, "value": "email"})]


# ── ключевая фраза ───────────────────────────────────────────────────────────

async def test_the_phrase_is_set_by_the_agent_for_the_sender(fake, tmp_path):
    chat = _world(fake, tmp_path)
    await chat.press(MAIN.cb.pack("backup", "do", "enc_set"))
    await chat.say("DUMMY-phrase-1234")
    n = await chat.say("DUMMY-phrase-1234")
    assert [(d.op, d.actor, d.args, d.outcome) for d in fake.acts] == [
        ("backups.phrase_set", ACTOR, {"phrase": "DUMMY-phrase-1234"}, "ok")]
    assert fake.acts[0].idem == f"u{n}.1"
    assert texts.BACKUP_PASSPHRASE_SET in _bodies(chat)[-1]


async def test_a_short_phrase_is_asked_again_before_the_agent(fake, tmp_path):
    chat = _world(fake, tmp_path)
    await chat.press(MAIN.cb.pack("backup", "do", "enc_set"))
    await chat.say("x" * (bscreen.PHRASE_MIN - 1))
    assert fake.acts == []
    assert any(f"короче {bscreen.PHRASE_MIN} символов" in b for b in _bodies(chat))


# ── «♻️ Восстановить» ────────────────────────────────────────────────────────

def _restore_ops(fake: FakeAgent) -> list[str]:
    return [s.op for s in fake.calls if s.op.startswith("backups.restore")]


async def test_a_ready_copy_is_prepared_then_said_then_started(fake, tmp_path):
    chat = _world(fake, tmp_path)
    said_before_start: list[bool] = []

    def start(fp):
        said_before_start.append(texts.RESTORE_STARTED in _bodies(chat))
    fake.answer("backups.restore_start", start)
    await chat.press(RESTORE)
    assert _restore_ops(fake) == ["backups.restore_ready", "backups.restore_prepare", "backups.restore_start"]
    assert all(s.actor == ACTOR and s.args.get("fp") == FP for s in fake.calls if s.op.startswith("backups."))
    prepare, start_act = fake.acts
    assert prepare.idem is None, "подготовка — без ключа повтора: повтор после отказа пробует снова"
    assert start_act.idem and start_act.outcome == "ok"
    assert said_before_start == [True], "«восстанавливаю» — до запуска"


@pytest.mark.parametrize("ready, toast", [
    (bm.RestoreReady(running=True, file=False, install_busy=False), ui.toast(texts.RESTORE_ALREADY)),
    (bm.RestoreReady(running=False, file=False, install_busy=False), ui.Toast.no_file),
])
async def test_what_the_read_refuses_is_a_toast_without_preparing(fake, tmp_path, ready, toast):
    fake.answer("backups.restore_ready", ready)
    chat = _world(fake, tmp_path)
    await chat.press(RESTORE)
    assert _restore_ops(fake) == ["backups.restore_ready"] and fake.acts == []
    assert _toasts(chat) == [toast]


async def test_the_install_lock_is_a_line_and_the_question_stays(fake, tmp_path):
    fake.answer("backups.restore_ready", bm.RestoreReady(running=False, file=True, install_busy=True))
    chat = _world(fake, tmp_path)
    await chat.press(RESTORE)
    assert fake.acts == []
    assert _bodies(chat)[-1] == restore_not_launched(texts.RESTORE_INSTALL_BUSY)


async def test_a_refused_preparation_is_said_and_a_second_press_tries_again(fake, tmp_path):
    fake.refuse("backups.restore_prepare", "failed", {"why": bm.GITHUB_DOWN, "version": "4.0.1"})
    chat = _world(fake, tmp_path)
    await chat.press(RESTORE)
    words = refusal_words.WORDS[("backups.restore_prepare", bm.GITHUB_DOWN)]
    assert _bodies(chat)[-1] == restore_not_launched(words({"version": "4.0.1"}))
    fake.answer("backups.restore_prepare", fill(bm.Prepared))
    await chat.press(RESTORE)                                   # то же сообщение вопроса — новая попытка
    assert [(d.op, d.outcome) for d in fake.acts] == [("backups.restore_prepare", "failed"),
                                                      ("backups.restore_prepare", "ok"),
                                                      ("backups.restore_start", "ok")]


async def test_a_refused_launch_is_said_in_the_words_of_the_host_service_and_the_copy_is_dropped(fake, tmp_path):
    fake.refuse("backups.restore_start", "failed", {"why": bm.LAUNCH, "detail": "unit <x> не поставлен"})
    chat = _world(fake, tmp_path)
    await chat.press(RESTORE)
    assert _bodies(chat)[-2:] == [texts.RESTORE_STARTED, restore_not_launched("unit <x> не поставлен")]
    assert [(d.op, d.outcome) for d in fake.acts] == [("backups.restore_prepare", "ok"),
                                                      ("backups.restore_start", "failed"),
                                                      ("backups.restore_drop", "ok")]
    assert fake.acts[-1].args == {"fp": FP}
    fake.answer("backups.restore_ready", bm.RestoreReady(running=False, file=False, install_busy=False))
    await chat.press(RESTORE)                                   # вопрос закрыт, флаг снят: ответ — «файла нет»
    assert _toasts(chat)[-1] == ui.Toast.no_file and len(fake.acts) == 3


async def test_a_second_press_while_the_first_is_running_is_already_restoring(fake, tmp_path):
    entered, release = threading.Event(), threading.Event()

    def ready(fp):
        entered.set()
        release.wait(30)
        return bm.RestoreReady(running=False, file=True, install_busy=False)
    fake.answer("backups.restore_ready", ready)
    chat = _world(fake, tmp_path)
    first = asyncio.create_task(chat.press(RESTORE))
    await asyncio.to_thread(entered.wait, 30)
    await chat.press(RESTORE)
    assert _toasts(chat) == [ui.toast(texts.RESTORE_ALREADY)]
    assert _restore_ops(fake) == ["backups.restore_ready"]
    release.set()
    await first
    assert [d.op for d in fake.acts] == ["backups.restore_prepare", "backups.restore_start"]
    await chat.press(RESTORE)                                   # запущено — процесс бота помнит
    assert _toasts(chat)[-1] == ui.toast(texts.RESTORE_ALREADY) and len(fake.acts) == 2


async def test_a_button_of_a_former_file_is_refused_by_a_toast(fake, tmp_path):
    chat = _world(fake, tmp_path)
    ctx = chat.dp.fsm.get_context(bot=chat.bot, chat_id=ADMIN_TG, user_id=ADMIN_TG)
    await ctx.update_data(restore_fp="bbbbbbbbbbbb")
    await chat.press(RESTORE)
    assert _toasts(chat) == [ui.toast(texts.RESTORE_OTHER_FILE)] and fake.acts == []


def test_the_held_settings_reach_the_keyboard_not_the_files():
    settings.set_value(bscreen.ENABLED, False)
    held = conf.Conf({bscreen.ENABLED: True, bscreen.CHANNEL: "email", bscreen.DAY: 7, bscreen.HOUR: 9})
    labels = [b.text for row in sections.backup.keyboard(MAIN, True, held).inline_keyboard for b in row]
    assert "📨 Куда: E-mail" in labels and "💾 Сделать сейчас" in labels
