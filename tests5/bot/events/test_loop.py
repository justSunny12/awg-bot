"""Цикл очереди событий: одно сообщение на адрес, подтверждение после факта, исход строки по исходам адресов,
актор каждого вызова, звук, сводка, файлы копии, пауза, живые сообщения, окна итогов, порядок; бот не решает о
предмете."""
from __future__ import annotations

import logging
import os
import tempfile
from typing import Any

import pytest

from awgbot.agent.notify.eventq.model import Digest, Group
from awgbot.bot import live
from awgbot.bot.events import snaps
from awgbot.bot.tg import send as tg_send
from awgbot.proto.eventq import To
from tests5.bot._agent import sockdir, until  # noqa: F401 — фикстура
from tests5.bot.events._queue import Rig, admin, binding, line, per_chat, sent_ok
from tests5.kit.tg import Tg, forbidden, net, ok, retry, too_large

SERVICE = {"notify.eventq.wait", "notify.eventq.waiting", "notify.eventq.ack", "identity.get", "identity.admin"}


def _tg(reply: Any = None) -> Tg:
    return Tg().on("sendMessage", reply or sent_ok()).on("editMessageText", sent_ok(900)) \
        .on("sendDocument", sent_ok(500)).on("editMessageReplyMarkup", ok(True))


async def test_each_address_gets_one_message_and_the_ack_follows_the_send(sockdir, tmp_path):
    seen: list[int] = []
    rig = Rig(sockdir, tmp_path)
    base = sent_ok()

    async def noting(tg: Tg, bot: Any, method: Any) -> Any:
        seen.append(len(rig.queue.acks))
        return await base(tg, bot, method)
    rig.tg = _tg(noting)
    rig.identity.answer("admin", admin(77, 78))
    async with rig as r:
        r.queue.put(line(1))
        r.start()
        await until(lambda: r.queue.acks)
        assert sorted(int(m.chat_id) for m in r.sends()) == [77, 78]
        assert seen == [0, 0], "подтверждение — только после отправки"
        assert r.queue.acks == [((1,), "delivered")]


@pytest.mark.parametrize("replies, outcome", [
    ({77: forbidden(), 78: sent_ok()}, "delivered"),
    ({77: forbidden(), 78: forbidden()}, "failed_other"),
    ({77: forbidden(), 78: net(connect=True)}, "failed_network"),
])
async def test_the_row_outcome_follows_its_addresses(sockdir, tmp_path, replies, outcome):
    rig = Rig(sockdir, tmp_path, _tg(per_chat(replies, sent_ok())))
    rig.identity.answer("admin", admin(77, 78))
    async with rig as r:
        r.queue.put(line(1))
        r.start()
        await until(lambda: r.queue.acks)
        assert r.queue.acks[0] == ((1,), outcome)
        assert sorted(int(m.chat_id) for m in r.sends()[:2]) == [77, 78], "отказ одному чату не срывает другой"


@pytest.mark.parametrize("who", [None, "cli"])
async def test_an_addressee_without_a_telegram_binding_is_failed_other_without_sending(sockdir, tmp_path, who):
    rig = Rig(sockdir, tmp_path)
    found = admin()
    found.bindings.append(binding(77, provider="cli"))
    rig.identity.answer("admin", None if who is None else found)
    async with rig as r:
        r.queue.put(line(1))
        r.start()
        await until(lambda: r.queue.acks)
        assert r.queue.acks == [((1,), "failed_other")] and r.sends() == []


async def test_service_calls_go_by_the_adapter_and_the_backup_files_by_the_addressee(sockdir, tmp_path):
    rig = Rig(sockdir, tmp_path)
    rig.identity.answer("admin", admin(77, 78))
    rig.backups.refuse("open", "denied")
    async with rig as r:
        r.queue.put(line(1, kind="evt_backup_done", fields=_backup()))
        r.start()
        await until(lambda: r.queue.acks)
        for op, actor in r.agent.actors:
            if op in SERVICE:
                assert actor == "adapter:telegram", op
        assert sorted(r.by("backups.open")) == ["telegram:77", "telegram:78"]
        assert r.queue.acks == [((1,), "failed_other")] and r.tg.sent == [], "denied у всех — ни одной отправки"


