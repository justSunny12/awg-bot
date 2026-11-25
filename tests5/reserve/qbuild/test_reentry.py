"""Замки памяти четырёх тел: сосед и журнал зовутся вне замка (сосед, который сам зовёт тот же вход, не виснет),
чтения из чужих потоков отдают целые ответы."""
from __future__ import annotations

import logging
import random
import threading
from contextlib import contextmanager

import pytest

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.reserve.quorum.gw_views import GwViews
from awgbot.agent.reserve.quorum.serve_model import GwView
from awgbot.agent.wire.gwchan.snapshot import QuoSnap
from awgbot.agent.wire.quorum.words import QView
from tests5.reserve.qbuild._units import LOGGER, lines, make, point, watched

LIMIT_S = 20.0                           # страж зависания: вход, повисший на своём замке, сам не вернётся


@pytest.fixture(autouse=True)
def _journal(caplog):
    yield from watched(caplog)


def qview(**kw):
    body = dict(l="a", g=3, w="see", since="", e=7)
    body.update(kw)
    return QView(**body)


def qsnap(**kw):
    body = dict(w="see", since="", g=3, e=7, q=1)
    body.update(kw)
    return QuoSnap(**body)


class _Hook(logging.Handler):
    def __init__(self, fn):
        super().__init__()
        self._fn = fn

    def emit(self, record):
        self._fn(record)


@contextmanager
def journal_calls(fn):
    """Читатель журнала, который на каждую строку резерва сам зовёт тело."""
    hook = _Hook(fn)
    logger = logging.getLogger(LOGGER)
    logger.addHandler(hook)
    try:
        yield
    finally:
        logger.removeHandler(hook)


def within(fn):
    """Ответ `fn`, исполненной в своём потоке; зависание — отказ теста."""
    box = {}

    def run():
        try:
            box["value"] = fn()
        except BaseException as e:      # noqa: BLE001 — отказ уходит в поток теста
            box["error"] = e

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(LIMIT_S)
    assert not thread.is_alive(), "вход повис на замке своей памяти"
    if "error" in box:
        raise box["error"]
    return box.get("value")


# ── взгляды шлюзов ───────────────────────────────────────────────────────────
def test_the_pair_store_and_the_journal_may_read_the_views_back():
    rig = make()
    seen = []

    def peer(cur=None):
        seen.append((rig.gw.all(), rig.gw.alive(1), rig.gw.get("a1")))
        return rig.peer

    rig.store.reset("peer")
    rig.store.answer_with("peer", peer)

    def run():
        with journal_calls(lambda record: seen.append(rig.gw.all())):
            rig.gw.word(1, qview())
            rig.gw.word(1, qview(l="b"))
            rig.gw.word(0, qview())
            rig.gw.snap(1, qsnap(w="uns"))
            rig.gw.snap(2, qsnap())
        return rig.gw.get("a1").w

    assert within(run) == "uns"
    assert len(seen) == 7                # пять чтений строки пары и две строки журнала


def test_the_clock_may_read_the_views_back():
    rig = make()
    holder = {}

    def now():
        holder["gw"].all()
        return rig.clock.now()

    holder["gw"] = gw = GwViews(rig.store, Clock(now=now))
    assert within(lambda: (gw.word(1, qview()), gw.snap(2, qsnap()), gw.snap(1, qsnap(w="uns")))) == (True, True, True)


# ── раздел ───────────────────────────────────────────────────────────────────
def test_a_reading_that_asks_for_a_section_itself_does_not_hang():
    rig = make()
    depth = []

    def st_part():
        if len(depth) < 2:
            depth.append(1)
            assert rig.sections.of(2) is not None
        return rig.st

    rig.lead.reset("st_part")
    rig.lead.answer_with("st_part", st_part)
    assert within(lambda: rig.sections.of(1)) is not None
    assert len(depth) == 2


def test_a_journal_reader_that_asks_for_a_section_does_not_hang(caplog):
    rig = make()
    rig.breaks("channel")
    depth = []

    def again(record):
        if len(depth) < 2:
            depth.append(1)
            rig.sections.of(1)
            rig.sections.of(2)

    with journal_calls(again):
        assert within(lambda: rig.sections.of(1)) is None
    assert sorted(a[1] for a in lines(caplog, "section_failed")) == [1, 2]


