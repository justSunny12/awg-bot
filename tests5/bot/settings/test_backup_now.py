"""«💾 Сделать сейчас»: копия файлом в чат с подписью копии, доставка отмечена, ход убран; чат отверг файл — отметка
«отвергнута» и причина; Telegram недоступен — отметки нет; письмом — ящик назван, файла в чате нет; письмо не ушло —
причина и файл в чат; подпись при пятнадцати шлюзах не на связи — в пределе Telegram; нет фразы, занятость (имя
шлюза — только тогда), отказ и молчание службы хоста, исход неизвестен — словами в сообщении хода; второе нажатие, пока
снимается первая, второй копии не снимает.

Цена ошибки: администратор думает, что копия у него, а файла нет; копия, ушедшая в чат, не закрывает отметку «нужна
копия» — и снимается снова; отвергнутая чатом висит долгом навсегда; путь файла хоста или чужое имя шлюза ломает
сообщение; подпись длиннее предела Telegram подменяется запасной строкой без шлюзов; двойное касание снимает две
копии.
"""
from __future__ import annotations

import asyncio
import html
import os
import re
import tempfile
import threading
from typing import Any

import pytest

from awgbot.agent.backups.model import Caption, GatewayRef, Made, Offline
from awgbot.agent.slots.model import Slot
from awgbot.bot import errors
from awgbot.bot.agent import VIA
from awgbot.bot.callbacks import SetCB
from awgbot.proto import events as ev
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import IfName, Moment
from awgbot.render import events as templates
from awgbot.render import remarks
from awgbot.render.settings import backup as section_words
from awgbot.render.settings import backup_now as words
from awgbot.render.words import HOST_REFUSED
from tests5.bot._agent import until
from tests5.bot.settings._stand import MID, UID, stand
from tests5.kit.tg import net, ok, too_large

NOW = SetCB(sec="backup", act="do", key="now")
AT = Moment("2026-12-01T12:00:00+05:00")
NAME = "awg-bot-backup-20261201_120000.tgz.enc"
DOC = {"message_id": 950, "date": 0, "chat": {"id": UID, "type": "private"},
       "document": {"file_id": "DUMMY", "file_unique_id": "DUMMY"}}
GW = GatewayRef(slot=2, name="<b>Дача</b>", label="север")  # type: ignore[arg-type]


def _made(**over: Any) -> Made:
    out = {"names": [NAME], "partial": False, "made_at": AT, "caption": Caption([GW], [Offline(GW, AT, AT)], [])}
    out.update(over)
    return Made(**out)  # type: ignore[arg-type]


def _slot(n: int, name: str) -> Slot:
    return Slot(id=n, device=100 + n, name=name, label="", link=IfName(f"awgs{n}"),  # type: ignore[arg-type]
                lan_mode=False, lan_subnets=[], replacing=False, usable=True, created_at=AT)


@pytest.fixture
def copy_file():
    f = tempfile.TemporaryFile()
    f.write(b"DUMMY")
    f.flush()
    fd = os.dup(f.fileno())
    f.close()
    yield fd
    os.close(fd)


def _ready(h, made: Made | None, fd: int | None, *docs: Any) -> Any:
    backups = h.modules["backups"]
    if made is not None:
        backups.answer("make", made)
    if fd is not None:
        backups.answer_with("open", lambda name: os.dup(fd))
    backups.answer("delivered")
    h.s.tg.on("sendDocument", *(docs or (ok(DOC),)))
    return backups


def _own(h) -> list[tuple[str, str]]:
    """(метод, текст) хода и итога — сообщения не меню."""
    return [(m.__api_method__, m.text) for m in h.s.tg.sent if getattr(m, "text", None) and m.__api_method__ in (
        "sendMessage", "editMessageText") and getattr(m, "message_id", None) != MID]


def _docs(h) -> list[Any]:
    return [m for m in h.s.tg.sent if m.__api_method__ == "sendDocument"]


def _menu(h) -> str:
    return [m.rich_message.html for m in h.s.tg.sent if getattr(m, "message_id", None) == MID
            and getattr(m, "rich_message", None)][-1]


