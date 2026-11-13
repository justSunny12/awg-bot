"""«💾 Бэкапы» и «♻️ Восстановить» через диспетчер роли над настоящим агентом (как в сборке процесса).

- раздел читает модуль копий агента по проводу от нажавшего, а собранный через агента экран — те же
  байты, что прежняя сборка вне события; без роли администратора в идентичности агент отказывает, и
  экрана нет;
- ключевая фраза из чата — действие агента в журнале от `telegram:<номер>`, фразы в журнале нет;
- «♻️ Восстановить»: подготовка и запуск — действия агента в журнале, запуск службой хоста ровно один,
  флаг процесса «запущено» стоит, отложенная копия убрана; отказ запуска — словами службы хоста, и
  отложенная копия убрана, флаг снят; отказ подготовки — вопрос жив, повторное нажатие того же
  сообщения пробует снова; «Отмена» вопроса — отложенная копия убрана действием агента.

Цена ошибки: экран копий мимо агента — без прав и журнала; восстановление, которое агент не записал
от нажавшего, — «кто вернул всех на неделю назад» не узнать; повтор после отказа, отданный из записи
повтора, — кнопка мертва сутки.
"""
from __future__ import annotations

import pytest

from awgbot.bot import sections, texts, ui
from awgbot.bot.roles import MAIN
from awgbot.bot.texts.settings.backup import restore_not_launched
from awgbot.common import config
from tests.botagent import dispatcher_of
from tests.botkit import Chat

pytestmark = pytest.mark.integration

FP = "0123456789ab"
PHRASE = "DUMMY-phrase-of-the-copies"
RESTORE = MAIN.cb.pack("backup", "do", "restore!", FP)


def _journal(services) -> list[tuple[str, str, str]]:
    """Действия журнала, кроме записи имени аккаунта на входе (её пишет охрана входа)."""
    with services.agent.kernel.tx() as cur:
        rows = cur.execute("SELECT actor, op, outcome FROM action_log ORDER BY id")
        return [tuple(r) for r in rows if r[1] != "identity.label_put"]


def _raw_journal(services) -> str:
    with services.agent.kernel.tx() as cur:
        return repr([tuple(r) for r in cur.execute("SELECT * FROM action_log")])


def _chat(services) -> Chat:
    return Chat(dispatcher_of("client", services), config.ADMIN_ID)


def _edits(chat: Chat):
    return [c for c in chat.calls if c.head.startswith(("+ send", "= edit"))]


def _bodies(chat: Chat) -> list[str]:
    return [c.body or "" for c in chat.calls if c.head.startswith("+ send")]


ME = f"telegram:{config.ADMIN_ID}"


# ── раздел ───────────────────────────────────────────────────────────────────

async def test_the_section_is_read_through_the_agent_and_matches_the_former_build(services, monkeypatch):
    services.ensure_admin_client()
    services.backup_set_passphrase(PHRASE)
    asked: list[int] = []
    real = services.agent.backups.state

    def spy():
        asked.append(1)
        return real()
    monkeypatch.setattr(services.agent.backups, "state", spy)
    former = await sections.screen("backup", MAIN, services)          # вне события — прежний путь
    assert asked == []
    chat = _chat(services)
    await chat.press(MAIN.cb.pack("backup"))
    assert asked == [1], "раздел в событии собран не через модуль копий агента"
    last = _edits(chat)[-1]
    assert (last.body, last.markup) == former


async def test_without_the_admin_role_the_agent_refuses_and_no_screen_is_drawn(services):
    chat = _chat(services)                                     # роль — по окружению, у агента её нет
    await chat.press(MAIN.cb.pack("backup"))
    assert [c.toast for c in chat.calls if c.toast] == [ui.Toast.stale]
    assert _edits(chat) == []


