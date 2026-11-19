"""Клиент гостевого канала (`gw.reserve.guest`) против подставного резерва над настоящим проводом: куда звонит,
`hello` с нонсом, нонс резерва из его первого слова, в простое ни байта, `ping`/`pong`, незнакомый вид — пропуск,
порча известного слова и чужой нонс — конец сессии; кворум через гостевой канал (`qask`, `qneed` → `qshare`,
обязательство «нет», точка прежнего поколения).

Цена ошибки: клиент, болтающий в простое, — маячок в туннеле; клиент, принявший слово чужой сессии, — повтор
старого `state` открывает пересылку; точка, отданная при «вижу», — кворум, собранный на живом сервере.
"""
from __future__ import annotations

import logging

from awgbot.agent.wire import envelope
from awgbot.agent.wire.pair import guest
from awgbot.agent.wire.quorum.words import QAsk, QNeed, QRel, QShare, QView
from awgbot.proto.release import LINE as REL_LINE, VERSION

from . import _make as M
from ._vote import answer_last, see, unseen

AT = "2026-01-15T12:00:00+03:00"


def _open(rig, **kw):
    rig.put(**kw)
    rsv = rig.guest()
    rsv.say(guest.GwState(state="idle", move=0, e=M.E))
    return rsv


def test_the_client_dials_the_zone_side_on_the_port_of_the_section(rig):
    rig.put()
    rig.guest()
    assert rig.net.dials[0] == (M.ZONE_SIDE, M.CHAN)


def test_without_a_port_in_the_section_the_setting_is_used(make_rig):
    rig = make_rig(settings={"app.gateway.guest_channel_port": 9100})
    rig.put(M.section(chan=0))
    rig.guest()
    assert rig.net.dials[0] == (M.ZONE_SIDE, 9100)


def test_hello_names_the_slot_the_release_and_carries_a_valid_nonce(rig):
    rig.put()
    rsv = rig.guest()
    assert rsv.hello is not None and rsv.hello.slot == M.SLOT
    assert (rsv.hello.version, rsv.hello.line) == (VERSION, REL_LINE)
    assert len(envelope.nonce_from(rsv.hello_raw["nonce"])) == envelope.NONCE_BYTES


def test_without_the_section_the_client_does_not_dial(rig):
    rig.start_task("gw.reserve.guest")
    rig.tick()
    rig.tick(60)
    assert rig.net.dials == [], "пары нет — гостевому каналу звонить некуда"


def test_the_channel_is_silent_for_an_hour_of_idle(rig):
    """В простое ни байта: живой линк (счётчик растёт) — ни проб, ни слов; барьер `ping` показывает, что до `pong`
    шлюз не прислал ничего."""
    rsv = _open(rig)
    for _ in range(12):
        rig.tick(300)
    assert rsv.sync() == [], "клиент говорил в простое"


def test_a_ping_of_the_reserve_gets_a_pong_with_the_same_nonce(rig):
    rsv = _open(rig)
    rsv.say(guest.GwPing(n="0123456789abcdef"))
    word = rsv.read_word()
    assert isinstance(word, guest.GwPong) and word.n == "0123456789abcdef"


def test_a_silent_reserve_link_is_probed_by_ping_over_the_channel(rig):
    rsv = _open(rig)
    rsv.sync()
    rig.tick()
    rig.scene.alive = False
    for _ in range(9):
        rig.tick(5)
    word = rsv.read_word()
    assert isinstance(word, guest.GwPing), "подозрение — проба по каналу"
    rsv.say(guest.GwPong(n=word.n))
    rsv.sync()
    rig.tick(5)
    assert rig.api.link().seen == "ok", "pong со своим нонсом — признак жизни"


def test_the_suspect_setting_moves_the_moment_of_the_probe(make_rig):
    rig = make_rig(settings={"app.gateway.reserve_suspect_seconds": 10})
    rsv = _open(rig)
    rsv.sync()
    rig.tick()
    rig.scene.alive = False
    for _ in range(3):
        rig.tick(5)
    assert isinstance(rsv.read_word(), guest.GwPing), "подозрение — по настройке (10 с), а не по умолчанию"