# ── в чат ────────────────────────────────────────────────────────────────────
async def test_the_copy_goes_as_a_file_with_its_caption_and_the_progress_leaves(sockdir, copy_file):
    async with stand(sockdir) as h:
        backups = _ready(h, _made(), copy_file)
        await h.press(NOW)
        [doc] = _docs(h)
        assert doc.document.filename == NAME and not doc.disable_notification
        assert "&lt;b&gt;Дача&lt;/b&gt;" in doc.caption and "<b>Дача" not in doc.caption
        assert "?start=gw-2" in doc.caption, "имя шлюза в подписи — ссылкой на его карточку, как у копии по событию"
        assert backups.calls_of("delivered") == [{"made_at": AT, "refused": False}]
        assert _own(h) == [("sendMessage", words.GOING)], "файл ушёл — итога словами нет"
        assert any(m.__api_method__ == "deleteMessage" for m in h.s.tg.sent)
        assert section_words.MAKE_NOW in _menu(h)
        assert h.modules["slots"].calls == [], "имена шлюзов — из ответа копии, слоты не читаются"


async def test_the_caption_of_fifteen_gateways_out_of_touch_stays_within_the_limit_of_telegram(sockdir, copy_file):
    gws = [GatewayRef(slot=n, name=f"Шлюз-с-очень-длинным-именем-номер-{n:02}",  # type: ignore[arg-type]
                      label=f"дальняя площадка {n:02}") for n in range(1, 16)]
    async with stand(sockdir) as h:
        _ready(h, _made(caption=Caption(gws, [Offline(g, AT, AT) for g in gws], [])), copy_file)
        await h.press(NOW)
        [doc] = _docs(h)
    shown = html.unescape(re.sub(r"<[^>]+>", "", doc.caption))
    assert len(shown.encode("utf-16-le")) // 2 <= 1024, "подпись файла длиннее предела Telegram"
    assert doc.caption != templates.fallback(ev.evt_backup_done), "подпись подменена запасной строкой"
    assert "?start=gw-1-" in doc.caption and "?start=gw-15-" not in doc.caption, "подпись не урезана по шлюзам"


async def test_a_file_the_chat_refuses_is_marked_refused_and_said(sockdir, copy_file):
    async with stand(sockdir) as h:
        backups = _ready(h, _made(), copy_file, too_large())
        await h.press(NOW)
        assert backups.calls_of("delivered") == [{"made_at": AT, "refused": True}]
        assert _own(h)[-1] == ("editMessageText", words.not_sent(words.REFUSED))


async def test_telegram_unreachable_leaves_the_copy_undelivered(sockdir, copy_file):
    async with stand(sockdir) as h:
        backups = _ready(h, _made(), copy_file, net(connect=True))
        await h.press(NOW)
        assert backups.calls_of("delivered") == [], "копия не доставлена и не отвергнута — отметки нет"
        assert _own(h)[-1] == ("editMessageText", words.not_sent(words.UNREACHED))


async def test_a_file_already_gone_is_said_and_nothing_is_marked(sockdir):
    async with stand(sockdir) as h:
        backups = _ready(h, _made(), None)
        backups.refuse("open", "failed", {"why": "no_file"})
        await h.press(NOW)
        assert _docs(h) == [] and backups.calls_of("delivered") == []
        assert _own(h)[-1] == ("editMessageText", words.not_sent(words.FILE_GONE))


async def test_a_mark_the_agent_did_not_take_does_not_hide_a_delivered_file(sockdir, copy_file):
    async with stand(sockdir) as h:
        backups = _ready(h, _made(), copy_file)
        backups.reset("delivered").refuse("delivered", "unavailable", {})
        await h.press(NOW)
        assert len(_docs(h)) == 1 and _own(h) == [("sendMessage", words.GOING)]


# ── почтой ───────────────────────────────────────────────────────────────────
async def test_a_mailed_copy_names_the_box_and_stays_out_of_the_chat(sockdir):
    async with stand(sockdir) as h:
        backups = _ready(h, _made(mailed_to="a&b@example.org"), None)
        await h.press(NOW)
        assert _docs(h) == [] and backups.calls_of("open") == [] and backups.calls_of("delivered") == []
        assert _own(h)[-1] == ("editMessageText", words.mailed("a&b@example.org"))
        assert "a&amp;b@example.org" in _own(h)[-1][1]


