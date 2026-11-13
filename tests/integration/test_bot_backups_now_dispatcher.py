"""«💾 Сделать сейчас» и копия, присланная в чат, через диспетчер роли над настоящим агентом (как в сборке
процесса).

- «Сделать сейчас» в чат: снятие и доставка — действия агента в журнале от `telegram:<номер>`, файл
  копии уходит документом с подписью прежних слов, отметка события закрыта;
- «Сделать сейчас» на почту: снятие и письмо — действия агента в журнале; письмо уходит прежним методом
  с прежней подписью, в чат — «отправлена на <ящик>», файлов нет;
- файл копии в чате: осмотр — действие агента в журнале, копия отложена агентом под отпечатком кнопки,
  вопрос — те же байты, что вопрос прежнего пути по тому же файлу; отказ — те же слова, что у прежнего
  осмотра.

Цена ошибки: копия, снятая не через агента, — без прав и журнала; подпись или вопрос не теми словами —
администратор восстанавливает, не поняв, что вернётся; отложенная не тем отпечатком — кнопка
«♻️ Восстановить» отвечает «файла уже нет».
"""
from __future__ import annotations

import datetime as _dt

import pytest

from awgbot.agent.backups import _events
from awgbot.bot import texts
from awgbot.bot.roles import MAIN
from awgbot.common import config, settings
from awgbot.render import timeutil
from tests.botagent import dispatcher_of
from tests.botkit import Chat
from tests.screens import harness

pytestmark = pytest.mark.integration

PHRASE = "DUMMY-phrase-of-the-copies"
NOW = MAIN.cb.pack("backup", "do", "now")
ME = f"telegram:{config.ADMIN_ID}"
NAME = "awg-bot-backup-main-20261111_120000.tgz.enc"


def _journal(services) -> list[tuple[str, str, str]]:
    with services.agent.kernel.tx() as cur:
        rows = cur.execute("SELECT actor, op, outcome FROM action_log ORDER BY id")
        return [tuple(r) for r in rows if r[1] != "identity.label_put"]


def _chat(services) -> Chat:
    return Chat(dispatcher_of("client", services), config.ADMIN_ID)


@pytest.fixture()
def copies(services, monkeypatch):
    """Фраза задана, копия снимается настоящей операцией агента с подменённым архивом, время подписи —
    одно (подпись несёт минуты)."""
    services.ensure_admin_client()
    services.backup_set_passphrase(PHRASE)
    config.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    path = config.BACKUP_DIR / NAME
    path.write_bytes(b"DUMMY-copy")
    monkeypatch.setattr(_events, "make", lambda m: [str(path)])
    fixed = _dt.datetime(2026, 11, 11, 12, 0, tzinfo=timeutil.TZ)
    monkeypatch.setattr(timeutil, "now", lambda: fixed)
    return services


async def test_a_copy_to_the_chat_is_made_and_delivered_through_the_agent(copies):
    services = copies
    services.agent.backups.event_mark("host")
    sent: list[tuple[bytes, str | None]] = []
    chat = _chat(services)
    real = chat.session._answer

    def answer(method):
        if type(method).__name__ == "SendDocument":
            sent.append((method.document.data, method.caption))
        return real(method)
    chat.session._answer = answer
    await chat.press(NOW)
    assert _journal(services) == [(ME, "backups.make", "ok"), (ME, "backups.make_delivered", "ok")]
    assert sent == [(b"DUMMY-copy", services.backup_caption())], "подпись копии — не прежними словами"
    assert services.agent.backups.store.get(_events.EVENT_KEY) in (None, ""), "отметка события не закрыта"


async def test_a_copy_by_mail_goes_by_the_former_method_and_no_file_goes_to_the_chat(copies, monkeypatch):
    services = copies
    services.db.set_state("email_login", "admin@example.org")
    services.db.set_state("email_password", "DUMMY")
    for k, v in (("email.imap_host", "imap.example.org"), ("email.imap_port", 993),
                 ("email.smtp_host", "smtp.example.org"), ("email.smtp_port", 465)):
        settings.set_value(k, v)
    settings.set_value("app.scheduler.backup_channel", "email")
    mailed: list[tuple[list[str], str]] = []
    monkeypatch.setattr(services, "email_send_backup", lambda paths, caption="": mailed.append((list(paths), caption)))
    chat = _chat(services)
    await chat.press(NOW)
    assert _journal(services) == [(ME, "backups.make", "ok"), (ME, "backups.mail", "ok")]
    assert mailed == [([str(config.BACKUP_DIR / NAME)], services.backup_caption())]
    assert [c.body for c in chat.calls if c.head.startswith("+ send")] == [texts.backup_mailed("admin@example.org")]
    assert not any(c.head.startswith("+ document") for c in chat.calls)


# ── файл копии в чате ────────────────────────────────────────────────────────

@pytest.fixture()
def offered(services, monkeypatch):
    """Копии снимков экрана: фраза — та, которой они зашифрованы, версия кода — их линия."""
    from awgbot.common import compat
    from tests.screens import shots_admin_settings_flows as flows
    services.ensure_admin_client()
    monkeypatch.setattr(config, "INSTALLED_VERSION", "4.0.0")
    monkeypatch.setattr(compat, "COMPAT_FLOOR", "4.0.0")
    services.backup_set_passphrase(flows._PHRASE_TEXT)
    return services, flows


async def _send(chat: Chat, name: str, data: bytes) -> None:
    mid = chat.session.next_id()
    fid = f"DUMMYFILE{mid}"
    chat.session.files[fid] = data
    doc = {"file_id": fid, "file_unique_id": fid, "file_name": name, "file_size": len(data)}
    await chat.dp.feed_update(chat.bot, harness.message_update(mid, chat.session, chat.uid, chat.name, None, mid,
                                                               document=doc))


async def test_a_copy_in_the_chat_is_inspected_by_the_agent_and_asked_as_before(offered):
    import hashlib

    from awgbot.domain.backup.plan import Plan
    services, flows = offered
    blob = flows._BK_PLAN
    former = services.inspect_backup(blob, flows._BK_NAME)                 # прежний осмотр того же файла
    assert former["ok"], former
    chat = _chat(services)
    await _send(chat, flows._BK_NAME, blob)
    assert _journal(services) == [(ME, "backups.inspect", "ok")]
    fp = hashlib.sha256(blob).hexdigest()[:12]
    assert services.restore_stashed(fp) is not None, "копия не отложена под отпечатком кнопки"
    ask = [c for c in chat.calls if c.head.startswith("+ send")][-1]
    assert ask.body == texts.restore_offer_plan(Plan.from_dict(former["plan"]), harness.BOT_USERNAME)
    assert fp in repr(ask.markup)


@pytest.mark.parametrize("which", ["_BK_GW", "_BK_OLD", "_BK_ADMIN", "_BK_OPEN"])
async def test_a_refused_copy_is_said_in_the_words_of_the_former_inspection(offered, which):
    services, flows = offered
    blob = getattr(flows, which)
    former = services.inspect_backup(blob, flows._BK_NAME)
    assert not former["ok"]
    chat = _chat(services)
    await _send(chat, flows._BK_NAME, blob)
    assert [c.body for c in chat.calls if c.head.startswith("+ send")] == [texts.restore_rejected(former["error"])]
    assert _journal(services) == [(ME, "backups.inspect", "failed")]