# ── пауза ────────────────────────────────────────────────────────────────────
def test_addressees_and_the_journal_may_call_the_pause_back(caplog):
    rig = make()
    depth = []

    def say(word):
        rig.pause.opened()
        if not depth:
            depth.append(1)
            rig.pause.pause(10)
        return True

    def gw_say(slot, kind, body):
        rig.pause.opened()
        rig.pause.forget()
        return True

    rig.session.reset("say")
    rig.session.answer_with("say", say)
    rig.slots.reset("say")
    rig.slots.answer_with("say", gw_say)
    with journal_calls(lambda record: (rig.pause.opened(), rig.pause.forget())):
        within(lambda: (rig.pause.pause(30), rig.pause.cancel()))
    assert lines(caplog, "qpause_failed") == []
    assert len(lines(caplog, "qpause_out")) == 3


def test_the_reading_of_the_leader_may_call_the_pause_back(caplog):
    rig = make()
    seen = []

    def st_part():
        seen.append(rig.pause.opened())
        rig.pause.forget()
        return rig.st

    rig.lead.reset("st_part")
    rig.lead.answer_with("st_part", st_part)
    within(lambda: (rig.pause.pause(30), rig.pause.cancel()))
    assert len(seen) == 2 and lines(caplog, "qpause_failed") == []


# ── карточка ─────────────────────────────────────────────────────────────────
def test_an_address_source_that_asks_for_the_card_itself_does_not_hang():
    rig = make()
    rig.peer_ip, rig.ext_ip = "198.51.100.7", {1: "198.51.100.9"}
    depth = []

    def peer_ip():
        rig.card.forget()
        if not depth:
            depth.append(1)
            assert rig.card.mine() is not None
        return rig.peer_ip

    rig.addrs.reset("peer_ip")
    rig.addrs.answer_with("peer_ip", peer_ip)
    assert [net.nodes for net in within(rig.card.mine).shared] == [("b", "a1")]
    assert len(depth) == 1


def test_a_journal_reader_that_asks_for_the_card_does_not_hang(caplog):
    rig = make()
    rig.breaks("link")
    depth = []

    def again(record):
        # `forget` открывает новый эпизод сбоя, и его строка зовёт читателя снова: глубина ограничена здесь
        if len(depth) < 2:
            depth.append(1)
            rig.card.forget()
            rig.card.mine()

    with journal_calls(again):
        assert within(rig.card.mine).shared == ()
    assert len(lines(caplog, "shared_failed")) == 3


# ── чужие потоки ─────────────────────────────────────────────────────────────
def test_readers_of_other_threads_get_whole_answers():
    """Цена ошибки: чтение карточки или раздела из потока слота падает на памяти, которую в этот миг правит такт."""
    rig = make()
    rig.peer_ip, rig.ext_ip = "198.51.100.7", {1: "198.51.100.9"}
    rig.points[1] = point(1)
    rig.ages, rig.views = {"b": 1.0, "a1": 2.0}, {"b": "see", "a1": "see"}
    errors = []

    def work(seed):
        rnd = random.Random(seed)
        try:
            for _ in range(200):
                step = rnd.randrange(11)
                if step == 0:
                    rig.gw.word(rnd.choice([1, 2]), qview(w=rnd.choice(["see", "uns"]), t=rnd.choice(["h", "r"])))
                elif step == 1:
                    rig.gw.snap(rnd.choice([1, 2]), qsnap(e=rnd.randrange(3)))
                elif step == 2:
                    assert all(isinstance(v, GwView) for v in rig.gw.all().values())
                elif step == 3:
                    rig.gw.forget()
                elif step == 4:
                    rig.gw.opened(1)
                    rig.gw.alive(1)
                    rig.gw.closed(1)
                elif step == 5:
                    assert len(rig.card.mine().members) == 3
                elif step == 6:
                    rig.card.forget()
                elif step == 7:
                    rig.pause.pause(rnd.choice([0, 5, 30]))
                elif step == 8:
                    assert len(rig.pause.opened()) <= 1
                elif step == 9:
                    rig.pause.cancel()
                else:
                    assert rig.sections.of(rnd.choice([1, 2])) is not None
        except BaseException as e:      # noqa: BLE001 — отказ уходит в поток теста
            errors.append(e)

    threads = [threading.Thread(target=work, args=(seed,), daemon=True) for seed in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(LIMIT_S)
    assert not [thread for thread in threads if thread.is_alive()], "поток повис"
    assert errors == []
