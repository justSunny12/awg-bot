"""Голосующий шлюза: раздел `quorum` (зонды, цифры, точка), слова `q*` своего сервера портом `Part`, эпоха (факт и
поднятая по `qtake` — врозь, скачок дальше 1 000 не принимается), `qview` — только при смене взгляда и без `le`.

Цена ошибки: эпоха, поднятая по `qtake` и не откатившаяся по `qrel`, — пробы шлюза идут под эпохой, которой у
лидера нет, и вернувшийся сервер теряет голос; `qview` на каждом ответе — шум в канале и ложные «сменился взгляд»
у кандидата; цифры не те, что у лидера, — голосующий говорит «не вижу» раньше, чем лидер огораживается.
"""
from __future__ import annotations

import pytest

from awgbot.agent.quorum.model import Timing
from awgbot.agent.wire.quorum.words import QKINDS

from . import _make as M
from ._vote import answer_last, see, unseen

SERVER_Q = {"qask", "qtake", "qrel", "qneed", "qpause", "qstate"}
QVIEW_FIELDS = {"l", "g", "w", "since", "e", "target", "i"}


def _qviews(rig) -> list[dict]:
    return [dict(c["body"]) for c in rig.channel.calls_of("send") if c["kind"] == "qview"]


# ── порт Part ────────────────────────────────────────────────────────────────
def test_the_part_takes_the_quorum_words_of_the_server_and_all_of_them_are_urgent(rig):
    part = rig.part()
    assert part.name() == "gw.reserve"
    assert SERVER_Q <= set(part.words()), f"слова кворума своего сервера: {sorted(part.words())}"
    assert SERVER_Q <= set(part.urgent()), "слова q* — мимо очереди обработки (срочно)"
    assert part.port() is None
    assert "qview" not in part.words(), "qview — слово шлюза, а не сервера"


def test_opened_and_closed_of_the_session_break_nothing(rig):
    from awgbot.agent.gw.channel.model import Server
    rig.qput()
    part = rig.part()
    part.opened(Server(role="active", carries=True, standby=False, slot_name="gw", version="5.0.0", bot="",
                       bot_name="", lan_virtual=()))
    part.closed()
    assert rig.api.vote() is not None


# ── раздел quorum ────────────────────────────────────────────────────────────
def test_the_quorum_section_raises_the_probe_and_the_vote_appears(rig):
    put = rig.qput()
    assert put.changed is True and put.note == ""
    ups = rig.host.calls_of("zone.quo_up")
    assert ups and all(a["env"].role == "gateway" for a in ups), "зонды — стороны шлюза"
    assert M.H_ADDR in {a["probe"].addr for a in ups}, "зонд к своему серверу поднят"
    vote = rig.api.vote()
    assert vote is not None and vote.epoch == M.E and vote.view == "new"


def test_the_same_quorum_section_changes_nothing(rig):
    rig.qput()
    assert rig.qput().changed is False


def test_no_quorum_section_takes_the_probes_down_and_the_vote_away(rig):
    rig.qput()
    put = rig.api.quorum_put(None)
    assert put.changed is True
    assert {"zone.quo_wipe", "zone.quo_down"} & set(rig.host.ops())
    assert rig.api.vote() is None


def test_a_gateway_outside_the_members_has_no_vote(rig):
    rig.put()
    rig.qput(members=("a", "b", "a4", "a5"))
    assert rig.api.vote() is None


def test_probes_that_did_not_come_up_are_said_in_the_put(rig):
    rig.host.reset("zone.quo_up").answer("zone.quo_up", M.ran(why="netns", text="DUMMY netns"))
    put = rig.qput()
    assert put.note == "probes_failed" and put.changed is True


# ── цифры ────────────────────────────────────────────────────────────────────
def test_without_digits_in_the_section_the_voter_counts_with_the_constant_timing(rig):
    assert Timing().no_s == 45
    rig.qput()
    rig.probes()
    rig.dgram(M.H_ADDR)
    for _ in range(10):
        rig.qtick(5)
    assert rig.api.vote().view == "uns", "без ответов дольше 45 с — «не вижу» по постоянным цифрам"


def test_digits_of_the_section_win_over_the_constants(rig):
    digits = Timing(no_s=120).digits().to_dict()
    rig.qput(timing=digits)
    rig.probes()
    rig.dgram(M.H_ADDR)
    for _ in range(14):
        rig.qtick(5)
    assert rig.api.vote().view != "uns", "цифры лидера (120 с) — «не вижу» раньше срока лидера"
    for _ in range(12):
        rig.qtick(5)
    assert rig.api.vote().view == "uns"


def test_an_unsent_probe_is_not_the_silence_of_the_leader(rig):
    """Сокет зонда не открылся — своя слепота, а не молчание лидера: «не вижу» не наступает."""
    rig.host.reset("net.socket").refuse("net.socket", "failed", why="no_ns", detail="DUMMY")
    rig.qput()
    rig.probes()
    for _ in range(40):
        rig.qtick(5)
    assert rig.api.vote().view != "uns"


