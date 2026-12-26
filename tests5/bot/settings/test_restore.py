"""Восстановление из присланной копии: приём файла (имя, предел, скачивание, осмотр), вопрос слоем над «💾 Бэкапы» новым
меню, «♻️ Восстановить» (диалог до первого вызова, готовность до ответа, «Восстанавливаю…» до запуска, ответа может не
быть) и «Отмена» (файл отброшен, вопрос закрыт).

Цена ошибки: восстановление запущено дважды, кнопкой о другом файле или без вопроса; открытый архив с ключами остаётся в
истории чата; человек видит «не вышло», а сервер уже восстанавливается — или «восстанавливаю», а запуска не было; чужое имя
шлюза из копии ломает разметку вопроса.
"""
from __future__ import annotations

import asyncio
import threading
from dataclasses import replace

import pytest

from awgbot.agent.backups.model import COPY_IN_MAX, Inspection, RestorePlan, RestoreReady, SlotPlan
from awgbot.agent.backups.model import DAY
from awgbot.bot import errors
from awgbot.bot.callbacks import SetCB
from awgbot.proto import fdio
from awgbot.proto.types import Fingerprint
from awgbot.render import chat
from awgbot.render import restore as plan_words
from awgbot.render.settings import restore as words
from tests5.bot._agent import until
from tests5.bot.profiles import _card
from tests5.bot.settings._stand import MID, UID, stand
from tests5.kit.tg import net, ok

FP, OTHER = "0123456789ab", "ba9876543210"
NAME, PATH = "awg-bot-backup-main-20261005_140000.tgz.enc", "documents/file_1"
BLOB = b"\xab" * 70_000                                  # больше куска скачивания: файл приходит частями
QUESTION = 901                                           # номер, под которым подставной Telegram шлёт богатое меню
PLAN = RestorePlan(line="same", empty=False, slots=[], replaced_profiles=0, replaced_devices=0, expired_now=0,  # type: ignore[arg-type]
                   host_copy="", host_cur="", first_slot_back=False, version="5.0.0",  # type: ignore[arg-type]
                   created_at="2026-10-05T14:00:00+05:00")
GOT = Inspection(fp=Fingerprint(FP), created_at="2026-10-05T14:00:00+05:00", plan=PLAN)
RESTORE = SetCB(sec="backup", act="do", key="restore", val=FP)
DROP = SetCB(sec="backup", act="do", key="restore_drop", val=FP)
READY = RestoreReady(running=False, file=True, busy=False)


def _sent(h, method: str) -> list:
    return [m for m in h.s.tg.sent if m.__api_method__ == method]


def _deleted(h) -> list[int]:
    return [m.message_id for m in _sent(h, "deleteMessage")]


def _said(h) -> str:
    """Последнее обычное сообщение бота (отказ на файл)."""
    return _sent(h, "sendMessage")[-1].text


async def _file(h, name: str = NAME, *, size: int | None = None, blob: bytes = BLOB, fid: str = "f1") -> int:
    """Человек присылает файл; ответ — номер его сообщения."""
    h.s.tg.on("getFile", ok({"file_id": fid, "file_unique_id": "u" + fid, "file_size": len(blob), "file_path": PATH}))
    h.s.tg.file(PATH, blob)
    doc = {"file_id": fid, "file_unique_id": "u" + fid, "file_name": name, "file_size": len(blob) if size is None else size}
    update = h.s.says(UID, None, extra={"document": doc})
    await h.dp.feed_update(h.s.bot, update)
    return update.message.message_id


def _inspected(h, got: Inspection = GOT) -> list[tuple[bytes, str]]:
    """Осмотр отвечает `got`; ответ — что агент получил: содержимое дескриптора и имя."""
    seen: list[tuple[bytes, str]] = []

    def inspect(blob, filename, phrase=None):
        seen.append((fdio.read_fd(blob) or b"", filename))
        return got
    h.modules["backups"].reset("inspect").answer_with("inspect", inspect)
    return seen


def _ready(h, ready: RestoreReady = READY) -> None:
    h.modules["backups"].reset("restore_ready").answer("restore_ready", ready)


async def _asked(h) -> None:
    """Вопрос о файле `FP` открыт."""
    _inspected(h)
    await _file(h)
    assert RESTORE.pack() in _card.datas(h.shown)


