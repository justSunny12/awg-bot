"""Чтения для показа: содержимое — от имени адресата, адресное — от имени адаптера; `denied` адресата — адресу
не показывать; нет участника или привязки — метка текстом; агент не ответил — исключение наверх."""
from __future__ import annotations

import asyncio
import dataclasses
import os
from datetime import timezone
from pathlib import Path

import pytest

from awgbot.agent.backups import api as backups_api
from awgbot.agent.channels.telegram.model import AdapterInfo
from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import Binding, Participant
from awgbot.agent.notify.eventq.model import Digest, Group
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Slot
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Person
from awgbot.bot import copies
from awgbot.bot.agent import Link
from awgbot.bot.api import UiPort
from awgbot.bot.store import open_store
from awgbot.bot.events import compose, reads
from awgbot.proto.errors import RemoteError
from awgbot.proto.eventq import To
from awgbot.render import words
from awgbot.render.events import ref
from awgbot.bot.events.reads import Extras
from tests5.bot._agent import Agent, sockdir  # noqa: F401 — фикстура
from tests5.bot.events._kit import AT, event
from tests5.kit.tg import Tg

INFO = AdapterInfo(provider="telegram", bot_id=4242, username="alpha_bot", name="Alpha", ok=True)
CHAT = 77
ME = f"telegram:{CHAT}"
ADAPTER = "adapter:telegram"


def _binding(handle: str = "", subject: str = "4242") -> Binding:
    return Binding(provider="telegram", subject=subject, label="", handle=handle, seen_at=None, seen_by=None,
                   created_at=AT)


def _who(n: int, chat: Binding | None) -> Participant:
    return Participant(id=n, name="", roles=[], bindings=[chat] if chat else [], chat=chat)


def _person(profile: int, participant: int | None) -> Person:
    return Person(profile=profile, name="P", participant=participant, label="", reachable=True, admin=False,
                  service=False)


def _narrow(api: type, *names: str) -> type:
    """Договор, суженный до нужных операций: подставной агент не обязан передавать по проводу операции
    модуля, которых бот не зовёт."""
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


class Rig:
    def __init__(self, path: str) -> None:
        self.agent = Agent(path)
        self.channel = self.agent.module("gw.channel", _narrow(channel_api.Api, "server"))
        self.users = self.agent.module("users", _narrow(users_api.Api, "person"))
        self.identity = self.agent.module("identity", _narrow(identity_api.Api, "get"))
        self.backups = self.agent.module("backups", _narrow(backups_api.Api, "open"))
        self.slots = self.agent.module("slots", _narrow(slots_api.Api, "get"))
        self.path = path
        self.link: Link | None = None

    async def __aenter__(self) -> "Rig":
        await self.agent.start()
        port = UiPort(asyncio.get_running_loop(), db=open_store(Path(self.path).parent / "ui"), bot=INFO.bot_id,
                    sessions=lambda: Tg())
        port.named(INFO)
        self.link = Link(port, path=self.path, pause=(0.01, 0.05))
        await self.link.start()
        return self

    async def __aexit__(self, *exc: object) -> None:
        assert self.link is not None
        await self.link.close()
        await self.agent.stop()

    def by(self, op: str) -> list[str | None]:
        return [a for o, a in self.agent.actors if o == op]


@pytest.fixture
def rig(sockdir):
    return Rig(os.path.join(sockdir, "agent.sock"))


async def test_people_are_read_on_behalf_of_the_adapter_by_handle_or_by_number(rig):
    rig.users.answer_with("person", lambda profile: _person(profile, 7 if profile == 12 else 8))
    rig.identity.answer_with("get", lambda participant: _who(participant, _binding("holder_h") if participant == 7
                                                             else _binding("", "4242")))
    async with rig:
        got = await reads.extras(rig.link, event("evt_backup_restore_done"),
                                 ref("profile_tg", 12, "a") + ref("participant_tg", 8, "b"), CHAT)
    assert isinstance(got, reads.Extras)
    assert got.links == {("profile_tg", 12): "https://t.me/holder_h", ("participant_tg", 8): "tg://user?id=4242"}
    assert set(rig.by("users.person")) == {ADAPTER} and set(rig.by("identity.get")) == {ADAPTER}


