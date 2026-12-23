"""Заведение устройства — общее у ролей (`bot/devices/add.py`): имя из ввода, действие и отказ строкой итога.

Цена ошибки: пустое или слишком длинное имя уходит агенту и возвращается внутренней ошибкой; после «ответа нет в срок»
человек заводит второе такое же устройство; «мест нет» не говорит, сколько удалить; отказ, который ничего не исполнил,
выдан за исход.
"""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import ADDRESS_BUSY, NO_SEAT, POOL_FULL, Seat
from awgbot.agent.people import api as people_api
from awgbot.agent.traffic.model import OVER_PROFILE
from awgbot.bot import errors
from awgbot.bot.agent import VIA, acting, pressed
from awgbot.bot.devices import add
from awgbot.bot.inputs import DEVICE_NAME_MAX, GB
from awgbot.bot.place import Place
from awgbot.bot.store import content, open_store
from awgbot.proto.errors import RemoteError
from awgbot.render import chat as chat_words
from awgbot.render.devices import creation as words
from awgbot.render.textfmt.atoms import fail
from tests5.bot._agent import sockdir  # noqa: F401 — фикстура
from tests5.bot._agent import until
from tests5.bot._chat import telegram
from tests5.bot._entry import entry
from tests5.bot.devices._gen import ADM, UID, device, narrow

CH = 7


@pytest.fixture
def db(tmp_path):
    d = open_store(tmp_path / "ui")
    yield d
    d.close()


@pytest.mark.parametrize(("said", "want", "asked"), [
    ("  Phone ", "Phone", None), ("x" * DEVICE_NAME_MAX, "x" * DEVICE_NAME_MAX, None), ("  ", None, chat_words.NAME_EMPTY),
    ("x" * (DEVICE_NAME_MAX + 1), None, chat_words.name_long(DEVICE_NAME_MAX))], ids=["trimmed", "longest", "empty", "long"])
async def test_the_name_is_taken_or_asked_again_and_the_input_is_service(db, said, want, asked):
    bot, tg = telegram()
    message = tg.says(CH, said)
    assert await add.name(message, db) == want
    assert [m.text for name, m in tg.calls] == ([asked] if asked else [])
    held = content.pop(db, Place(CH))
    assert held[0] == message.message_id and len(held) == (2 if asked else 1)


async def _agent(s: Any, seat: Seat | None = None) -> Any:
    s.devices = s.agent.module("devices", narrow(devices_api.Api, "add", "seats")).answer("add", device(3))
    if seat is not None:
        s.devices.answer("seats", seat)
    s.people = s.agent.module("people", narrow(people_api.Api, "device_limited")).answer("device_limited", device(4))
    old = s.link.held()
    await s.agent.stop()
    await s.agent.start()
    await until(lambda: s.link.held() not in (None, old))
    return s.link


async def test_a_limit_goes_with_the_device_in_one_action(sockdir):
    async with entry(sockdir) as s:
        link = await _agent(s)
        with acting(f"telegram:{UID}", pressed("q")):
            plain = await add.add(link, ADM, "Phone")
            limited = await add.add(link, ADM, "Phone", 0)
        assert (int(plain.id), int(limited.id)) == (3, 4)
        assert [(c["profile"], c["name"]) for c in s.devices.calls_of("add")] == [(ADM, "Phone")]
        assert [c["limit"] for c in s.people.calls_of("device_limited")] == [0]


def _refused(name: str, **data: Any) -> RemoteError:
    return RemoteError(name, data, via=VIA)


async def test_no_seat_says_how_many_to_delete_by_the_count_of_now(sockdir):
    async with entry(sockdir) as s:
        link = await _agent(s, Seat(profile=ADM, used=4, limit=3, free=False))
        with acting(f"telegram:{UID}"):
            said = await add.refusal(link, ADM, _refused("failed", why=NO_SEAT))
        assert said == fail(words.full(4, 3)) and words.full(4, 3) != words.full(3, 3)


@pytest.mark.parametrize("seat", [None, Seat(profile=ADM, used=2, limit=3, free=True)], ids=["not_read", "freed"])
async def test_no_seat_stays_the_outcome_when_the_count_is_of_no_use(sockdir, seat):
    async with entry(sockdir) as s:
        link = await _agent(s, seat)
        if seat is None:
            s.devices.refuse("seats", "timeout")
        with acting(f"telegram:{UID}"):
            assert await add.refusal(link, ADM, _refused("failed", why=NO_SEAT)) == fail(words.NO_SEAT)


@pytest.mark.parametrize(("e", "want"), [
    (_refused("failed", why=POOL_FULL), fail(words.POOL_FULL)), (_refused("failed", why=ADDRESS_BUSY), fail(words.ADDRESS_BUSY)),
    (_refused("failed", why=OVER_PROFILE, limit=5 * GB), fail(words.over(5 * GB))),
    (_refused("unavailable", why="closed"), errors.line("timeout")), (_refused("timeout"), errors.line("timeout")), (_refused("failed", why="interrupted"), errors.line("interrupted"))],
    ids=["pool", "address", "over", "closed", "timeout", "interrupted"])
async def test_a_refusal_or_an_unknown_outcome_is_a_line_for_the_target_screen(e, want):
    assert await add.refusal(None, ADM, e) == want  # type: ignore[arg-type]


@pytest.mark.parametrize("e", [_refused("denied", why="role"), _refused("unavailable", why="connect"), _refused("unavailable", why="closed", via="core"), _refused("busy", why="restart"),
                               _refused("failed", why="no_profile")], ids=["denied", "agent", "host", "busy", "other"])
async def test_what_was_surely_not_done_goes_to_the_entry(e):
    with pytest.raises(RemoteError) as got:
        await add.refusal(None, ADM, e)  # type: ignore[arg-type]
    assert got.value is e
