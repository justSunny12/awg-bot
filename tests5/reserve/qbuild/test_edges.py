"""Границы четырёх тел общей части стороны лидера: порядок шагов, поля снимка, эпизоды слотов, память паузы до
отправки, отказы источников паузы, имена соседей в конструкторах."""
from __future__ import annotations

import inspect
from dataclasses import replace

import pytest

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.reserve.quorum.card import Card
from awgbot.agent.reserve.quorum.gw_views import GwViews
from awgbot.agent.reserve.quorum.pause import Pause
from awgbot.agent.reserve.quorum.section import QuoSections
from awgbot.agent.wire.gwchan.snapshot import QuoSnap
from awgbot.agent.wire.quorum import words
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.words import QPause, QView
from tests5.reserve.qbuild._units import MEMBERS, codes, lines, make, point, watched

SAID = "2026-01-15T11:59:00+03:00"
SNAPPED = "2026-01-15T11:58:00+03:00"


@pytest.fixture(autouse=True)
def _journal(caplog):
    yield from watched(caplog)


def qview(**kw):
    body = dict(l="a", g=3, w="see", since=SAID, e=7)
    body.update(kw)
    return QView(**body)


def qsnap(**kw):
    body = dict(w="see", since=SNAPPED, g=3, e=7, q=1)
    body.update(kw)
    return QuoSnap(**body)


def boom(*args, **kwargs):
    raise RuntimeError("DUMMY")


# ── подписи ──────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("body, names, entries", [
    (GwViews, ["store", "clock"], {"opened", "closed", "alive", "word", "pair_word", "snap", "get", "all",
                                  "forget"}),
    (QuoSections, ["lead", "probes", "point", "slots", "epoch"], {"of"}),
    (Pause, ["lead", "session", "slots", "clock", "mono"], {"pause", "cancel", "opened", "forget"}),
    (Card, ["lead", "gw", "addrs", "slots", "clock", "mono", "lead_view", "back"], {"mine", "forget"}),
])
def test_the_bodies_are_built_by_these_names(body, names, entries):
    """Цена ошибки: сборка лидерской доли отдаёт соседа не в тот шов и узнаёт об этом на первом слове."""
    params = inspect.signature(body.__init__).parameters
    assert list(params)[1:] == names
    assert {name for name in vars(body) if not name.startswith("_")} == entries
    if body is Card:
        assert params["lead_view"].kind is inspect.Parameter.KEYWORD_ONLY
        assert params["back"].kind is inspect.Parameter.KEYWORD_ONLY


# ── взгляды шлюзов: снимок ───────────────────────────────────────────────────
@pytest.mark.parametrize("name, value", [("w", "uns"), ("since", SAID), ("e", 8), ("g", 4)])
def test_a_snapshot_with_any_changed_field_replaces_a_snapshot(caplog, name, value):
    """Цена ошибки: карточка держит прежний момент или поколение взгляда, хотя шлюз уже назвал новые."""
    rig = make()
    assert rig.gw.snap(1, qsnap()) is True
    rig.clock.shift(seconds=30)
    assert rig.gw.snap(1, qsnap(**{name: value})) is True
    got = rig.gw.get("a1")
    assert (getattr(got, name), got.at, got.via) == (value, rig.clock.moment(), "snap")
    assert codes(caplog) == []


def test_a_word_replaces_a_snapshot_with_the_same_view():
    rig = make()
    rig.gw.snap(1, qsnap())
    assert rig.gw.word(1, qview()) is True
    got = rig.gw.get("a1")
    assert (got.via, got.since) == ("link", SAID)


# ── раздел: порядок шагов ────────────────────────────────────────────────────
def test_each_step_of_the_section_answers_before_the_next_is_asked():
    """Цена ошибки: раздела нет, а соседей всё равно спросили — лишняя транзакция и зонд шлюзу не из состава."""
    rig = make()
    rig.st = None
    assert rig.sections.of(1) is None
    assert rig.lead.calls_of("proposed") == [] and rig.slots.calls_of("channel") == []

    rig = make()
    rig.put(g=0, members=())
    assert rig.sections.of(1) is None
    assert len(rig.lead.calls_of("proposed")) == 1
    assert rig.slots.calls_of("channel") == [] and rig.probes.calls_of("probe_for") == []

    rig = make()
    assert rig.sections.of(3) is None
    assert rig.slots.calls_of("channel") == [] and rig.probes.calls_of("probe_for") == []
    assert rig.point_of.calls == []

    rig = make()
    rig.no_probe.add("h")
    assert rig.sections.of(1) is None
    assert [c["target"] for c in rig.probes.calls_of("probe_for")] == ["h"], "зонд к клону спрошен без зонда к серверу"
    assert rig.point_of.calls == []