# ── приём ────────────────────────────────────────────────────────────────────
async def test_a_copy_becomes_the_question_over_the_backups_in_a_new_menu(sockdir):
    async with stand(sockdir) as h:
        seen = _inspected(h)
        mine = await _file(h)
        assert seen == [(BLOB, NAME)]
        assert h.s.tg.downloads == [(PATH, 10)], "скачивание — не дольше предела наружу"
        question = _sent(h, "sendRichMessage")[-1].rich_message.html
        assert "<hr>" in question and question.index("<hr>") < question.index(RESTORE.pack())
        assert _card.datas(question)[-2:] == [RESTORE.pack(), DROP.pack()] and 'style="danger"' in question
        assert MID in _deleted(h) and mine not in _deleted(h), "прежнее меню уходит, шифрованный файл остаётся"


@pytest.mark.parametrize("name,inspected", [("photos.tgz", False), ("backup.zip", False), ("", False),
                                            ("awg-bot-backup-main.tgz", True), ("copy.tgz.enc", True)])
async def test_a_name_unlike_a_copy_is_refused_without_a_download(sockdir, name, inspected):
    async with stand(sockdir) as h:
        seen = _inspected(h)
        mine = await _file(h, name)
        assert bool(seen) is inspected and bool(h.s.tg.downloads) is inspected
        if not inspected:
            assert plan_words.INSPECT_WHY["not_backup"] in _said(h) and mine not in _deleted(h)


async def test_a_file_over_the_limit_is_not_downloaded(sockdir):
    async with stand(sockdir) as h:
        seen = _inspected(h)
        mine = await _file(h, size=COPY_IN_MAX + 1)
        assert seen == [] and h.s.tg.downloads == [] and h.s.tg.names().count("getFile") == 0
        assert words.NOT_TAKEN in _said(h) and f"{plan_words.COPY_IN_MB} " in _said(h) and mine not in _deleted(h)


async def test_a_download_that_failed_is_said_and_nothing_is_inspected(sockdir):
    async with stand(sockdir) as h:
        seen = _inspected(h)
        h.s.tg.file(PATH, net(connect=False))
        doc = {"file_id": "f1", "file_unique_id": "uf1", "file_name": NAME, "file_size": 10}
        h.s.tg.on("getFile", ok({"file_id": "f1", "file_unique_id": "uf1", "file_size": 10, "file_path": PATH}))
        await h.dp.feed_update(h.s.bot, h.s.says(UID, None, extra={"document": doc}))
        assert seen == [] and words.NOT_FETCHED in _said(h)


@pytest.mark.parametrize("code,data,gone", [("open", {}, True), ("wrong_phrase", {}, False), ("not_backup", {}, False),
                                            ("newer", {"version": "<b>5.1.0</b>", "installed": "5.0.0"}, False),
                                            ("too_big", {}, False)])
async def test_only_an_open_archive_leaves_the_chat_on_a_refusal(sockdir, code, data, gone):
    async with stand(sockdir) as h:
        h.modules["backups"].reset("inspect").refuse("inspect", "failed", {"why": code, **data})
        mine = await _file(h)
        said = _said(h)
        assert words.NOT_TAKEN in said and (mine in _deleted(h)) is gone and MID not in _deleted(h)
        if data:
            assert "&lt;b&gt;5.1.0&lt;/b&gt;" in said and "<b>5.1.0" not in said
        assert _sent(h, "sendRichMessage") == [], "вопроса нет"


async def test_a_refusal_without_words_goes_to_the_entry(sockdir):
    async with stand(sockdir) as h:
        h.modules["backups"].reset("inspect").refuse("inspect", "unavailable", {"via": "core", "code": "unavailable"})
        await _file(h)
        assert _said(h) == errors.line("host") and _sent(h, "sendRichMessage") == []


async def test_a_file_sent_into_an_open_input_is_that_input(sockdir):
    async with stand(sockdir) as h:
        seen = _inspected(h)
        await h.press(SetCB(sec="backup", act="edit", key=DAY.key))
        await _file(h)
        assert seen == [] and await h.waiting() and "⚠️" in h.shown