async def test_denied_for_one_address_still_delivers_to_the_other(sockdir, tmp_path):
    rig = Rig(sockdir, tmp_path)
    rig.identity.answer("admin", admin(77, 78))
    fd = _file(b"DUMMY")

    def opening(name: str) -> int:
        if opening.calls == 0:                                  # type: ignore[attr-defined]
            opening.calls = 1                                   # type: ignore[attr-defined]
            from awgbot.proto.errors import ApiError
            raise ApiError("denied", {})
        return os.dup(fd)
    opening.calls = 0                                           # type: ignore[attr-defined]
    rig.backups.answer_with("open", opening)
    async with rig as r:
        r.queue.put(line(1, kind="evt_backup_done", fields=_backup()))
        r.start()
        await until(lambda: r.queue.acks)
        assert r.queue.acks == [((1,), "delivered")]
        assert len(r.sends("sendDocument")) == 1 and r.sends() == []
    os.close(fd)


def _backup(**over: Any) -> dict[str, Any]:
    from tests5.bot.events._kit import sample_fields
    out = sample_fields("evt_backup_done", "")
    out.update({"names": ["awg-backup.tar"], "mailed": False}, **over)
    return out


def _file(data: bytes) -> int:
    f = tempfile.TemporaryFile()
    f.write(data)
    f.flush()
    fd = os.dup(f.fileno())
    f.close()
    return fd


async def test_backup_files_go_as_documents_and_mailed_ones_as_text(sockdir, tmp_path):
    rig = Rig(sockdir, tmp_path)
    fd = _file(b"DUMMY")
    rig.backups.answer_with("open", lambda name: os.dup(fd))
    async with rig as r:
        r.queue.put(line(1, kind="evt_backup_done", fields=_backup()),
                    line(2, kind="evt_backup_done", fields=_backup(mailed=True)))
        r.start()
        await until(lambda: len(r.queue.acks) == 2)
        docs = r.sends("sendDocument")
        assert len(docs) == 1 and docs[0].caption and docs[0].document.filename == "awg-backup.tar"
        assert len(r.sends()) == 1, "ушедшая письмом — текстом, без файлов"
        assert r.queue.outcomes() == {1: ["delivered"], 2: ["delivered"]}
    os.close(fd)


async def test_a_file_telegram_does_not_take_is_failed_other(sockdir, tmp_path):
    rig = Rig(sockdir, tmp_path, _tg().reset("sendDocument").on("sendDocument", too_large()))
    fd = _file(b"DUMMY")
    rig.backups.answer_with("open", lambda name: os.dup(fd))
    async with rig as r:
        r.queue.put(line(1, kind="evt_backup_done", fields=_backup()))
        r.start()
        await until(lambda: r.queue.acks)
        assert r.queue.acks == [((1,), "failed_other")]
    os.close(fd)


async def test_files_that_did_not_open_are_failed_other(sockdir, tmp_path):
    rig = Rig(sockdir, tmp_path)
    rig.backups.refuse("open", "failed", {"why": "gone"})
    async with rig as r:
        r.queue.put(line(1, kind="evt_backup_done", fields=_backup()))
        r.start()
        await until(lambda: r.queue.acks)
        assert r.queue.acks == [((1,), "failed_other")] and r.tg.sent == []


async def test_quiet_is_the_sound_of_the_row_and_of_the_digest(sockdir, tmp_path):
    async with Rig(sockdir, tmp_path) as r:
        r.queue.put(line(1, quiet=True), line(2, quiet=False))
        r.queue.digest(Digest(to=To(role="admin"), groups=(Group(name="service", count=3),), seqs=(5, 6, 7),
                              quiet=True))
        r.start()
        await until(lambda: len(r.queue.acks) == 3)
        assert [m.disable_notification for m in r.sends()] == [True, False, True]
        assert ((5, 6, 7), "delivered") in r.queue.acks, "сводка — одним подтверждением всех строк"
        assert len(r.sends()) == 3, "сводка — одно сообщение"