def test_proposed_members_of_the_other_line_with_this_gateway_give_no_section(caplog):
    rig = make()
    rig.put(g=0, members=())
    rig.proposed = MembersForm("b", 4, MEMBERS)
    assert rig.sections.of(1) is None
    assert rig.probes.calls_of("probe_for") == []
    assert codes(caplog) == []


def test_no_members_at_all_is_not_a_failure(caplog):
    rig = make()
    rig.put(g=0, members=())
    assert rig.sections.of(1) is None
    assert codes(caplog) == []


def test_a_good_section_of_one_slot_does_not_close_the_episode_of_another(caplog):
    """Цена ошибки: при двух шлюзах строка о сбое одного пишется на каждый документ."""
    rig = make()

    def of_slot(slot):
        if slot == 2:
            raise RuntimeError("DUMMY")
        return None

    rig.point_of.reset()
    rig.point_of.answer_with(of_slot)
    assert rig.sections.of(2) is None
    assert rig.sections.of(1) is not None
    assert rig.sections.of(2) is None
    assert [a[1] for a in lines(caplog, "section_failed")] == [2]


@pytest.mark.parametrize("bad", ["h", "r"])
def test_a_failing_probe_side_gives_no_section(caplog, bad):
    rig = make()
    whole = rig._probe

    def broken(node, target, host=None):
        if target == bad:
            raise RuntimeError("DUMMY")
        return whole(node, target, host)

    rig.probes.reset("probe_for")
    rig.probes.answer_with("probe_for", broken)
    assert rig.sections.of(1) is None
    assert [a[1:] for a in lines(caplog, "section_failed")] == [(1, "RuntimeError")]


def test_a_probe_that_does_not_parse_gives_no_section(caplog):
    """Настоящий отпечаток: зонд с повторённой опцией не сводится к канону — раздел не отдаётся."""
    rig = make()
    whole = rig._probe

    def doubled(node, target, host=None):
        params = whole(node, target, host)
        return replace(params, opts=(*params.opts, params.opts[0]))

    rig.probes.reset("probe_for")
    rig.probes.answer_with("probe_for", doubled)
    assert rig.sections.of(1) is None
    assert set(codes(caplog)) == {"section_print"}


def test_a_secret_in_the_text_of_a_failure_stays_out_of_the_journal(caplog):
    """Цена ошибки: отказ соседа, в чьём тексте лежит ключ, выносит ключ в журнал."""
    rig = make()
    rig.points[1] = point(1)
    assert rig.sections.of(1) is not None
    secret = f"{point(1).y} {rig.issued[('a1', 'h')].priv}"

    def leaky(*args, **kwargs):
        raise RuntimeError(secret)

    rig.point_of.reset()
    rig.point_of.answer_with(leaky)
    assert rig.sections.of(1) is None
    assert QuoSections(rig.lead, rig.probes, rig.point_of, rig.slots, leaky).of(2) is None
    assert [a[1:] for a in lines(caplog, "section_failed")] == [(1, "RuntimeError"), (2, "RuntimeError")]

    for fake_, op in ((rig.session, "say"), (rig.slots, "say")):
        fake_.reset(op)
        fake_.answer_with(op, leaky)
    rig.pause.pause(60)
    assert [a[1:] for a in lines(caplog, "qpause_say")] == [("RuntimeError",)]
    assert [a[1:] for a in lines(caplog, "qpause_gw")] == [("a1", "RuntimeError"), ("a2", "RuntimeError")]
    rig.lead.reset("st_part")
    rig.lead.answer_with("st_part", leaky)
    rig.pause.pause(60)
    assert [a[1:] for a in lines(caplog, "qpause_failed")] == [("RuntimeError",)]

    other = make()
    other.addrs.reset("peer_ip")
    other.addrs.answer_with("peer_ip", leaky)
    assert other.card.mine().shared == ()
    assert [a[1:] for a in lines(caplog, "shared_failed")] == [("RuntimeError",)]
    assert point(1).y not in caplog.text and rig.issued[("a1", "h")].priv not in caplog.text


