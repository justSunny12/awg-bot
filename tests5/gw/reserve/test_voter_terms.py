"""Сроки голосующего шлюза: шкала обнаружения оборотами задачи зондов (такт для неё не нужен), ожидание задачи,
запасной путь тактом, обязательство «нет» (срок по монотонным часам, на диске — только эпоха), раздел без цифр лидера.

Цена ошибки: шкала, привязанная к такту 5 с, — «не вижу» на 15-й секунде вместо 11-й, и лидер огорожен раньше, чем
кандидат получил голоса; задача, ждущая дольше срока, — то же; холостой круг — ядро процессора в ноль; обязательство
по часам стены — скачок часов хоста снимает его раньше срока (шлюз скажет лидеру «вижу», уже сказав кандидату «нет»)
или держит без конца; умолчания вместо цифр лидера — голосующий считает не той шкалой, что лидер.
"""
from __future__ import annotations

from dataclasses import asdict, replace

import pytest

from awgbot.agent.quorum.model import Timing
from awgbot.agent.wire.pair.guest import GwState
from awgbot.agent.wire.quorum.words import QAsk, QTake, QTakeNo, QTakeOk, QView

from . import _make as M
from ._peer import reply_to
from ._vote import Drive, heard, qviews, stage

H = "awgqah"                                     # зонд к своему серверу


def _planned(d: Drive) -> float:
    """До следующей плановой пробы; ответ — её момент."""
    n = len(d.at)
    for _ in range(60):
        d.turn(0.5)
        if len(d.at) > n:
            return d.at[n]
    raise AssertionError("плановая проба не ушла за 30 с")


def _views_to(rsv) -> list[QView]:
    return [w for w in heard(rsv) if isinstance(w, QView)]


# ── шкала ────────────────────────────────────────────────────────────────────
def test_the_scale_runs_by_the_turns_of_the_task_without_a_single_tick(rig):
    """Плановая проба в t без ответа: пропуск (`sus`) в t + 3, две досылки, «не вижу» ровно в t + 11 — оборотами
    задачи, без единого такта после создания голосующего. Пропуск словом не говорится; «не вижу» — резерву и своему
    серверу, без номера круга."""
    rsv, d = stage(rig)
    d.live().until("see")
    heard(rsv)
    said = len(qviews(rig))
    t = _planned(d.dead())
    n = len(d.at)
    assert d.probes()[-1].w == "see"
    seen: dict[float, tuple[str | None, int]] = {}
    for half in range(1, 23):
        d.turn(0.5)
        seen[half / 2] = (d.view(), len(d.at) - n)
        if half == 21:
            assert not _views_to(rsv) and len(qviews(rig)) == said, "пропуск ответа сказан словом"
            assert rig.votes().views[H].w == "sus", "пропуск не отмечен в записи"
    assert rig.mono() == pytest.approx(t + 11)
    assert (seen[2.5][0], seen[3.0][0]) == ("see", "sus"), f"пропуск — не в t + 3: {seen}"
    assert (seen[10.5][0], seen[11.0][0]) == ("sus", "uns"), f"«не вижу» — не в t + 11: {seen}"
    assert (seen[2.5][1], seen[4.0][1], seen[8.0][1], seen[10.5][1]) == (0, 1, 2, 2), f"досылки: {seen}"
    assert [p.w for p in d.probes()[n:n + 2]] == ["sus", "sus"], "досылка несёт взгляд до неё"
    assert [(w.w, w.n, w.t) for w in _views_to(rsv)] == [("uns", None, "h")]
    assert [(v["w"], v.get("n")) for v in qviews(rig)[said:]] == [("uns", None)]


def test_a_reply_to_the_resend_brings_see_back_with_a_probe_in_the_same_turn(rig):
    """Одиночная потеря пакета: ответ на досылку возвращает «вижу», и подтверждающая проба с `see` уходит тем же
    оборотом — не ждёт плановой."""
    _rsv, d = stage(rig, guest=False)
    d.live().until("see")
    t = _planned(d.dead())
    n = len(d.at)
    while len(d.at) == n:
        d.turn(0.5)
        assert rig.mono() < t + 6, "досылки нет"
    assert d.view() == "sus" and d.probes()[-1].w == "sus"
    d.d.feed(reply_to(d.probes()[-1], e=M.E))
    d.turn()
    assert d.view() == "see"
    assert len(d.at) == n + 2 and d.probes()[-1].w == "see", "подтверждающая проба не ушла тем же оборотом"
    assert d.at[-1] - t < Timing().probe_s * 0.6, "это плановая проба, а не подтверждающая"


