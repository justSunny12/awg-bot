"""Чтения для показа: содержимое — от имени адресата, адресное — от имени адаптера; `denied` адресата — адресу
не показывать; нет участника или привязки — метка текстом; агент не ответил — исключение наверх."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from awgbot.agent.backups import api as backups_api
from awgbot.agent.channels.telegram.model import AdapterInfo
from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.channel.model import Server
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import Binding, Participant
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Bot, BotIdent
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Person
from awgbot.bot.agent import Link
from awgbot.bot.api import Port
from awgbot.bot.store import open_store
from awgbot.bot.events import reads
from awgbot.proto.errors import RemoteError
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
        self.slots = self.agent.module("slots", _narrow(slots_api.Api, "bot"))
        self.channel = self.agent.module("gw.channel", _narrow(channel_api.Api, "server"))
        self.users = self.agent.module("users", _narrow(users_api.Api, "person"))
        self.identity = self.agent.module("identity", _narrow(identity_api.Api, "get"))
        self.backups = self.agent.module("backups", _narrow(backups_api.Api, "open"))
        self.path = path
        self.link: Link | None = None

    async def __aenter__(self) -> "Rig":
        await self.agent.start()
        port = Port(asyncio.get_running_loop(), db=open_store(Path(self.path).parent / "ui"), bot=INFO.bot_id,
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


async def test_bots_are_read_on_behalf_of_the_addressee(rig):
    rig.slots.answer("bot", Bot(slot=2, token=True, off=False, identity=BotIdent("telegram", "gw_two_bot", "Gw")))
    rig.channel.answer("server", Server(role=None, carries=False, standby=None, slot_name="", version=None,
                                        bot="srv_one_bot", bot_name="S", lan_virtual=()))
    async with rig:
        got = await reads.extras(rig.link, event("evt_backup_restore_done"),
                                 ref("gateway_bot", 2, "g") + ref("server_bot", 0, "s"), CHAT)
    assert isinstance(got, reads.Extras)
    assert got.links == {("gateway_bot", 2): "https://t.me/gw_two_bot", ("server_bot", 0): "https://t.me/srv_one_bot"}
    assert rig.by("slots.bot") == [ME] and rig.by("gw.channel.server") == [ME]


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


@pytest.mark.parametrize("op", ["slots", "backups"])
async def test_denied_on_behalf_of_the_addressee_hides_the_event(rig, op):
    rig.slots.refuse("bot", "denied", {"why": "role"})
    rig.backups.refuse("open", "denied", {"why": "role"})
    marked = ref("gateway_bot", 2, "g") if op == "slots" else ""
    row = event("evt_backup_done", fields={"names": ["a.tar"], "mailed": False})
    async with rig:
        got = await reads.extras(rig.link, row, marked, CHAT, {"names": ["a.tar"], "mailed": False})
    assert isinstance(got, reads.Denied)
    assert rig.by("slots.bot" if op == "slots" else "backups.open") == [ME]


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


async def test_a_failed_bot_read_leaves_the_link_as_text(rig):
    rig.slots.refuse("bot", "failed", {"why": "no_slot"})
    async with rig:
        got = await reads.extras(rig.link, event("evt_backup_restore_done"), ref("gateway_bot", 2, "g"), CHAT)
    assert isinstance(got, reads.Extras) and got.links == {}


async def test_no_content_read_goes_on_behalf_of_the_adapter_and_no_settings_are_read(rig):
    rig.slots.answer("bot", Bot(slot=2, token=True, off=False, identity=None))
    rig.users.answer("person", _person(3, 7))
    rig.identity.answer("get", _who(7, _binding("h_one")))
    async with rig:
        await reads.extras(rig.link, event("evt_backup_restore_done"),
                           ref("gateway_bot", 2, "g") + ref("profile_tg", 3, "p") + ref("slot", 1, "x"), CHAT)
    content = {"slots.bot", "gw.channel.server", "backups.open"}
    assert all(a == ME for o, a in rig.agent.actors if o in content)
    assert not any(o.startswith("settings.") for o, _a in rig.agent.actors)


async def test_a_silent_agent_raises(rig):
    rig.slots.refuse("bot", "unavailable", {"why": "closing"})
    async with rig:
        with pytest.raises(RemoteError):
            await reads.extras(rig.link, event("evt_backup_restore_done"), ref("gateway_bot", 2, "g"), CHAT)


@pytest.fixture
def closed(monkeypatch):
    seen: list[int] = []
    real = reads._close

    def spy(fds):
        seen.extend(fds)
        real(fds)
    monkeypatch.setattr(reads, "_close", spy)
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