async def test_no_participant_or_no_binding_leaves_the_mark_as_text(rig):
    rig.users.answer_with("person", lambda profile: _person(profile, None if profile == 1 else 9))
    rig.identity.answer("get", _who(9, None))
    async with rig:
        got = await reads.extras(rig.link, event("evt_backup_restore_done"),
                                 ref("profile_tg", 1, "a") + ref("profile_tg", 2, "b"), CHAT)
    assert isinstance(got, reads.Extras) and got.links == {}


async def test_denied_on_behalf_of_the_addressee_hides_the_event(rig):
    rig.backups.refuse("open", "denied", {"why": "role"})
    marked = ""
    row = event("evt_backup_done", fields={"names": ["a.tar"], "mailed": False})
    async with rig:
        got = await reads.extras(rig.link, row, marked, CHAT, {"names": ["a.tar"], "mailed": False})
    assert isinstance(got, reads.Denied)
    assert rig.by("backups.open") == [ME]


async def test_mailed_backup_files_are_not_opened(rig):
    fields = {"names": ["a.tar"], "mailed": True}
    async with rig:
        got = await reads.extras(rig.link, event("evt_backup_done", fields=fields), "", CHAT, fields)
    assert isinstance(got, reads.Extras) and got.files == () and rig.by("backups.open") == []


async def test_a_missing_backup_file_is_lost_not_denied(rig):
    rig.backups.refuse("open", "failed", {"why": "no_file"})
    fields = {"names": ["a.tar"], "mailed": False}
    async with rig:
        got = await reads.extras(rig.link, event("evt_backup_done"), "", CHAT, fields)
    assert isinstance(got, reads.Extras) and got.lost and got.files == ()


async def test_no_content_read_goes_on_behalf_of_the_adapter_and_no_settings_are_read(rig, tmp_path):
    rig.users.answer("person", _person(3, 7))
    rig.identity.answer("get", _who(7, _binding("h_one")))
    rig.backups.answer_with("open", _opener(tmp_path))
    fields = {"names": ["a.tar"], "mailed": False}
    async with rig:
        got = await reads.extras(rig.link, event("evt_backup_done"),
                                 ref("profile_tg", 3, "p") + ref("slot", 1, "x"), CHAT, fields)
    assert isinstance(got, Extras) and len(got.files) == 1
    os.close(got.files[0])
    assert rig.by("backups.open") == [ME]
    assert not any(o.startswith("settings.") for o, _a in rig.agent.actors)


async def test_a_silent_agent_raises(rig):
    rig.users.refuse("person", "unavailable", {"why": "closing"})
    async with rig:
        with pytest.raises(RemoteError):
            await reads.extras(rig.link, event("evt_backup_restore_done"), ref("profile_tg", 2, "g"), CHAT)


@pytest.fixture
def closed(monkeypatch):
    seen: list[int] = []
    real = copies.close

    def spy(fds):
        seen.extend(fds)
        real(fds)
    monkeypatch.setattr(copies, "close", spy)
    return seen


def _opener(tmp_path):
    path = tmp_path / "copy.tar"
    path.write_bytes(b"DUMMY")
    return lambda name: os.open(path, os.O_RDONLY)


def _gone(fd: int) -> bool:
    try:
        os.fstat(fd)
    except OSError:
        return True
    return False


@pytest.mark.parametrize("second", ["failed", "denied"])
async def test_opened_files_are_closed_when_the_next_one_is_refused(rig, closed, tmp_path, second):
    rig.backups.answer_with("open", _opener(tmp_path))
    rig.backups.refuse("open", second, {"why": "no_file"})
    fields = {"names": ["a.tar", "b.tar"], "mailed": False}
    async with rig:
        got = await reads.extras(rig.link, event("evt_backup_done"), "", CHAT, fields)
    assert (got.lost if second == "failed" else isinstance(got, reads.Denied))
    assert len(closed) == 1 and _gone(closed[0])


