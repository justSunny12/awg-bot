"""Слова кандидата голосующему шлюза: опрос (`qask`) — ответ сразу и только спросившему; «забираю» (`qtake`) — запись,
диск, и только потом `qtake_ok`; откаты `qrel` и `state{idle}`; взгляд первым словом новой сессии гостевого канала.

Цена ошибки: `qtake_ok` до записи на диск — пропажа питания шлюза вернёт его к прежней эпохе, и он скажет лидеру
«вижу», уже подтвердив кандидату переезд (два пишущих сервера); ответ не тем каналом — голос уходит не тому кандидату;
поднятая эпоха, пережившая откат, — вернувшийся сервер теряет голос шлюза.
"""
from __future__ import annotations

import pytest

from awgbot.agent.quorum.model import Timing
from awgbot.agent.wire.pair.guest import GwState
from awgbot.agent.wire.quorum.words import QAsk, QRel, QTake, QTakeNo, QTakeOk, QView

from . import _make as M
from ._vote import Drive, heard, qviews, sent, stage

H = "awgqah"                                     # зонд к своему серверу


def _said(rsv, word) -> list:
    """Слово резерва и всё, чем шлюз ответил на него гостевым каналом."""
    rsv.say(word)
    return [w for w in rsv.sync() if isinstance(w, (QView, QTakeOk, QTakeNo))]


def _bare(rig, state: str = "idle", move: int = 0):
    """Раздел и сессия гостевого канала без такта: голосующего ещё нет."""
    if rig.api.vote() is None:
        rig.qput()
    rsv = rig.guest()
    rsv.say(GwState(state=state, move=move))
    rsv.sync()
    return rsv


def _pledged(rig):
    """Голосующий сказал «не вижу» — обязательство «нет» под эпохой раздела."""
    rsv, d = stage(rig)
    d.until("uns")
    heard(rsv)
    return rsv, d


def _away(rig):
    """Пользователи основы у резерва: голосующие — к своему серверу и к клону; оба никого не видят."""
    rig.put(M.section(state="away", move=5))
    rsv = rig.guest()
    rsv.say(GwState(state="serving", move=5))
    rsv.sync()
    rig.qput()
    rig.qtick()
    Drive(rig, addr=M.R_ADDR, resp=M.R_RESP, r="follow")
    for _ in range(160):
        if any(v["target"] == "r" and v["w"] == "uns" for v in qviews(rig)):
            heard(rsv)
            return rsv
        rig.turn(0.5)
    raise AssertionError("подготовка: голосующий клона не сказал «не вижу»")


def _take(n: int, *, e: int = M.E, how: str = "vote") -> QTake:
    return QTake(l="a", e=e, n=n, how=how)                                  # type: ignore[arg-type]


# ── опрос ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("view", ["see", "sus", "uns", "new"])
def test_qask_is_answered_at_once_with_the_view_as_it_is(rig, view):
    """Ответ на круг — сразу, взглядом как есть (пропуск — `sus`, после старта — `new`), с номером круга, только
    резерву; проб опрос не вызывает."""
    rsv, d = stage(rig)
    d.bring(view).dead()
    heard(rsv)
    probes, to_server = len(d.d.sent), len(qviews(rig))
    got = _said(rsv, QAsk(l="a", g=M.G, e=M.E, n=41))
    assert [(w.w, w.n, w.t) for w in got] == [(view, 41, "h")]
    assert len(qviews(rig)) == to_server, "ответ на круг резерва ушёл и своему серверу"
    rig.turn()
    assert len(d.d.sent) == probes, "опрос вызвал пробу"


def test_qask_of_the_own_server_is_answered_about_its_clone_by_the_config_channel_only(rig):
    rsv = _away(rig)
    before = len(qviews(rig))
    rig.word("qask", g=M.G, e=M.E, n=9)
    assert [(v["w"], v["target"], v["n"]) for v in qviews(rig)[before:]] == [("uns", "r", 9)]
    assert not [w for w in heard(rsv) if isinstance(w, QView)], "ответ своему серверу ушёл и резерву"


def test_qask_without_a_voter_is_not_answered(rig):
    rsv = _bare(rig)
    assert _said(rsv, QAsk(l="a", g=M.G, e=M.E, n=3)) == []
    assert qviews(rig) == []