async def test_without_the_section_the_question_comes_alone(sockdir):
    async with stand(sockdir) as h:
        _inspected(h)
        h.modules["backups"].reset("state").refuse("state", "unavailable", {"via": "core", "code": "unavailable"})
        await _file(h)
        question = _sent(h, "sendRichMessage")[-1].rich_message.html
        assert "<hr>" not in question and RESTORE.pack() in _card.datas(question)


async def test_the_plan_escapes_names_doors_only_live_gateways_and_folds_a_long_list(sockdir):
    cases = ["same", "removed", "added", "rekeyed", "device"]
    slots = [SlotPlan(slot=n, case=cases[n % 5], name=f"<b>gw{n}</b>") for n in range(1, 16)]  # type: ignore[arg-type]
    async with stand(sockdir) as h:
        _inspected(h, replace(GOT, plan=replace(PLAN, slots=slots, host_copy="a&b.example.org", host_cur="b.example.org")))
        await _file(h)
        question = h.shown
        assert "&lt;b&gt;gw1&lt;/b&gt;" in question and "<b>gw1" not in question and "a&amp;b.example.org" in question
        doors = [d for d in _card.datas(question) if d.startswith("gws:card:")]
        assert doors == [f"gws:card:{s.slot}:" for s in slots if s.case != "removed"]
        layer = question.split("<hr>")[1]
        assert layer.count("<blockquote expandable>") == 1 and "gws:card:2:" not in layer.split("<blockquote")[0]


async def test_a_new_file_replaces_the_question(sockdir):
    async with stand(sockdir) as h:
        await _asked(h)
        _inspected(h, replace(GOT, fp=Fingerprint(OTHER)))
        await _file(h, fid="f2")
        await h.press(RESTORE, mid=QUESTION)
        assert h.answers[-1] == (words.OLD_BUTTON, True) and h.modules["backups"].calls_of("restore_ready") == []
        assert SetCB(sec="backup", act="do", key="restore", val=OTHER).pack() in _card.datas(h.shown)


# ── восстановить ─────────────────────────────────────────────────────────────
async def test_restore_shows_the_launch_first_and_then_launches_once(sockdir):
    async with stand(sockdir) as h:
        await _asked(h)
        _ready(h)
        shown: list[str] = []
        h.modules["backups"].reset("restore").answer_with("restore", lambda fp: shown.append(_card.bodies(h.s)[-1])
                                                          or "awg-bot-restore-1")
        await h.press(RESTORE, mid=QUESTION)
        assert [c["fp"] for c in h.modules["backups"].calls_of("restore_ready")] == [FP]
        assert [c["fp"] for c in h.modules["backups"].calls_of("restore")] == [FP]
        assert shown == [words.LAUNCHING] and h.shown == words.LAUNCHING
        await h.press(RESTORE, mid=QUESTION)
        assert len(h.modules["backups"].calls_of("restore")) == 1 and h.answers[-1] == (chat.STALE_MENU, False)


@pytest.mark.parametrize("refusal", [("timeout", {}), ("unavailable", {"why": "closed"}), ("failed", {"why": "interrupted"})])
async def test_no_answer_from_the_launch_is_success_not_a_refusal(sockdir, refusal):
    async with stand(sockdir) as h:
        await _asked(h)
        _ready(h)
        h.modules["backups"].reset("restore").refuse("restore", *refusal)
        await h.press(RESTORE, mid=QUESTION)
        assert h.shown == words.LAUNCHING and "⚠️" not in "".join(_card.bodies(h.s)[-1:])


async def test_two_taps_launch_once(sockdir):
    gate = threading.Event()
    async with stand(sockdir) as h:
        await _asked(h)
        backups = h.modules["backups"]
        backups.reset("restore_ready").answer_with("restore_ready", lambda fp: gate.wait(10) and READY)
        backups.reset("restore").answer("restore", "awg-bot-restore-1")
        first = asyncio.create_task(h.press(RESTORE, mid=QUESTION))
        await until(lambda: len(backups.calls_of("restore_ready")) == 1)
        await h.press(RESTORE, mid=QUESTION)
        gate.set()
        await first
        assert len(backups.calls_of("restore_ready")) == 1 and len(backups.calls_of("restore")) == 1


@pytest.mark.parametrize("ready,said", [(RestoreReady(running=True, file=True, busy=False), words.RUNNING),
                                        (RestoreReady(running=False, file=True, busy=True), words.NOT_STARTED)])