def test_an_unknown_kind_of_the_reserve_is_skipped_and_the_session_lives(rig):
    rsv = _open(rig)
    rsv.say_raw("rfuture", {"x": 1})
    rsv.say_raw("rfuture", {"x": 2})
    assert rsv.sync() == [], "после незнакомого слова сессия жива"


def test_an_unknown_kind_goes_to_the_journal_once_per_session(rig, caplog):
    """Незнакомый вид — строка журнала раз на вид за сессию, а не на каждое слово."""
    caplog.set_level(logging.INFO, logger="awgbot.agent.gw.reserve")
    rsv = _open(rig)
    for kind in ("rfuture", "rfuture", "rnext"):
        rsv.say_raw(kind, {"x": 1})
    rsv.sync()
    said = [r for r in caplog.records if "rfuture" in r.getMessage() or "rnext" in r.getMessage()]
    assert len(said) == 2, [r.getMessage() for r in said]


def test_a_known_word_with_a_broken_body_ends_the_session(rig):
    rsv = _open(rig)
    rsv.sync()
    rsv.say_raw("state", {"state": "serving"})
    assert rsv.closed_by_gateway(), "известное слово не по форме — сессия рвётся"


def test_the_first_word_of_the_reserve_without_its_nonce_ends_the_session(rig):
    rig.put()
    rsv = rig.guest()
    rsv.nonce_field = ""
    rsv.say(guest.GwState(state="idle", move=0, e=M.E))
    assert rsv.closed_by_gateway(), "первое слово резерва без нонса принято"


def test_a_word_signed_with_another_nonce_is_refused(rig):
    """Повтор из прошлой сессии (подписан не нонсом шлюза) не принимается: пересылка по нему не открывается."""
    rsv = _open(rig)
    rsv.sync()
    rsv.say_signed(guest.GwState(state="serving", move=7, reason="dead", e=M.E), envelope.new_nonce())
    rig.auth.answer = (M.RSV_IP,)
    closed = rsv.closed_by_gateway()
    rig.tick()
    assert closed and rig.api.link().open is False


def test_an_unreachable_reserve_does_not_break_the_module(rig):
    rig.net.refuse_dial = True
    rig.put()
    rig.start_task("gw.reserve.guest")
    rig.net.wait_dial(1)
    rig.tick()
    assert rig.api.link() is not None


# ── кворум через гостевой канал ──────────────────────────────────────────────
def test_qask_while_not_seeing_is_answered_with_uns_at_once(rig):
    rsv = _open(rig)
    rig.qput()
    rig.probes()
    unseen(rig)
    rsv.sync()
    rsv.say(QAsk(l="a", g=M.G))
    words = rsv.sync()
    views = [w for w in words if isinstance(w, QView)]
    assert views and views[-1].w == "uns"


def _pledged(rig):
    """Голосующий сказал кандидату (резерву) «не вижу» — обязательство «нет» под этой эпохой."""
    rsv = _open(rig)
    rig.qput()
    rig.probes()
    unseen(rig)
    rsv.sync()
    rsv.say(QAsk(l="a", g=M.G))
    rsv.sync()
    return rsv


def _last_probe(rig) -> str:
    return rig.dgram(M.H_ADDR).probes(M.H_RESP)[-1].w


def test_saying_uns_to_the_candidate_holds_later_probes_and_survives_a_restart(rig):
    """Обязательство «нет»: сказав «не вижу» кандидату, голосующий в пробах шлёт `held`, а не `see`, — и после
    перезапуска (взгляд после перезапуска складывается заново, обязательство — с диска)."""
    _pledged(rig)
    see(rig)
    rig.qtick(16)
    assert _last_probe(rig) == "held"
    rig.restart()
    rig.probes()
    see(rig)
    rig.qtick(16)
    assert _last_probe(rig) == "held", "обязательство «нет» потеряно перезапуском"