async def test_a_mail_that_did_not_go_says_why_and_sends_the_file_here(sockdir, copy_file):
    async with stand(sockdir) as h:
        backups = _ready(h, _made(mail_failed=True, mail_check="auth"), copy_file)
        await h.press(NOW)
        assert len(_docs(h)) == 1 and backups.calls_of("delivered") == [{"made_at": AT, "refused": False}]
        assert _own(h)[-1] == ("editMessageText", words.mail_failed(remarks.mail_failed("", "auth"), None))


# ── отказы ───────────────────────────────────────────────────────────────────
HOST = {"op": "files.export", "code": "failed", "why": "read", "detail": "EACCES", "path": "/etc/awg-bot/secret.conf"}


@pytest.mark.parametrize("name, data, said", [
    ("failed", {"why": "no_phrase"}, words.NO_KEY),
    ("failed", {"why": "host", "host": HOST}, words.not_made(HOST_REFUSED)),
    ("unavailable", {"via": "core"}, words.not_made(errors.said("host"))),
    ("timeout", {}, errors.line("timeout")),
    ("unavailable", {"why": "closed"}, errors.line("timeout")),
], ids=["no_phrase", "host", "host_silent", "timeout", "closed"])
async def test_a_refusal_is_told_in_the_progress_message(sockdir, name, data, said):
    async with stand(sockdir) as h:
        backups = _ready(h, None, None)
        backups.refuse("make", name, data)
        await h.press(NOW)
        text = _own(h)[-1][1]
        assert _own(h)[-1][0] == "editMessageText" and text == said
        assert "secret.conf" not in text and _docs(h) == []


@pytest.mark.parametrize("kind", ["rekey", "join"])
async def test_a_busy_link_names_the_gateway_read_only_then(sockdir, kind):
    async with stand(sockdir) as h:
        backups = _ready(h, None, None)
        backups.refuse("make", "busy", {"why": kind, "slot": 3})
        h.modules["slots"].reset("list").answer("list", [_slot(2, "other"), _slot(3, "<i>NAS</i>")])
        await h.press(NOW)
        assert _own(h)[-1] == ("editMessageText", words.held(kind, "<i>NAS</i>", 3))
        slots = h.modules["slots"]
        assert "&lt;i&gt;NAS" in _own(h)[-1][1] and len(slots.calls_of("list")) == 1 and slots.calls_of("channel") == []


async def test_a_busy_link_without_the_gateway_list_is_still_said(sockdir):
    async with stand(sockdir) as h:
        backups = _ready(h, None, None)
        backups.refuse("make", "busy", {"why": "rekey", "slot": 3})
        h.modules["slots"].reset("list").refuse("list", "unavailable", {})
        await h.press(NOW)
        assert _own(h)[-1] == ("editMessageText", words.held("rekey", "", 3))


# ── двойное касание ──────────────────────────────────────────────────────────
async def test_a_second_press_while_the_copy_is_made_makes_no_second_copy(sockdir, copy_file):
    gate = threading.Event()
    async with stand(sockdir) as h:
        backups = _ready(h, None, copy_file)
        backups.answer_with("make", lambda: gate.wait(10) and _made())
        first = asyncio.create_task(h.press(NOW))
        await until(lambda: len(backups.calls_of("make")) == 1)
        await h.press(NOW)
        gate.set()
        await first
        assert len(backups.calls_of("make")) == 1 and len(_docs(h)) == 1
        assert ("", False) in h.answers


async def test_a_press_after_the_copy_makes_the_next_one(sockdir, copy_file):
    async with stand(sockdir) as h:
        backups = _ready(h, _made(), copy_file)
        await h.press(NOW)
        await h.press(NOW)
        assert len(backups.calls_of("make")) == 2


def test_an_unknown_why_of_a_refusal_is_internal_words():
    e = RemoteError("failed", {"why": "odd"}, via=VIA)
    from awgbot.bot.handlers.admin.settings import backup_now
    assert backup_now._refused(e) == words.not_made(errors.said("internal"))
