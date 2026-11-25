"""Форма момента взгляда в карточке, узел состава не по форме в рассылке паузы, эпизод пустого отпечатка раздела,
новый эпизод сбоя общих сетей после `forget`."""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.reserve.quorum.serve_model import SHARED_EVERY_S
from awgbot.agent.wire.gwchan import prints
from awgbot.agent.wire.quorum import words
from awgbot.agent.wire.quorum.words import QPause, QView
from tests5.reserve.qbuild._units import codes, lines, make, watched

STORED = "2026-01-15T11:40:00+03:00"
ODD = ("a", "b", "a1", "zz", "a2")       # состав с узлом не по форме между двумя шлюзами


@pytest.fixture(autouse=True)
def _journal(caplog):
    yield from watched(caplog)


def since_of(rig, text):
    rig.gw.word(1, QView(l="a", g=3, w="see", since=text, e=7))
    return next(v for v in rig.card.mine().members if v.node == "a1").since


def gw_words(word, *slots):
    return [(slot, "qpause", words.encode(word)) for slot in slots]


def spoil(rig):
    """Узлы, чей зонд не сводится к канону (опция повторена): настоящий отпечаток их раздела пуст."""
    bad = set()
    whole = rig._probe

    def probe(node, target, host=None):
        params = whole(node, target, host)
        if params is None or node not in bad:
            return params
        return replace(params, opts=(*params.opts, params.opts[0]))

    rig.probes.reset("probe_for")
    rig.probes.answer_with("probe_for", probe)
    return bad


def printed(caplog):
    return [a[1] for a in lines(caplog, "section_print")]


# ── момент взгляда ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("text", [
    "2026-01-15T11:40:00.123456+03:00",
    "2026-01-15T08:40:00Z",
    "2026-01-15T08:40:00+00:00",
    "2026-01-15T11:40:00",
    "2026-01-15",
], ids=["fraction", "zulu", "utc-offset", "no-zone", "date-only"])
def test_the_moment_of_a_gateway_is_given_in_the_form_of_storage(text):
    """Цена ошибки: моменты сравниваются строками — момент в иной записи встаёт не на своё место."""
    rig = make()
    clock = rig.clock.clock
    since = since_of(rig, text)
    assert since == clock.moment(clock.parse(text))
    assert since != text
    now = clock.moment()
    assert len(since) == len(now) and since[-6:] == now[-6:]


def test_a_moment_in_the_form_of_storage_stays_as_it_is():
    assert since_of(make(), STORED) == STORED


def test_an_empty_moment_is_no_moment():
    assert since_of(make(), "") is None


def test_a_moment_that_does_not_parse_is_no_moment():
    assert since_of(make(), "DUMMY") is None


@pytest.mark.parametrize("text", ["0001-01-01T00:00:00+05:00", "9999-12-31T23:59:59-05:00"])
def test_a_moment_at_the_edge_of_the_calendar_is_no_moment(text):
    """Цена ошибки: строка одного шлюза, которая разбирается, но не переводится в пояс хранения, срывает всю карточку."""
    assert since_of(make(), text) is None


# ── пауза: узел состава не по форме ──────────────────────────────────────────
def test_a_member_out_of_form_does_not_stop_the_pause(caplog):
    """Цена ошибки: шлюзы после негодного узла не узнают о паузе и считают молчание лидера пропуском."""
    rig = make()
    rig.put(members=ODD)
    rig.pause.pause(60)
    word = QPause(l="a", until=rig.clock.clock.after(60), dur=60)
    assert rig.peer_said() == [word]
    assert rig.gw_said() == gw_words(word, 1, 2)
    assert [a[1:] for a in lines(caplog, "qpause_gw")] == [("zz", "ValueError")]
    assert lines(caplog, "qpause_failed") == []
    assert [a[1:] for a in lines(caplog, "qpause_out")] == [(60, 1, 2)]
    assert rig.pause.opened() == (("qpause", words.encode(word)),)


def test_a_member_out_of_form_does_not_stop_the_lifting(caplog):
    rig = make()
    rig.put(members=ODD)
    rig.pause.cancel()
    word = QPause(l="a", until=rig.clock.moment(), dur=0)
    assert rig.peer_said() == [word]
    assert rig.gw_said() == gw_words(word, 1, 2)
    assert len(lines(caplog, "qpause_gw")) == 1
    assert lines(caplog, "qpause_failed") == []
    assert [a[1:] for a in lines(caplog, "qpause_out")] == [(0, 1, 2)]


def test_a_failing_gateway_is_named_by_its_node(caplog):
    rig = make()
    rig.gw_broken.add(1)
    rig.pause.pause(60)
    assert [slot for slot, _, _ in rig.gw_said()] == [1, 2]
    assert [a[1:] for a in lines(caplog, "qpause_gw")] == [("a1", "RuntimeError")]
    assert [a[1:] for a in lines(caplog, "qpause_out")] == [(60, 1, 1)]