async def test_telegram_down_pauses_the_loop_instead_of_spinning(sockdir, tmp_path):
    async with Rig(sockdir, tmp_path, _tg(net(connect=True))) as r:
        r.queue.put(line(1))
        r.start()
        await until(lambda: len(r.queue.acks) >= 3)
        span = r.clock.now
        assert all(o == "failed_network" for _, o in r.queue.acks)
        assert len(r.queue.waits) <= len(r.queue.acks) + 2
        assert span >= 5.0 * (len(r.queue.acks) - 1), "между кругами — пауза не короче отступа сети"


async def test_a_long_429_pauses_at_least_retry_after(sockdir, tmp_path):
    async with Rig(sockdir, tmp_path, _tg(retry(120))) as r:
        r.queue.put(line(1))
        r.start()
        await until(lambda: len(r.queue.acks) >= 2)
        assert r.queue.acks[0] == ((1,), "failed_network")
        assert r.clock.now >= 120


async def test_a_live_row_edits_its_message_instead_of_a_new_one(sockdir, tmp_path):
    async with Rig(sockdir, tmp_path) as r:
        r.queue.put(line(1, live="fleet:9", quiet=True), line(2, live="fleet:9"))
        r.start()
        await until(lambda: len(r.queue.acks) == 2)
        assert len(r.sends()) == 1 and len(r.sends("editMessageText")) == 1
        assert r.sends()[0].disable_notification is True, "звук первого сообщения ключа — признак строки"
        assert r.sends("editMessageText")[0].message_id == 100, "правится сообщение первой строки"


async def test_two_admins_and_the_join_pressed_in_the_second(sockdir, tmp_path):
    rig = Rig(sockdir, tmp_path)
    rig.identity.answer("admin", admin(77, 78))
    async with rig as r:
        live.expect(r.db, 78, 4444, "tkey")
        r.queue.put(line(1, live="tkey:3:1"))
        r.start()
        await until(lambda: r.queue.acks)
        edits = r.sends("editMessageText")
        assert [(int(m.chat_id), m.message_id) for m in edits] == [(78, 4444)], "ждущее сообщение второго чата"
        assert [int(m.chat_id) for m in r.sends()] == [77], "первому — новым сообщением"
        assert r.queue.acks == [((1,), "delivered")]


async def test_report_windows_follow_the_actions_of_the_delivered_row(sockdir, tmp_path, monkeypatch):
    calls: list[tuple[int, int | None, str]] = []

    async def spy(bot: Any, db: Any, chat: int, message: int | None, *, at: str, pace: Any,
                  remember: bool = True) -> None:
        calls.append((chat, message, at))
    monkeypatch.setattr(live, "reports", spy)
    async with Rig(sockdir, tmp_path) as r:
        r.queue.put(line(1, actions=("open:menu",)), line(2, actions=("do:update",),
                                                          kind="evt_softwareUpdate_available"))
        r.start()
        await until(lambda: len(r.queue.acks) == 2)
        first = r.sends()[0]
        assert calls[0][0] == 77 and calls[0][1] is not None and calls[0][1] >= 100
        assert calls[1][:2] == (77, None)
        assert int(first.chat_id) == 77


async def test_an_unknown_error_is_logged_by_class_only(sockdir, tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="awgbot.bot.events")

    async def broken(*a: Any, **kw: Any) -> Any:
        raise ValueError("input_value=DUMMY-secret")
    monkeypatch.setattr(tg_send, "send", broken)
    async with Rig(sockdir, tmp_path) as r:
        r.queue.put(line(1))
        r.start()
        await until(lambda: r.queue.acks)
        assert "ValueError" in caplog.text and "DUMMY" not in caplog.text
        assert r.queue.acks == [((1,), "failed_other")], "сбой кода — исход «прочее», строка не держит чат"


async def test_the_lost_rows_tail_links_the_snapshot(sockdir, tmp_path, monkeypatch):
    made: list[str] = []
    real = snaps.lost_rows

    def spy(*a: Any, **kw: Any) -> str:
        made.append(real(*a, **kw))
        return made[-1]
    monkeypatch.setattr(snaps, "lost_rows", spy)
    from tests5.bot.events._kit import sample_fields
    fields = sample_fields("evt_backup_restore_done", "")
    fields.update(lost_devices=[f"d{i}" for i in range(8)], lost_profiles=[], lost_addresses=[])
    async with Rig(sockdir, tmp_path) as r:
        r.queue.put(line(1, kind="evt_backup_restore_done", fields=fields))
        r.start()
        await until(lambda: r.queue.acks)
        assert made and made[0]
        param = made[0].split("start=")[1]
        assert param in r.sends()[0].text