# ── эпоха в опросе ───────────────────────────────────────────────────────────
def test_the_epoch_of_the_round_is_taken_as_a_fact_before_the_answer(rig):
    """Кандидат решает под эпохой, которую назвал лидеру сам, а лидер умер, не донеся её до шлюза: `qtake` под ней
    встречает обязательство под прежней. Эпоха круга больше известной — факт до ответа: «нет» этого ответа —
    обязательство уже под ней, `qtake` под ней подтверждается, откат по `qrel` ниже неё не уходит."""
    rsv, _d = _pledged(rig)
    assert rig.votes().pledges[H].e == M.E
    assert _said(rsv, _take(1, e=M.E + 2)) == [QTakeNo(l="a", e=M.E + 2, n=1, why="lapsed")]
    got = _said(rsv, QAsk(l="a", g=M.G, e=M.E + 2, n=2))
    assert [(w.w, w.e, w.n) for w in got] == [("uns", M.E + 2, 2)], "ответ ушёл под прежней эпохой"
    assert rig.votes().e_known == M.E + 2, "эпоха круга не легла в запись фактом"
    assert rig.votes().pledges[H].e == M.E + 2, "«нет» ответа легло обязательством под прежней эпохой"
    assert _said(rsv, _take(3, e=M.E + 2)) == [QTakeOk(l="a", e=M.E + 2, n=3)]
    rsv.say(QRel(l="a", e=M.E + 2))
    rsv.sync()
    assert rig.api.vote().epoch == M.E + 2, "откат ушёл ниже эпохи, принятой из опроса"


@pytest.mark.parametrize("e", [0, M.E - 1, M.E])
def test_an_epoch_of_the_round_not_above_the_known_changes_nothing(rig, e):
    rsv, _d = _pledged(rig)
    commits: list[object] = []
    rig.st.kernel.on_commit(commits.append)
    got = _said(rsv, QAsk(l="a", g=M.G, e=e, n=4))
    assert [(w.w, w.e, w.n) for w in got] == [("uns", M.E, 4)]
    assert rig.api.vote().epoch == M.E and rig.votes().pledges[H].e == M.E
    assert commits == [], "круг опроса с известной эпохой переписал запись"


def test_an_epoch_of_the_round_too_far_ahead_is_not_taken_and_the_answer_goes(rig):
    rsv, _d = _pledged(rig)
    got = _said(rsv, QAsk(l="a", g=M.G, e=M.E + 1001, n=5))
    assert [(w.w, w.e, w.n) for w in got] == [("uns", M.E, 5)]
    assert rig.votes().e_known <= M.E and rig.votes().pledges[H].e == M.E


def test_the_epoch_of_the_round_reaches_the_voter_that_sees_the_server(rig):
    """Видящий лидера голосующий эпоху круга тоже принимает: ответ `see` несёт её, пробы идут под ней."""
    rsv, d = stage(rig)
    d.bring("see").dead()
    heard(rsv)
    got = _said(rsv, QAsk(l="a", g=M.G, e=M.E + 1, n=6))
    assert [(w.w, w.e, w.n) for w in got] == [("see", M.E + 1, 6)]
    assert H not in rig.votes().pledges, "«вижу» оставило обязательство"


def test_the_epoch_of_the_round_without_a_voter_goes_to_the_record(rig):
    """Голосующего ещё нет: ответа нет, а эпоха круга в записи — голосующий, созданный тактом, знает её."""
    rsv = _bare(rig)
    assert _said(rsv, QAsk(l="a", g=M.G, e=M.E + 3, n=3)) == []
    assert rig.votes().e_known == M.E + 3
    rig.qtick()
    assert rig.api.vote().epoch == M.E + 3


def test_the_epoch_of_the_round_of_the_own_server_is_taken_too(rig):
    """Опрос своего сервера о клоне (канал конфигурации) несёт эпоху тем же правилом."""
    _away(rig)
    known = qviews(rig)[-1]["e"]
    rig.word("qask", g=M.G, e=known + 2, n=9)
    assert [(v["w"], v["target"], v["e"], v["n"]) for v in qviews(rig)[-1:]] == [("uns", "r", known + 2, 9)]


# ── «забираю» по голосам ─────────────────────────────────────────────────────
def test_qtake_by_votes_is_confirmed_after_the_record_and_the_disk(rig):
    rsv, d = _pledged(rig)
    at_disk: list[int] = []
    rig.on_disk = lambda: at_disk.append(rig.votes().e_take)
    assert _said(rsv, _take(7)) == [QTakeOk(l="a", e=M.E, n=7)]
    assert at_disk == [M.E + 1], "в момент записи на диск поднятой эпохи в записи нет"
    assert sent(rig, "qtake_ok") == [], "ответ резерву ушёл и своему серверу"
    assert rig.api.vote().epoch == M.E + 1
    assert rig.votes().pledges[H].e == M.E, "«забираю» тронуло обязательство"
    assert _said(rsv, _take(8)) == [QTakeOk(l="a", e=M.E, n=8)], "повтор слова записавшему — снова подтверждение"
    assert rig.disk_calls == 2, "повтор подтверждён без записи на диск"
    n = len(d.at)
    for _ in range(80):
        if len(d.at) > n:
            break
        d.turn(0.5)
    assert d.probes()[-1].e == M.E + 1, "пробы после подтверждения идут под прежней эпохой"