def test_both_failures_of_a_step_are_told_apart_by_the_node(caplog):
    rig = make()
    rig.put(members=ODD)
    rig.gw_broken.add(1)
    rig.pause.pause(60)
    assert [a[1:] for a in lines(caplog, "qpause_gw")] == [("a1", "RuntimeError"), ("zz", "ValueError")]
    assert [a[1:] for a in lines(caplog, "qpause_out")] == [(60, 1, 1)]
    assert lines(caplog, "qpause_failed") == []


# ── раздел: эпизод пустого отпечатка ─────────────────────────────────────────
def test_a_lasting_empty_print_is_told_once(caplog):
    """Цена ошибки: стойко неразбираемый зонд пишет строку на каждый документ каждого слота."""
    rig = make()
    spoil(rig).add("a1")
    assert [rig.sections.of(1) for _ in range(3)] == [None, None, None]
    assert printed(caplog) == [1]
    assert set(codes(caplog)) == {"section_print"}


def test_a_patched_empty_print_is_told_once_too(caplog, monkeypatch):
    rig = make()
    monkeypatch.setattr(prints, "quorum_print", lambda sec: "")
    assert [rig.sections.of(1) for _ in range(3)] == [None, None, None]
    assert printed(caplog) == [1]


def test_a_section_closes_the_episode_of_the_empty_print(caplog):
    rig = make()
    bad = spoil(rig)
    bad.add("a1")
    assert rig.sections.of(1) is None
    bad.clear()
    assert rig.sections.of(1) is not None
    bad.add("a1")
    assert rig.sections.of(1) is None
    assert printed(caplog) == [1, 1]


def test_an_empty_print_of_one_slot_does_not_silence_another(caplog):
    rig = make()
    spoil(rig).update(("a1", "a2"))
    assert [rig.sections.of(slot) for slot in (1, 2, 1, 2)] == [None] * 4
    assert printed(caplog) == [1, 2]


def test_a_section_of_one_slot_does_not_close_the_episode_of_another(caplog):
    rig = make()
    spoil(rig).add("a1")
    assert rig.sections.of(1) is None
    assert rig.sections.of(2) is not None
    assert rig.sections.of(1) is None
    assert printed(caplog) == [1]


def test_a_quiet_no_closes_the_episode_of_the_empty_print(caplog):
    rig = make()
    spoil(rig).add("a1")
    assert rig.sections.of(1) is None
    rig.no_probe.add("h")
    assert rig.sections.of(1) is None    # зонда к серверу нет: раздела нет по другой причине
    rig.no_probe.clear()
    assert rig.sections.of(1) is None
    assert printed(caplog) == [1, 1]
    assert set(codes(caplog)) == {"section_print"}


def test_a_failing_source_closes_the_episode_of_the_empty_print(caplog):
    rig = make()
    spoil(rig).add("a1")
    assert rig.sections.of(1) is None
    rig.breaks("channel")
    assert rig.sections.of(1) is None
    rig.mends("channel")
    assert rig.sections.of(1) is None
    assert printed(caplog) == [1, 1]
    assert len(lines(caplog, "section_failed")) == 1


def test_an_empty_print_closes_the_episode_of_the_failure(caplog):
    rig = make()
    spoil(rig).add("a1")
    rig.breaks("channel")
    assert rig.sections.of(1) is None
    rig.mends("channel")
    assert rig.sections.of(1) is None    # без исключения: эпизод сбоя закрыт
    rig.breaks("channel")
    assert rig.sections.of(1) is None
    assert len(lines(caplog, "section_failed")) == 2
    assert printed(caplog) == [1]


# ── общие сети: эпизод сбоя источников ───────────────────────────────────────
def test_forget_starts_a_new_episode_of_the_failing_sources(caplog):
    """Цена ошибки: сбой источников новой пары молчит, потому что о сбое прежней уже сказано."""
    rig = make()
    rig.peer_ip = "198.51.100.7"
    rig.breaks("peer_ip")
    assert rig.card.mine().shared == ()
    rig.card.forget()
    assert rig.card.mine().shared == ()
    assert len(lines(caplog, "shared_failed")) == 2
    assert set(codes(caplog)) == {"shared_failed"}


def test_without_forget_the_episode_of_the_failing_sources_goes_on(caplog):
    rig = make()
    rig.peer_ip = "198.51.100.7"
    rig.breaks("peer_ip")
    assert rig.card.mine().shared == ()
    rig.clock.shift(seconds=SHARED_EVERY_S)
    assert rig.card.mine().shared == ()
    assert rig.asked()[0] == 2
    assert len(lines(caplog, "shared_failed")) == 1