async def test_rows_of_one_chat_go_by_seq_one_per_second_and_chats_in_parallel(sockdir, tmp_path):
    rig = Rig(sockdir, tmp_path)
    at: list[tuple[int, float]] = []
    base = sent_ok()

    async def timed(tg: Tg, bot: Any, method: Any) -> Any:
        at.append((int(method.chat_id), rig.clock.now))
        return await base(tg, bot, method)
    rig.tg = _tg(timed)
    rig.identity.answer("get", admin(78, n=2))
    async with rig as r:
        r.queue.put(line(1), line(2), line(3, participant=2), line(4, participant=2))
        r.start()
        await until(lambda: len(r.queue.acks) == 4)
        texts = [(int(m.chat_id)) for m in r.sends()]
        assert texts.count(77) == 2 and texts.count(78) == 2
        one = [t for c, t in at if c == 77]
        assert one[1] - one[0] >= 1.0, "в одном чате — не чаще раза в секунду"
        assert [t for c, t in at if c == 78][0] < one[1], "второй чат не ждёт первого"
        assert [s for s, _ in r.queue.acks] == [(1,), (2,), (3,), (4,)]


async def test_the_bot_decides_nothing_about_the_subject(sockdir, tmp_path):
    async with Rig(sockdir, tmp_path) as r:
        r.queue.put(line(1, kind="evt_whatever_unknown", fields={"x": 1}), line(2, quiet=True))
        r.start()
        await until(lambda: len(r.queue.acks) == 2)
        assert len(r.sends()) == 2, "строки по виду не отбрасываются"
        ops = {op for op, _ in r.agent.actors}
        assert ops <= SERVICE, "ни настроек, ни писем — только очередь и адреса"



@pytest.mark.parametrize("kind, variant, key", [("evt_gateway_join_progress", "closed", "tkey:1:1"),
                                                ("evt_gateway_join_failed", "expired", "tkey:1:1"),
                                                ("evt_regionalRouting_provision", "done", "provision")])
async def test_what_moves_the_gateways_tab_without_a_press_is_looked_at_before_it_is_said(sockdir, tmp_path, kind, variant, key):
    """Недоведённый новый слот агент снимает сам, развёртывание кончается через минуты после нажатия: вкладка ждала бы
    следующего привета. Сверка — до показа: ссылка из итога развёртывания открывает экран уже с вкладкой."""
    async with Rig(sockdir, tmp_path) as r:
        r.queue.put(line(1, live=key, kind=kind, variant=variant))
        r.start()
        await until(lambda: len(r.queue.acks) == 1)
        assert r.relooked == [0]


async def test_other_events_do_not_ask_about_the_gateways_tab(sockdir, tmp_path):
    async with Rig(sockdir, tmp_path) as r:
        r.queue.put(line(1))
        r.start()
        await until(lambda: len(r.queue.acks) == 1)
        assert r.relooked == []


async def test_a_row_behind_the_one_the_network_refused_is_named_once(sockdir, tmp_path):
    """Срочной строке агент пишет письмо по этому слову: за головной строкой чата она ждала бы его 15 минут."""
    async with Rig(sockdir, tmp_path, _tg(net(connect=True))) as r:
        r.queue.put(line(1), line(2))
        r.start()
        await until(lambda: len([a for a in r.queue.acks if a[0] == (1,)]) >= 3)
        assert [a for a in r.queue.acks if a[0] == (2,)] == [((2,), "failed_network")]
        assert r.queue.acks.index(((2,), "failed_network")) == 1, "второй строке отказ назван не в первом круге"


async def test_a_pause_of_429_is_not_an_absent_network_for_the_rest(sockdir, tmp_path):
    async with Rig(sockdir, tmp_path, _tg(retry(120))) as r:
        r.queue.put(line(1), line(2))
        r.start()
        await until(lambda: len(r.queue.acks) >= 2)
        assert not [a for a in r.queue.acks if a[0] == (2,)]