def test_the_task_waits_no_longer_than_the_nearest_deadline_and_never_idles(rig):
    _rsv, d = stage(rig, guest=False)
    d.live().until("see")
    _planned(d.dead())                                   # ближайший срок — пропуск ответа через 3 с
    assert d.turn() == pytest.approx(1.0), "срок дальше шага — ждать шаг"
    assert d.turn(2.25) == pytest.approx(0.75), "срок ближе шага — ждать до срока"
    assert d.turn(0.75) == pytest.approx(0.0, abs=1e-6), "срок пришёл — не ждать"
    assert d.view() == "sus", "срок исполнен тем же оборотом"
    assert d.turn() > 0, "после оборота срок не позже «сейчас» — холостой круг"


def test_without_the_task_the_tick_runs_the_deadlines(rig):
    """Запасной путь: задача зондов не поднята — сроки исполняет такт."""
    rig.qput()
    rig.qtick()
    sock = [x for x in rig.net.by_addr(M.H_ADDR) if not x.closed][-1]
    for _ in range(8):
        rig.qtick(5)
        if rig.api.vote().view == "uns":
            break
    assert rig.api.vote().view == "uns"
    assert len(sock.probes(M.H_RESP)) >= 3, "досылок тактом не было"
    assert [v["w"] for v in qviews(rig)] == ["uns"]


# ── обязательство «нет» ──────────────────────────────────────────────────────
@pytest.mark.parametrize("again", [False, True])
def test_the_pledge_holds_the_probes_for_its_term_from_the_last_no(rig, again):
    """Сказав кандидату «не вижу» (по смене взгляда и ответом на круг), голосующий в пробах шлёт `held`, когда
    «вижу» вернулось; срок — 30 с от последнего «нет»; он вышел — проба с `see` сразу, не с плановой, и запись
    обязательства снята."""
    rsv, d = stage(rig)
    u = d.until("uns")
    assert asdict(rig.votes().pledges[H]) == {"e": M.E}, "запись обязательства — только эпоха"
    if again:
        d.run(20)
        rsv.say(QAsk(l="a", g=M.G, e=M.E, n=5))
        assert [(w.w, w.n) for w in _views_to(rsv) if w.n is not None] == [("uns", 5)]
    else:
        d.run(2)
    d.live(pending=False)
    end = u + (50 if again else 30)
    if again:
        d.run(u + 45 - rig.mono())
        assert d.view() == "see" and d.probes()[-1].w == "held", "второе «нет» срок не продлило"
    d.run(end - 0.5 - rig.mono())
    assert d.view() == "see" and d.probes()[-1].w == "held", "обязательство не держит пробы до срока"
    assert H in rig.votes().pledges
    n = len(d.at)
    d.turn(0.5)
    assert len(d.at) > n and d.probes()[n].w == "see", "срок вышел, а пробы с `see` нет"
    assert d.at[n] == pytest.approx(end) and d.at[n] - d.at[n - 1] != pytest.approx(Timing().probe_s), \
        "проба с `see` ждала плановой"
    assert H not in rig.votes().pledges, "запись обязательства не снята"


def test_a_repeated_no_under_the_same_epoch_commits_nothing(rig):
    rsv, d = stage(rig)
    d.until("uns")
    heard(rsv)
    commits: list[object] = []
    rig.st.kernel.on_commit(commits.append)
    rsv.say(QAsk(l="a", g=M.G, e=M.E, n=6))
    assert [w.w for w in _views_to(rsv)] == ["uns"]
    assert commits == [], "повторное «нет» под той же эпохой переписало запись"


@pytest.mark.parametrize("jump", [None, ("before", 3600), ("before", -3600), ("after", 3600), ("after", -3600)])
def test_after_a_restart_the_pledge_runs_its_full_term_whatever_the_host_clock(rig, jump):
    """Перезапуск агента на 25-й секунде обязательства: ещё полные 30 с от старта (момент «нет» на диске не хранится).
    Скачок часов хоста на час в любую сторону, до перезапуска или после, срок не меняет."""
    _rsv, d = stage(rig, guest=False)
    d.until("uns")
    d.run(10)
    if jump and jump[0] == "before":
        rig.jump_host_clock(seconds=jump[1])
    d.run(15)
    rig.restart()
    rig.qtick()
    start = rig.mono()
    d = Drive(rig).live()
    d.run(5)
    if jump and jump[0] == "after":
        rig.jump_host_clock(seconds=jump[1])
    d.run(24.5)
    assert d.view() == "see" and d.probes()[-1].w == "held", "после перезапуска обязательство кончилось раньше срока"
    n = len(d.at)
    d.turn(0.5)
    assert rig.mono() == pytest.approx(start + 30)
    assert len(d.at) > n and d.probes()[n].w == "see", "обязательство держится дольше полного срока от старта"
    assert H not in rig.votes().pledges


