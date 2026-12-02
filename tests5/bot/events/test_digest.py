"""Сводка: число строк, «уже ушло письмом» только при письмах, строка с командой терминала — администратору."""
from __future__ import annotations

import pytest

from awgbot.agent.notify.eventq.model import Digest, Group
from awgbot.bot.callbacks import HideCB
from awgbot.bot.events import compose
from awgbot.proto.eventq import To
from awgbot.render import digest as words

GROUPS = (Group("traffic", 3), Group("subscription", 2), Group("nothing_known", 1))


def _d(role: str = "admin", mailed: int = 0) -> Digest:
    return Digest(to=To(role=role), groups=GROUPS, seqs=tuple(range(1, 7)), mailed=mailed)


def test_the_head_counts_every_row_of_the_groups():
    assert words.marked({"traffic": 3, "subscription": 2, "x": 1}).splitlines()[0] == \
        words.marked({"traffic": 6}).splitlines()[0]
    assert " 6 " in compose.digest(_d(), role="admin").text.splitlines()[0]


def test_the_mailed_line_only_when_something_went_by_mail():
    without, with_mail = compose.digest(_d(), role="admin").text, compose.digest(_d(mailed=2), role="admin").text
    assert len(with_mail.splitlines()) == len(without.splitlines()) + 1
    assert "2" in (set(with_mail.splitlines()) - set(without.splitlines())).pop()


@pytest.mark.parametrize("role,shown", [("admin", True), ("user", False), ("holder", False)])
def test_the_terminal_command_line_only_for_the_administrator(role, shown):
    text = compose.digest(_d(role), role=role).text
    assert (words.LIST_COMMAND.format(n=6) in text) is shown
    assert words.LIST_COMMAND.format(n=6) in words.plain({"traffic": 6})


def test_the_digest_has_only_hide():
    markup = compose.digest(_d(), role="user").markup
    assert [[b.callback_data for b in row] for row in markup.inline_keyboard] == [[HideCB().pack()]]
