"""
Задание планировщика «письма с кодом выхода из приостановки» — прежнее
правило после перевода на такт модуля почты и модуль подписок.

Что стережём — наблюдаемое поведение задания: ящик не открывается, пока нет
ни одной приостановки с кодом или выход письмом выключен; принятый код
снимает приостановку, отправителю уходит ответ, владельцу и держателям
переданных устройств — события очереди, по одному на адресата; неверный,
просроченный и уже использованный код ничего не снимает и никому ничего не
шлёт; два письма с кодами двух профилей за один такт снимают обе
приостановки; одно и то же письмо дважды — одно снятие; ящик, упавший на
середине, не роняет задание: что успели снять — снято, слов о том нет (как и
прежде), отказ — строкой журнала. Само задание в чат не пишет: о снятых говорит
очередь событий.

Цена ошибки: человек, у которого Telegram ходит только через этот VPN, шлёт
код — и не получает доступ (или получает, но никто, включая держателей его
устройств, не узнаёт); ящик, открываемый каждую минуту без нужды, — лишний
след в сети; задание, павшее на ящике, перестаёт работать до перезапуска.
"""
from __future__ import annotations

import datetime
import imaplib

import pytest

from awgbot.agent.blocks import ClientBlock
from awgbot.common import settings
from awgbot.infra import email_resume, mail
from awgbot.proto import events as ev
from awgbot.runtime import scheduler as schedpkg
from awgbot.runtime.scheduler.jobs import core_jobs
from awgbot.util import timeutil
from tests import eventkit, eventto

pytestmark = pytest.mark.e2e

SENDER = "user@example.org"


class _Box:
    """Ящик IMAP: непрочитанные письма в INBOX по темам, отметка «прочитано»
    по `store`; `fail_at` — номер письма, на чьём чтении соединение рвётся."""

    subjects: list[str] = []
    seen: set[int] = set()
    opened = 0
    fail_at: int | None = None

    def __init__(self, *a, **k):
        type(self).opened += 1

    def login(self, u, p):
        pass

    def select(self, box):
        if box != "INBOX":
            raise imaplib.IMAP4.error("no such mailbox")
        return "OK", [b"1"]

    def search(self, charset, criterion):
        nums = [str(i + 1).encode() for i in range(len(self.subjects)) if i + 1 not in self.seen]
        return "OK", [b" ".join(nums)]

    def fetch(self, num, spec):
        n = int(num)
        if self.fail_at == n:
            raise OSError("DUMMY connection reset")
        return "OK", [(b"1 (BODY[HEADER] {}", f"Subject: {self.subjects[n - 1]}\r\nFrom: {SENDER}\r\n\r\n".encode())]

    def store(self, num, flag, val):
        type(self).seen.add(int(num))

    def logout(self):
        pass


@pytest.fixture
def box(monkeypatch, services):
    _Box.subjects, _Box.seen, _Box.opened, _Box.fail_at = [], set(), 0, None
    replies: list[str] = []
    monkeypatch.setattr(mail.net4, "IMAP4_SSL4", _Box)
    monkeypatch.setattr(email_resume, "send_success_reply", lambda acc, to: replies.append(to))
    _Box.replies = replies
    services.email_save("box@example.org", "DUMMY-mail-password", "imap.example.org", 993, "smtp.example.org", 587)
    return _Box


@pytest.fixture
def sent(monkeypatch):
    """Уведомления, отданные заданием на рассылку, — пачками, как ушли."""
    batches: list[list] = []

    async def capture(bot, notes):
        batches.append(list(notes))
    monkeypatch.setattr(schedpkg, "send_notifications", capture)
    return batches


def _job(services, bot):
    return core_jobs(services, bot, services.db)["email_resume"]


def _paused(services, make_active_client, name: str, tg: int) -> tuple[int, str]:
    cid = make_active_client(name, tg_id=tg, period_kind="year").id
    services.add_device(cid, "phone")
    ok, _r, _n, code = services.enter_pause(cid, 7)
    assert ok and code
    return cid, code


def _is_paused(services, cid: int) -> bool:
    return bool(int(services.db.get_client(cid).block_reason) & int(ClientBlock.PAUSED))


def _flat(batches) -> list:
    return [n for b in batches for n in b]


def _resumed(services) -> list[tuple[str, int]]:
    """События «приостановка снята» в очереди: (вариант, аккаунт Telegram) по порядку."""
    return [(e.variant, tg) for e in eventkit.queued(services, ev.evt_subscription_resumed)
            for tg in eventto.accounts(services, e)]


# ── когда ящик не открывается ────────────────────────────────────────────────

async def test_the_box_is_not_opened_without_a_live_code(services, fake_bot, box, sent, make_active_client):
    make_active_client("Idle", tg_id=7501, period_kind="year")
    box.subjects = ["DUMMYCODE"]
    await _job(services, fake_bot)()
    assert box.opened == 0, "ящик читали без единой приостановки с кодом"
    assert _flat(sent) == []


async def test_the_box_is_not_opened_when_resume_by_mail_is_off(services, fake_bot, box, sent, make_active_client):
    cid, code = _paused(services, make_active_client, "Off", 7502)
    settings.set_value("email.resume_enabled", False)
    box.subjects = [code]
    await _job(services, fake_bot)()
    assert box.opened == 0, "выход письмом выключен, а ящик читали"
    assert _is_paused(services, cid) and _flat(sent) == []


# ── принятый код ─────────────────────────────────────────────────────────────