async def test_opened_files_are_closed_when_the_people_reads_fail(rig, closed, tmp_path):
    rig.backups.answer_with("open", _opener(tmp_path))
    rig.users.refuse("person", "unavailable", {"why": "closing"})
    fields = {"names": ["a.tar"], "mailed": False}
    async with rig:
        with pytest.raises(RemoteError):
            await reads.extras(rig.link, event("evt_backup_done"), ref("profile_tg", 3, "p"), CHAT, fields)
    assert len(closed) == 1 and _gone(closed[0])


async def test_opened_files_go_up_open_when_everything_was_read(rig, closed, tmp_path):
    rig.backups.answer_with("open", _opener(tmp_path))
    fields = {"names": ["a.tar"], "mailed": False}
    async with rig:
        got = await reads.extras(rig.link, event("evt_backup_done"), "", CHAT, fields)
    assert isinstance(got, Extras) and len(got.files) == 1 and closed == [] and not _gone(got.files[0])
    os.close(got.files[0])


# ── какой шлюз сказал ────────────────────────────────────────────────────────
def _slot(created: str = "2026-01-01T00:00:00+05:00") -> Slot:
    return Slot(id=4, device=9, name="A<b", label="L&b", link="gw-s2", lan_mode=False, lan_subnets=[], replacing=False,
                usable=True, created_at=created)


def _said(slot: int | None = 4):
    return dataclasses.replace(event("evt_gateway_plumbing_broken"), slot=slot)


async def _text(rig, row) -> str:
    async with rig:
        got = await reads.extras(rig.link, row, "", CHAT)
    assert isinstance(got, Extras)
    note = compose.note(row, tz=timezone.utc, href=compose.screen_href("alpha_bot"), extras=got)
    assert isinstance(note, compose.Note)
    return note.text


async def test_an_event_of_a_gateway_starts_with_its_name_leading_to_its_card(rig):
    rig.slots.answer("get", _slot())
    head = (await _text(rig, _said())).split("\n", 1)[0]
    assert "start=gw-4-n" in head and "A&lt;b" in head and "L&amp;b" in head
    assert rig.by("slots.get") == [ME]


async def test_an_event_of_the_server_itself_has_no_such_line_and_no_read(rig):
    plain = compose.note(_said(None), tz=timezone.utc, href=compose.screen_href("alpha_bot"), extras=Extras())
    assert await _text(rig, _said(None)) == plain.text and rig.by("slots.get") == []


@pytest.mark.parametrize("refusal, gone", [("failed", True), ("denied", False), ("internal", False)])
async def test_a_gateway_without_a_name_is_told_by_its_number_and_the_event_still_goes(rig, refusal, gone):
    rig.slots.refuse("get", refusal, {"why": "no_slot"})
    assert (await _text(rig, _said())).startswith(words.said_by(4, gone=gone))


async def test_a_slot_made_after_the_event_does_not_lend_its_name(rig):
    # номер достался другому шлюзу: сказал это не он
    rig.slots.answer("get", _slot("2030-01-01T00:00:00+05:00"))
    text = await _text(rig, _said())
    assert "A&lt;b" not in text and text.startswith(words.said_by(4))


async def test_the_digest_of_a_gateway_names_it_too(rig):
    rig.slots.answer("get", _slot())
    d = Digest(to=To(role="admin"), groups=(Group("health", 3),), seqs=(1, 2, 3), slot=4)
    async with rig:
        line = await reads.source(rig.link, CHAT, d)
    text = compose.digest(d, line, compose.screen_href("alpha_bot")).text
    assert "start=gw-4-n" in text.split("\n", 1)[0] and text.endswith(compose.digest(d).text)