# ── эпоха ────────────────────────────────────────────────────────────────────
def test_qtake_raises_the_epoch_and_qrel_rolls_it_back_to_the_fact(rig):
    rig.qput()
    rig.word("qtake", e=M.E + 1)
    assert rig.api.vote().epoch == M.E + 1
    rig.word("qrel", e=M.E + 1)
    assert rig.api.vote().epoch == M.E, "поднятая по qtake эпоха — назад к факту"


def test_an_epoch_confirmed_by_the_responder_is_not_rolled_back(rig):
    rig.qput()
    rig.probes()
    see(rig, e=M.E + 2)
    assert rig.api.vote().epoch == M.E + 2, "подготовка: эпоха ответа принята фактом"
    rig.word("qtake", e=M.E + 3)
    rig.word("qrel", e=M.E + 3)
    assert rig.api.vote().epoch == M.E + 2, "откат ушёл ниже факта"


def test_qstate_raises_the_known_epoch_as_a_fact(rig):
    rig.qput()
    rig.word("qstate", e=M.E + 4, holder="peer", r="holder")
    rig.word("qrel", e=M.E + 4)
    assert rig.api.vote().epoch == M.E + 4


def test_a_far_epoch_from_a_word_is_not_taken(rig):
    rig.qput()
    rig.word("qtake", e=M.E + 1001)
    assert rig.api.vote().epoch == M.E, "скачок дальше 1 000 — не принят"
    rig.word("qtake", e=M.E + 5)
    assert rig.api.vote().epoch == M.E + 5


def test_the_rollback_survives_a_restart_between_qtake_and_qrel(rig):
    rig.qput()
    rig.word("qtake", e=M.E + 1)
    rig.restart()
    assert rig.api.vote().epoch == M.E + 1
    rig.word("qrel", e=M.E + 1)
    assert rig.api.vote().epoch == M.E, "после перезапуска поднятая эпоха откатывается как прежде"


def test_a_quorum_word_with_an_unknown_field_is_still_taken(rig):
    """Слова `q*` терпимы к незнакомому полю: сервер более нового выпуска той же линии голоса не теряет."""
    rig.qput()
    rig.word("qtake", e=M.E + 2, future_field="x")
    assert rig.api.vote().epoch == M.E + 2


def test_a_word_of_another_line_is_ignored(rig):
    rig.qput()
    rig.part().words()["qtake"]({"l": "b", "e": M.E + 3})
    assert rig.api.vote().epoch == M.E


# ── qview своему серверу ─────────────────────────────────────────────────────
def test_qview_goes_once_per_change_of_the_view_and_without_le(rig):
    rig.qput()
    rig.probes()
    unseen(rig)
    views = _qviews(rig)
    assert [v["w"] for v in views] == ["uns"], f"смена взгляда — одно слово: {views}"
    assert set(views[0]) <= QVIEW_FIELDS and "le" not in views[0]
    for _ in range(10):
        rig.qtick(5)
    assert len(_qviews(rig)) == 1, "тот же взгляд сказан снова"


def test_a_new_epoch_in_the_reply_sends_no_qview(rig):
    rig.qput()
    rig.probes()
    see(rig)
    sent = len(_qviews(rig))
    for _ in range(3):
        rig.qtick(16)
        answer_last(rig, e=M.E + 1)
    assert rig.api.vote().epoch == M.E + 1
    assert len(_qviews(rig)) == sent, "смена эпохи ответа — не повод для qview"


def test_qask_of_the_server_is_answered_with_the_view(rig):
    rig.qput()
    rig.probes()
    unseen(rig)
    before = len(_qviews(rig))
    rig.word("qask", g=M.G)
    views = _qviews(rig)[before:]
    assert views and views[-1]["w"] == "uns" and "le" not in views[-1]


def test_qview_body_is_a_valid_quorum_word(rig):
    from awgbot.agent.wire.quorum.words import decode
    rig.qput()
    rig.probes()
    unseen(rig)
    body = _qviews(rig)[0]
    word = decode("qview", body)
    assert word.w == "uns" and word.l == M.LINE and word.g == M.G and type(word) is QKINDS["qview"]


# ── клон и пауза ─────────────────────────────────────────────────────────────
def test_the_clone_is_probed_only_while_users_are_at_the_reserve(rig):
    rig.put(M.section(state="idle"))
    rig.qput()
    rig.probes()
    rig.dgram(M.H_ADDR)
    for _ in range(6):
        rig.qtick(16)
    assert all(d.probes(M.R_RESP) == [] for d in rig.net.dgrams.values()), "клон пробуется без переезда"
    rig.put(M.section(state="away", move=5))
    rig.tick()
    for _ in range(6):
        rig.qtick(16)
    assert any(d.probes(M.R_RESP) for d in rig.net.dgrams.values()), "пользователи у резерва — клон не пробуется"


@pytest.mark.parametrize("dur", [120])
def test_qpause_holds_uns_back_until_its_term(rig, dur):
    rig.qput()
    rig.probes()
    rig.dgram(M.H_ADDR)
    rig.word("qpause", until="2026-01-15T12:02:00+03:00", dur=dur)
    for _ in range(20):
        rig.qtick(5)
    assert rig.api.vote().view != "uns", "плановая пауза лидера — не отказ"
    for _ in range(12):
        rig.qtick(5)
    assert rig.api.vote().view == "uns", "после срока паузы молчание — «не вижу»"