def test_a_pledge_under_an_epoch_behind_the_fact_is_dropped_at_the_start(rig):
    _rsv, d = stage(rig, guest=False)
    d.until("uns")
    rig.word("qstate", e=M.E + 1, holder="peer", r="holder")
    assert H in rig.votes().pledges, "подготовка: запись ещё лежит (шаг машины не пришёл)"
    rig.restart()
    rig.qtick()
    assert H not in rig.votes().pledges, "запись под эпохой меньше факта пережила старт"
    d = Drive(rig, e=M.E + 1).live()
    d.until("see")
    assert d.probes()[-1].w == "see"


# ── раздел без цифр лидера ───────────────────────────────────────────────────
FULL = Timing().digits().to_dict()
NO_DIGITS = {"empty": {}, "missing": {k: v for k, v in FULL.items() if k != "pledge_seconds"},
             "extra": {**FULL, "future_seconds": 5}, "not_int": {**FULL, "probe_seconds": "15"},
             # провод отдаёт не целое нулём: цифры по форме есть, но не сходятся
             "probe_zero": {**FULL, "probe_seconds": 0}, "pledge_zero": {**FULL, "pledge_seconds": 0},
             "unsound": {**FULL, "up_seconds": FULL["yes_window_seconds"]}}


@pytest.mark.parametrize("case", sorted(NO_DIGITS))
def test_a_section_without_the_digits_of_the_leader_is_taken_but_the_gateway_does_not_vote(rig, case):
    rig.put()
    rsv = rig.guest()
    rsv.say(GwState(state="idle", move=0))
    rsv.sync()
    put = rig.api.quorum_put(replace(M.qsection(), timing=NO_DIGITS[case]))
    assert put.changed is True and put.note == "up", "раздел без цифр не принят"
    for _ in range(4):
        rig.qtick(5)
    socks = [x for x in rig.net.by_addr(M.H_ADDR) if not x.closed]
    assert rig.host.calls_of("zone.quo_up") and len(socks) == 1, "зонд и сокет по разделу не стоят"
    for _ in range(40):
        rig.turn(1)
    assert socks[0].sent == [], "проба без цифр лидера"
    vote = rig.api.vote()
    assert (vote.voting, vote.view, vote.since) == (False, "new", None)
    assert rig.api.snapshot()[1].w == "", "взгляд в снимке не пуст"
    rsv.say(QAsk(l="a", g=M.G, e=M.E, n=1))
    rsv.say(QTake(l="a", e=M.E, n=2, how="vote"))
    got = [w for w in rsv.sync() if isinstance(w, (QView, QTakeOk, QTakeNo))]
    assert got == [QTakeNo(l="a", e=M.E, n=2, why="lapsed")], "на опрос — молчание, на «забираю» — отказ"
    rig.qput(M.qsection())
    rig.qtick()
    assert rig.api.vote().voting is True, "цифры пришли, а голосующего нет"
    for _ in range(4):
        rig.turn(1)
    assert socks[0].probes(M.H_RESP), "цифры пришли, а проб нет"


def test_digits_gone_from_the_section_take_the_voter_away_at_once(rig):
    """Раздел без цифр пришёл голосующему шлюзу: голосующий снят тем же приёмом, не тактом — оборот задачи пробу
    больше не шлёт; записанный прежде взгляд — не голос: ни в строке панели, ни в снимке серверу."""
    _rsv, d = stage(rig)
    d.live().until("see")
    assert rig.votes().views[H].w == "see", "подготовка: взгляд записан"
    d.dead()
    n = len(d.probes())
    rig.api.quorum_put(replace(M.qsection(), timing={}))
    for _ in range(40):
        rig.turn(1)
    assert len(d.probes()) == n, "проба после раздела без цифр — до такта"
    vote = rig.api.vote()
    assert (vote.voting, vote.view, vote.since) == (False, "new", None)
    snap = rig.api.snapshot()[1]
    assert (snap.w, snap.since) == ("", ""), "записанный взгляд ушёл в снимок как голос"