def test_the_word_of_the_own_server_is_answered_by_the_config_channel_after_the_disk(rig):
    """Порядок «запись → диск → слово»: в момент записи на диск поднятая эпоха уже в записи, а слова ещё нет. `qtake`
    своего сервера — о клоне, ответ — каналом конфигурации, резерву — ничего."""
    rsv = _away(rig)
    at_disk: list[tuple[int, int]] = []
    rig.on_disk = lambda: at_disk.append((rig.votes().e_take, len(sent(rig, "qtake_ok"))))
    rig.word("qtake", e=M.E, n=3, how="vote")
    assert at_disk == [(M.E + 1, 0)]
    assert sent(rig, "qtake_ok") == [{"l": "a", "e": M.E, "n": 3}]
    assert not [w for w in heard(rsv) if isinstance(w, (QTakeOk, QTakeNo))]


def test_a_failed_disk_sync_sends_no_answer(rig):
    rsv, _d = _pledged(rig)

    def broken() -> None:
        raise OSError("DUMMY")
    rig.on_disk = broken
    assert _said(rsv, _take(7)) == [], "диск отказал, а слово ушло"
    rig.on_disk = None
    assert _said(rsv, _take(8)) == [QTakeOk(l="a", e=M.E, n=8)], "повтор после отказа диска не подтверждён"


@pytest.mark.parametrize(("case", "why"), [("seen", "seen"), ("no_pledge", "lapsed"), ("other_epoch", "lapsed"),
                                           ("term_out", "lapsed"), ("epoch", "epoch")])
def test_qtake_by_votes_is_refused_with_the_reason_and_writes_nothing(rig, case, why):
    rsv, d = stage(rig)
    e = M.E
    if case == "seen":
        d.bring("see")
    elif case != "no_pledge":
        d.until("uns")
    if case == "other_epoch":
        e = M.E + 1
    elif case == "term_out":
        d.run(Timing().pledge_s + 1)
    elif case == "epoch":
        e = M.E - 1
    heard(rsv)
    assert _said(rsv, _take(2, e=e)) == [QTakeNo(l="a", e=e, n=2, why=why)]              # type: ignore[arg-type]
    assert rig.votes().e_take == 0 and rig.disk_calls == 0 and rig.api.vote().epoch == M.E


def test_after_a_restart_between_the_record_and_the_answer_the_repeat_is_confirmed(rig):
    rsv, _d = _pledged(rig)
    assert _said(rsv, _take(7)) == [QTakeOk(l="a", e=M.E, n=7)]
    rig.restart()
    rsv = _bare(rig, "taking", 1)
    assert _said(rsv, _take(8)) == [QTakeOk(l="a", e=M.E, n=8)], "до первого такта — по записи"
    assert rig.disk_calls == 2
    rig.qtick()
    assert _said(rsv, _take(9)) == [QTakeOk(l="a", e=M.E, n=9)], "после создания голосующего — по машине"
    assert rig.disk_calls == 3


def test_qtake_by_votes_without_a_voter_and_without_a_record_is_refused(rig):
    rsv = _bare(rig)
    assert _said(rsv, _take(1)) == [QTakeNo(l="a", e=M.E, n=1, why="lapsed")]
    assert rig.votes().e_take == 0 and rig.disk_calls == 0


# ── «забираю» по коду и далёкая эпоха ────────────────────────────────────────
def test_qtake_by_code_raises_the_epoch_without_conditions_and_without_an_answer(rig):
    rsv, d = stage(rig)
    d.bring("see")
    heard(rsv)
    assert _said(rsv, _take(1, how="code")) == []
    assert rig.api.vote().epoch == M.E + 1 and rig.votes().e_take == M.E + 1
    assert rig.disk_calls == 0


def test_qtake_by_code_without_a_voter_is_recorded(rig):
    rsv = _bare(rig)
    assert _said(rsv, _take(1, how="code")) == []
    assert rig.votes().e_take == M.E + 1
    rig.qtick()
    assert rig.api.vote().epoch == M.E + 1


@pytest.mark.parametrize("how", ["vote", "code"])
def test_qtake_under_a_far_epoch_gets_neither_an_answer_nor_a_record(rig, how):
    rsv, _d = _pledged(rig)
    assert _said(rsv, _take(1, e=M.E + 1000, how=how)) == []
    assert rig.votes().e_take == 0 and rig.api.vote().epoch == M.E and rig.disk_calls == 0