# ── пауза ────────────────────────────────────────────────────────────────────
def test_a_pause_of_one_second_is_a_pause():
    rig = make()
    rig.pause.pause(1)
    word = QPause(l="a", until=rig.clock.clock.after(1), dur=1)
    assert rig.peer_said() == [word]
    assert rig.pause.opened() == (("qpause", words.encode(word)),)


def test_the_last_fraction_of_a_pause_is_told_as_a_whole_second():
    rig = make()
    rig.pause.pause(60)
    rig.clock.shift(seconds=59.75)
    (kind, body), = rig.pause.opened()
    assert (kind, body["dur"]) == ("qpause", 1)


def test_the_pause_is_remembered_before_it_is_told():
    """Цена ошибки: сессия шлюза, открывшаяся посреди рассылки, слова о паузе не получает."""
    rig = make()
    seen = []
    rig.session.reset("say")
    rig.session.answer_with("say", lambda word: seen.append(rig.pause.opened()) or True)
    rig.slots.reset("say")
    rig.slots.answer_with("say", lambda slot, kind, body: seen.append(rig.pause.opened()) or True)
    rig.pause.pause(60)
    told = (("qpause", words.encode(QPause(l="a", until=rig.clock.clock.after(60), dur=60))),)
    assert seen == [told, told, told]


def test_a_failing_session_leaves_the_pause_for_opened_sessions():
    rig = make()
    rig.breaks("say")
    rig.pause.pause(60)
    assert len(rig.pause.opened()) == 1


def test_the_other_server_is_told_before_the_gateways():
    rig = make()
    order = []
    rig.session.reset("say")
    rig.session.answer_with("say", lambda word: order.append("peer") or True)
    rig.slots.reset("say")
    rig.slots.answer_with("say", lambda slot, kind, body: order.append(int(slot)) or True)
    rig.pause.pause(60)
    rig.pause.cancel()
    assert order == ["peer", 1, 2, "peer", 1, 2]


def test_cancel_without_a_pair_says_nothing(caplog):
    rig = make()
    rig.pause.pause(60)
    said = (len(rig.peer_said()), len(rig.gw_said()))
    rig.st = None
    rig.pause.cancel()
    assert (len(rig.peer_said()), len(rig.gw_said())) == said
    assert rig.pause.opened() == ()
    assert codes(caplog) == ["qpause_out"]


@pytest.mark.parametrize("source, failed", [("clock", 2), ("mono", 1), ("encode", 2), ("seconds", 1)])
def test_no_failure_leaves_the_pause_or_its_lifting(caplog, monkeypatch, source, failed):
    """Цена ошибки: перезапуск службы срывается на отказе часов или кодека слова."""
    rig = make()
    body, seconds = rig.pause, 60
    if source == "clock":
        body = Pause(rig.lead, rig.session, rig.slots, Clock(now=boom), rig.clock.monotonic)
    elif source == "mono":
        body = Pause(rig.lead, rig.session, rig.slots, rig.clock.clock, boom)
    elif source == "encode":
        monkeypatch.setattr(words, "encode", boom)
    else:
        seconds = "DUMMY"
    body.pause(seconds)
    assert [a[1:] for a in lines(caplog, "qpause_failed")] == [("ValueError" if source == "seconds" else "RuntimeError",)]
    body.cancel()
    assert len(lines(caplog, "qpause_failed")) == failed


# ── карточка ─────────────────────────────────────────────────────────────────
def test_no_card_asks_nothing_more():
    rig = make()
    rig.st = None
    assert rig.card.mine() is None
    assert rig.lead.calls_of("away") == [] and rig.lead.calls_of("tally") == []
    assert rig.lv_calls == 0 and rig.asked() == (0, 0)


def test_away_the_other_server_shares_a_net_though_it_does_not_vote():
    """В отъезде голосуют свой сервер и шлюзы, а сети сверяются по адресу второго сервера и шлюзов — как прежде."""
    rig = make()
    rig.away = True
    rig.peer_ip, rig.ext_ip = "198.51.100.7", {1: "198.51.100.200"}
    mine = rig.card.mine()
    assert [v.node for v in mine.members] == ["a", "a1", "a2"]
    assert [net.nodes for net in mine.shared] == [("b", "a1")]