async def test_an_accepted_code_lifts_the_pause_answers_and_tells_owner_and_holder(
        services, fake_bot, box, sent, make_active_client):
    cid = make_active_client("Vac", tg_id=7503, period_kind="year").id
    services.add_device(cid, "phone")
    lent = services.add_device(cid, "tablet").device_id
    services.activate_friend(services.make_device_friendly(lent), tg_id=97503)
    ok, _r, _n, code = services.enter_pause(cid, 7)
    assert ok and code
    box.subjects = ["WRONGCODE", code]
    await _job(services, fake_bot)()
    assert not _is_paused(services, cid), "код принят, а приостановка осталась"
    assert box.replies == [SENDER], "ответ — ровно на принятый код"
    got = _resumed(services)
    assert ("email_code", 7503) in got, got
    assert sorted(to for _v, to in got) == [7503, 97503], "владельцу и держателю — по одному событию"
    assert {v for v, _to in got} == {"email_code"}, got
    assert _flat(sent) == [], "задание само разослало уведомления мимо очереди"


async def test_the_owner_notice_reaches_the_chat(services, fake_bot, box, make_active_client):
    """Без подмены рассылки: уведомление о снятии уходит в чат владельца."""
    cid, code = _paused(services, make_active_client, "Chat", 7504)
    box.subjects = [code]
    await _job(services, fake_bot)()
    await eventkit.deliver(services, fake_bot)
    assert [r[1] for r in fake_bot.records if r[0] == "send_message"] == [7504]


async def test_two_letters_with_two_codes_in_one_tick_lift_both(services, fake_bot, box, sent, make_active_client):
    a, code_a = _paused(services, make_active_client, "A", 7505)
    b, code_b = _paused(services, make_active_client, "B", 7506)
    box.subjects = [code_a, code_b]
    await _job(services, fake_bot)()
    assert not _is_paused(services, a) and not _is_paused(services, b)
    assert sorted(to for _v, to in _resumed(services)) == [7505, 7506]
    assert box.replies == [SENDER, SENDER]


async def test_the_same_code_twice_in_one_tick_lifts_once(services, fake_bot, box, sent, make_active_client):
    cid, code = _paused(services, make_active_client, "Twice", 7507)
    box.subjects = [code, code]
    await _job(services, fake_bot)()
    assert not _is_paused(services, cid)
    assert _resumed(services) == [("email_code", 7507)], \
        "второе письмо с тем же кодом сняло приостановку второй раз"
    assert box.replies == [SENDER], "на второе письмо с погашенным кодом ушёл ответ"


# ── код не принят ────────────────────────────────────────────────────────────

async def test_a_wrong_code_lifts_nothing_and_tells_nobody(services, fake_bot, box, sent, make_active_client):
    cid, _code = _paused(services, make_active_client, "Wrong", 7508)
    box.subjects = ["ZZZZZZZZ", "WRONGXXX"]
    await _job(services, fake_bot)()
    assert _is_paused(services, cid), "неверный код снял приостановку"
    assert _resumed(services) == [] and box.replies == []
    assert box.seen == {1, 2}, "непринятое письмо не помечено прочитанным — читалось бы каждый такт"


async def test_a_used_code_lifts_nothing_in_the_next_tick(services, fake_bot, box, sent, make_active_client):
    cid, code = _paused(services, make_active_client, "Used", 7509)
    box.subjects = [code]
    job = _job(services, fake_bot)
    await job()
    assert not _is_paused(services, cid)
    ok, _r, _n, fresh = services.enter_pause(cid, 3)              # новая приостановка — новый код
    assert ok and fresh != code
    box.subjects, box.seen = [code], set()                        # письмо со старым кодом пришло снова
    eventkit.take(services)
    await job()
    assert _is_paused(services, cid), "погашенный код снял новую приостановку"
    assert _resumed(services) == []


async def test_a_code_of_a_pause_ended_by_its_term_lifts_nothing(services, fake_bot, box, sent, make_active_client):
    """Срок приостановки вышел и такт её снял — код погас вместе с ней; письмо
    с ним ящик уже не открывает (живых кодов нет)."""
    cid, code = _paused(services, make_active_client, "Term", 7510)
    long_ago = timeutil.to_iso(timeutil.now() - datetime.timedelta(days=30))
    with services.db._tx() as c:
        c.execute("UPDATE client_pause SET pause_active_since = ? WHERE client_id = ?", (long_ago, cid))
    services.check_pauses()
    assert not _is_paused(services, cid)
    eventkit.take(services)
    box.subjects = [code]
    await _job(services, fake_bot)()
    assert box.opened == 0 and _resumed(services) == []


# ── ящик упал ────────────────────────────────────────────────────────────────

async def test_a_box_failing_mid_tick_keeps_what_was_lifted_sends_nothing_and_logs(
        services, fake_bot, box, sent, make_active_client, caplog):
    a, code_a = _paused(services, make_active_client, "Mid", 7511)
    b, code_b = _paused(services, make_active_client, "Late", 7512)
    box.subjects, box.fail_at = [code_a, code_b], 2
    with caplog.at_level("WARNING"):
        await _job(services, fake_bot)()                          # задание не падает
    assert not _is_paused(services, a), "снятое до обрыва вернулось"
    assert _is_paused(services, b)
    assert _resumed(services) == [], "слова такта, оборванного ящиком, ушли"
    assert "email_resume poll" in caplog.text and "DUMMY connection reset" in caplog.text, caplog.text