# ── откаты ───────────────────────────────────────────────────────────────────
def test_qrel_returns_the_epoch_to_the_fact_and_leaves_the_pledge(rig):
    rsv, d = _pledged(rig)
    _said(rsv, _take(7))
    _said(rsv, QRel(l="a", e=M.E + 5))
    assert rig.api.vote().epoch == M.E + 1 and rig.votes().e_take == M.E + 1, "qrel чужой эпохи что-то снял"
    _said(rsv, QRel(l="a", e=M.E))
    assert rig.api.vote().epoch == M.E and rig.votes().e_take == 0
    assert rig.votes().pledges[H].e == M.E, "qrel снял запись обязательства"
    d.live(pending=False).until("see")
    assert d.probes()[-1].w == "held", "qrel снял обязательство"


def test_qrel_without_a_voter_drops_only_the_record_of_its_epoch(rig):
    rsv, _d = _pledged(rig)
    _said(rsv, _take(7))
    rig.restart()
    rsv = _bare(rig, "taking", 1)
    _said(rsv, QRel(l="a", e=M.E + 5))
    assert rig.votes().e_take == M.E + 1, "qrel чужой эпохи снял запись"
    _said(rsv, QRel(l="a", e=M.E))
    assert rig.votes().e_take == 0
    rig.qtick()
    assert rig.api.vote().epoch == M.E


@pytest.mark.parametrize(("state", "left"), [("idle", 0), ("taking", 1)])
def test_state_idle_drops_the_raised_epoch_and_taking_keeps_it(rig, state, left):
    rsv, _d = _pledged(rig)
    _said(rsv, _take(7))
    rsv.say(GwState(state=state, move=left))
    rsv.sync()
    assert rig.api.vote().epoch == M.E + left
    assert rig.votes().e_take == (M.E + 1 if left else 0)
    rig.restart()
    rig.qtick()
    assert rig.api.vote().epoch == M.E + left, "перезапуск вернул снятую эпоху (или потерял живую)"


# ── новая сессия гостевого канала ────────────────────────────────────────────
@pytest.mark.parametrize("view", ["see", "uns", "sus", "new"])
def test_a_new_guest_session_hears_the_view_first_only_when_it_is_see_or_uns(rig, view):
    _rsv, d = stage(rig, guest=False)
    d.bring(view).dead()
    rsv = _bare(rig)
    rig.qtick()
    got = [(w.w, w.n, w.t) for w in heard(rsv) if isinstance(w, QView)]
    assert got == ([(view, None, "h")] if view in ("see", "uns") else [])


# ── клон ─────────────────────────────────────────────────────────────────────
def test_the_view_of_the_clone_is_told_by_its_change_to_the_own_server_only(rig):
    """Резерв цель не различает: взгляд о клоне, ушедший ему, он принял бы за взгляд о сервере."""
    rig.put(M.section(state="away", move=5))
    rsv = rig.guest()
    rsv.say(GwState(state="serving", move=5))
    rsv.sync()
    rig.qput()
    rig.qtick()
    Drive(rig, addr=M.R_ADDR, resp=M.R_RESP, r="follow")
    told: list = []
    for _ in range(160):
        told += [w for w in heard(rsv) if isinstance(w, QView)]
        if any(v["target"] == "r" and v["w"] == "uns" for v in qviews(rig)):
            break
        rig.turn(0.5)
    else:
        raise AssertionError("подготовка: голосующий клона не сказал «не вижу»")
    told += [w for w in heard(rsv) if isinstance(w, QView)]
    assert [w for w in told if w.t == "r"] == [], "взгляд о клоне ушёл резерву"


def test_an_epoch_in_the_reply_of_the_clone_goes_to_the_voter_of_the_server(rig):
    """Клон ответил под новой эпохой — факт линии: пробы к своему серверу несут её же, иначе основа на прежней
    эпохе набирала бы «да» этого шлюза."""
    _away(rig)
    h = Drive(rig)
    assert h.probes()[-1].e == M.E, "подготовка: пробы к серверу — под эпохой раздела"
    Drive(rig, addr=M.R_ADDR, resp=M.R_RESP, e=M.E + 1, r="follow").live()
    n = len(h.probes())
    for _ in range(120):
        if len(h.probes()) > n:
            break
        rig.turn(0.5)
    assert h.probes()[-1].e == M.E + 1, "эпоха из ответа клона не дошла до голосующего сервера"
    assert rig.votes().e_known == M.E + 1