def test_the_pledge_term_runs_on_the_monotonic_clock_not_the_host_clock(rig):
    """Скачок часов хоста вперёд дальше срока обязательства (600 с) его не снимает: в живом процессе срок — по
    монотонным часам; по ним же он и кончается."""
    _pledged(rig)
    see(rig)
    rig.jump_host_clock(seconds=900)
    for _ in range(3):
        rig.qtick(16)
        answer_last(rig)
    assert _last_probe(rig) == "held", "скачок часов хоста укоротил обязательство"
    for _ in range(40):
        rig.qtick(16)
        answer_last(rig)
    assert _last_probe(rig) == "see", "по монотонным часам обязательство не кончилось"


def test_qrel_of_the_candidate_lifts_the_pledge(rig):
    rsv = _open(rig)
    rig.qput()
    rig.probes()
    unseen(rig)
    rsv.sync()
    rsv.say(QAsk(l="a", g=M.G))
    rsv.sync()
    rsv.say(QRel(l="a", e=M.E))
    rsv.sync()
    see(rig)
    assert rig.api.vote().view == "see"


def test_qneed_while_not_seeing_gives_the_point_of_that_generation(rig):
    rsv = _open(rig)
    rig.qput()
    rig.probes()
    unseen(rig)
    rsv.sync()
    rsv.say(QNeed(l="a", q_gen=2, since=AT, qf=M.QF))
    shares = [w for w in rsv.sync() if isinstance(w, QShare)]
    assert len(shares) == 1 and (shares[0].q_gen, shares[0].x, shares[0].y) == (2, 3, M.POINT_Y)
    assert rig.api.vote().share is True
    assert rig.qput(M.qsection()).changed is False and rig.api.vote().share is True, \
        "отметка отданной точки пережила тот же документ"


def test_qneed_while_seeing_gives_nothing(rig):
    rsv = _open(rig)
    rig.qput()
    rig.probes()
    see(rig)
    rsv.sync()
    rsv.say(QNeed(l="a", q_gen=2, since=AT, qf=M.QF))
    assert not [w for w in rsv.sync() if isinstance(w, QShare)], "точка отдана при «вижу»"


def test_qneed_of_another_generation_gives_nothing(rig):
    rsv = _open(rig)
    rig.qput()
    rig.probes()
    unseen(rig)
    rsv.sync()
    rsv.say(QNeed(l="a", q_gen=5, since=AT, qf=M.QF))
    assert not [w for w in rsv.sync() if isinstance(w, QShare)]


def test_the_point_of_the_previous_generation_lives_until_the_next_change(rig):
    rsv = _open(rig)
    rig.qput(q_gen=2, y="ab" * 16)
    rig.qput(q_gen=3, y="ef" * 16)
    rig.probes()
    unseen(rig)
    rsv.sync()
    rsv.say(QNeed(l="a", q_gen=2, since=AT, qf=M.QF))
    shares = [w for w in rsv.sync() if isinstance(w, QShare)]
    assert shares and shares[0].y == "ab" * 16, "точка прежнего поколения не отдана после смены многочлена"
    rig.qput(q_gen=4, y="12" * 16)
    rsv.say(QNeed(l="a", q_gen=2, since=AT, qf=M.QF))
    assert not [w for w in rsv.sync() if isinstance(w, QShare)], "живёт только одно прежнее поколение"


def test_the_reply_of_the_clone_is_never_told_as_a_view_of_the_server(rig):
    rsv = _open(rig, state="away", move=5)
    rig.qput()
    rig.probes()
    rig.tick()
    rig.dgram(M.H_ADDR)
    for _ in range(6):
        rig.qtick(16)
        answer_last(rig, r="follow", to=M.R_RESP, addr=M.R_ADDR)
    views = [w for w in rsv.sync() if isinstance(w, QView)]
    assert all(v.t == "r" or v.w != "see" for v in views), f"взгляд на клон ушёл как взгляд на сервер: {views}"