async def test_running_or_a_busy_host_keeps_the_question_for_the_same_tap(sockdir, ready, said):
    async with stand(sockdir) as h:
        await _asked(h)
        _ready(h, ready)
        await h.press(RESTORE, mid=QUESTION)
        assert said in h.answers[-1][0] and h.answers[-1][1] and h.modules["backups"].calls_of("restore") == []
        _ready(h)
        h.modules["backups"].reset("restore").answer("restore", "awg-bot-restore-1")
        await h.press(RESTORE, mid=QUESTION)
        assert len(h.modules["backups"].calls_of("restore")) == 1


async def test_a_file_gone_is_said_and_the_question_closes(sockdir):
    async with stand(sockdir) as h:
        await _asked(h)
        _ready(h, RestoreReady(running=False, file=False, busy=False))
        await h.press(RESTORE, mid=QUESTION)
        assert h.answers[-1] == (words.GONE, True) and h.modules["backups"].calls_of("restore") == []
        assert "<hr>" not in h.shown and RESTORE.pack() not in _card.datas(h.shown)


async def test_a_refused_readiness_keeps_the_question(sockdir):
    async with stand(sockdir) as h:
        await _asked(h)
        h.modules["backups"].reset("restore_ready").refuse("restore_ready", "unavailable", {"via": "core", "code": "unavailable"})
        await h.press(RESTORE, mid=QUESTION)
        assert h.answers[-1] == (errors.toast("host"), True)
        _ready(h)
        h.modules["backups"].reset("restore").answer("restore", "awg-bot-restore-1")
        await h.press(RESTORE, mid=QUESTION)
        assert len(h.modules["backups"].calls_of("restore")) == 1


@pytest.mark.parametrize("refusal,said", [
    (("failed", {"why": "no_file"}), plan_words.inspect_why("no_file")),
    (("busy", {"why": "update"}), words.NOT_STARTED),
    (("busy", {"why": "running"}), plan_words.inspect_why("running")),
    (("failed", {"why": "launch", "host": {"code": "timeout"}}), plan_words.UNKNOWN_LAUNCH_CHAT),
    (("failed", {"why": "launch", "host": {"op": "update.restore", "code": "failed", "why": "<x>"}}), "<x>"),
])
async def test_a_refused_launch_is_said_on_the_section(sockdir, refusal, said):
    async with stand(sockdir) as h:
        await _asked(h)
        _ready(h)
        h.modules["backups"].reset("restore").refuse("restore", *refusal)
        await h.press(RESTORE, mid=QUESTION)
        toast, alert = h.answers[-1]
        assert said[1:] in toast and alert and plan_words.UNKNOWN_LAUNCH not in toast
        assert h.shown != words.LAUNCHING and SetCB(sec="backup", act="do", key="now").pack() in _card.datas(h.shown)


async def test_an_old_button_is_its_own_toast_and_restores_nothing(sockdir):
    async with stand(sockdir) as h:
        await _asked(h)
        await h.press(SetCB(sec="backup", act="do", key="restore", val=OTHER), mid=QUESTION)
        await h.press(SetCB(sec="backup", act="do", key="restore_drop", val=OTHER), mid=QUESTION)
        assert h.answers[-2:] == [(words.OLD_BUTTON, True)] * 2
        assert h.modules["backups"].calls_of("restore_ready") == [] and h.modules["backups"].calls_of("restore_drop") == []


# ── отмена ───────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("refused", [False, True])
async def test_cancel_drops_the_file_and_closes_the_question_even_when_refused(sockdir, refused):
    async with stand(sockdir) as h:
        await _asked(h)
        backups = h.modules["backups"].reset("restore_drop")
        if refused:
            backups.refuse("restore_drop", "unavailable", {"via": "core", "code": "unavailable"})
        else:
            backups.answer("restore_drop")
        await h.press(DROP, mid=QUESTION)
        assert [c["fp"] for c in backups.calls_of("restore_drop")] == [FP]
        assert "<hr>" not in h.shown and RESTORE.pack() not in _card.datas(h.shown)
        await h.press(RESTORE, mid=QUESTION)
        assert h.answers[-1] == (chat.STALE_MENU, False) and backups.calls_of("restore_ready") == []