async def test_the_phrase_from_the_chat_is_journaled_and_not_kept_in_the_journal(services):
    services.ensure_admin_client()
    chat = _chat(services)
    await chat.press(MAIN.cb.pack("backup", "do", "enc_set"))
    await chat.say(PHRASE)
    await chat.say(PHRASE)
    assert services.backup_encryption_enabled()
    assert _journal(services) == [(ME, "backups.phrase_set", "ok")]
    assert PHRASE not in _raw_journal(services)


# ── «♻️ Восстановить» ────────────────────────────────────────────────────────

@pytest.fixture()
def stashed(services, monkeypatch):
    """Отложенная копия того же выпуска (без перехода); запуск службой хоста — записью."""
    from awgbot.domain.selfupdate import marks
    from awgbot.domain import updinstall as install
    services.ensure_admin_client()
    services.backup_set_passphrase(PHRASE)
    services.restore_stash(FP, b"DUMMY-copy", {}, "2026-10-05T14:00:00+03:00")
    spawned: list[tuple[str, str, str]] = []
    monkeypatch.setattr(install, "restore", lambda copy, release="", version="": spawned.append((copy, release,
                                                                                                 version)))
    busy: list[bool] = []
    monkeypatch.setattr(marks, "install_busy", lambda: busy.pop(0) if busy else False)
    services.spawned, services.busy = spawned, busy
    return services


async def test_a_press_prepares_and_starts_through_the_agent_once(stashed):
    chat = _chat(stashed)
    await chat.press(RESTORE)
    assert _journal(stashed) == [(ME, "backups.restore_prepare", "ok"), (ME, "backups.restore_start", "ok")]
    assert len(stashed.spawned) == 1
    assert stashed._restore_running is True and stashed.restore_stashed(FP) is None
    assert texts.RESTORE_STARTED in _bodies(chat)


async def test_a_refused_launch_says_why_drops_the_copy_and_frees_the_button(stashed, monkeypatch):
    from awgbot.agent.updates.github.release import UpdateError
    from awgbot.domain import updinstall as install

    def refuse(copy, release="", version=""):
        raise UpdateError("DUMMY: юнит не поставлен")
    monkeypatch.setattr(install, "restore", refuse)
    chat = _chat(stashed)
    await chat.press(RESTORE)
    assert _bodies(chat)[-1] == restore_not_launched("DUMMY: юнит не поставлен")
    assert _journal(stashed) == [(ME, "backups.restore_prepare", "ok"), (ME, "backups.restore_start", "failed"),
                                 (ME, "backups.restore_drop", "ok")]
    assert stashed.restore_stashed(FP) is None and not getattr(stashed, "_restore_running", False)


async def test_a_refused_preparation_keeps_the_question_and_the_same_message_tries_again(stashed):
    stashed.busy.extend([False, True])                       # чтение пропустило, подготовка застала замок
    chat = _chat(stashed)
    await chat.press(RESTORE)
    assert _bodies(chat)[-1] == restore_not_launched(texts.RESTORE_INSTALL_BUSY)
    assert stashed.restore_stashed(FP) is not None and not getattr(stashed, "_restore_running", False)
    await chat.press(RESTORE)                                 # то же сообщение — новая попытка, а не прежний отказ
    assert _journal(stashed) == [(ME, "backups.restore_prepare", "failed"), (ME, "backups.restore_prepare", "ok"),
                                 (ME, "backups.restore_start", "ok")]
    assert len(stashed.spawned) == 1


async def test_dropping_the_question_drops_the_copy_through_the_agent(stashed):
    dp = dispatcher_of("client", stashed)
    chat = Chat(dp, config.ADMIN_ID)
    ctx = dp.fsm.get_context(bot=chat.bot, chat_id=config.ADMIN_ID, user_id=config.ADMIN_ID)
    await ctx.update_data(restore_fp=FP)
    await chat.press(MAIN.cb.pack("backup", "do", "restore_drop"))
    assert _journal(stashed) == [(ME, "backups.restore_drop", "ok")]
    assert stashed.restore_stashed(FP) is None
    assert [c.toast for c in chat.calls if c.toast] == [ui.Toast.file_dropped]
