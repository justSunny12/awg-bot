"""Голосующий шлюза: раздел `quorum` (зонды, цифры, точка), слова `q*` своего сервера портом `Part`, эпоха (факт и
поднятая по `qtake` — врозь, скачок дальше 1 000 не принимается), `qview` — только при смене взгляда и без `le`.

Цена ошибки: эпоха, поднятая по `qtake` и не откатившаяся по `qrel`, — пробы шлюза идут под эпохой, которой у
лидера нет, и вернувшийся сервер теряет голос; `qview` на каждом ответе — шум в канале и ложные «сменился взгляд»
у кандидата; цифры не те, что у лидера, — голосующий говорит «не вижу» раньше, чем лидер огораживается.
"""
from __future__ import annotations

import pytest

from awgbot.agent.quorum.model import Timing
from awgbot.agent.wire.pair.guest import GwState
from awgbot.agent.wire.quorum.words import QKINDS, QRel, QTake, QView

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
    assert put.changed is True and put.note == "up", "первый раздел — зонды подняты"
    ups = rig.host.calls_of("zone.quo_up")
    assert ups and all(a["env"].role == "gateway" for a in ups), "зонды — стороны шлюза"
    assert M.H_ADDR in {a["probe"].addr for a in ups}, "зонд к своему серверу поднят"
    vote = rig.api.vote()
    assert vote is not None and vote.voting is True and vote.epoch == M.E and vote.view == "new"


def test_the_same_quorum_section_changes_nothing(rig):
    rig.qput()
    put = rig.qput()
    assert (put.changed, put.note) == (False, "")


def test_without_the_reserve_section_the_gateway_has_no_node_and_no_vote(rig):
    """Узел шлюза — линия раздела `quorum` и слот из раздела `reserve`: без него шлюз не голосует."""
    rig.qput(pair=False)
    rig.qtick()
    assert rig.api.vote() is None


def test_no_quorum_section_takes_the_probes_down_and_the_vote_away(rig):
    rig.qput()
    put = rig.api.quorum_put(None)
    assert put.changed is True
    assert {"zone.quo_wipe", "zone.quo_down"} & set(rig.host.ops())
    assert rig.api.vote() is None


def _open_socks(rig, addr: str = M.H_ADDR) -> list:
    return [d for d in rig.net.by_addr(addr) if not d.closed]


@pytest.mark.parametrize("tick_between", [True, False])
def test_a_section_removed_and_put_again_opens_the_probe_socket_anew(rig, tick_between):
    """Снятый раздел снял пространство зондов: сокет, привязанный к нему, закрыт, и новый раздел с теми же адресами
    открывает свой — иначе пробы шли бы из сокета снятого пространства (слепота или ложное «не вижу»)."""
    rig.qput()
    rig.qtick()
    first = _open_socks(rig)
    assert len(first) == 1, "подготовка: сокет зонда открыт"
    rig.api.quorum_put(None)
    if tick_between:
        rig.qtick()
    assert first[0].closed, "сокет зонда снятого раздела не закрыт"
    rig.qput()
    rig.qtick()
    now = _open_socks(rig)
    assert len(now) == 1 and now[0] is not first[0], "новый раздел шлёт пробы из прежнего сокета"


def test_without_the_node_the_probe_sockets_are_closed(rig):
    """Узла шлюза нет (раздел резерва снят) — голоса нет, и сокеты зондов не остаются открытыми."""
    rig.qput()
    rig.qtick()
    first = _open_socks(rig)
    assert len(first) == 1, "подготовка: сокет зонда открыт"
    rig.api.section_put(None)
    rig.qtick()
    assert first[0].closed, "без узла шлюза сокет зонда открыт"


def test_a_gateway_outside_the_members_has_no_vote(rig):
    rig.put()
    rig.qput(members=("a", "b", "a4", "a5"))
    assert rig.api.vote() is None


def test_probes_that_did_not_come_up_are_said_in_the_put(rig):
    rig.host.reset("zone.quo_up").answer("zone.quo_up", M.ran(why="netns", text="DUMMY netns"))
    put = rig.qput()
    assert put.note == "probes_failed" and put.changed is True


# ── цифры ────────────────────────────────────────────────────────────────────
def test_without_digits_in_the_section_the_gateway_does_not_vote(rig):
    """Умолчаний вместо цифр лидера нет: раздел без цифр принят, зонд стоит, проб и взгляда нет (все виды «цифр
    нет» — `test_voter_terms.py`)."""
    rig.qput(timing={})
    rig.probes()
    d = rig.dgram(M.H_ADDR)
    for _ in range(10):
        rig.qtick(5)
    vote = rig.api.vote()
    assert (vote.voting, vote.view) == (False, "new") and d.sent == []


def test_digits_of_the_section_are_the_ones_the_voter_counts_with(rig):
    """Интервал плановой пробы — из цифр лидера (40 с), а не постоянный (15 с)."""
    assert Timing().probe_s == 15
    slow = Timing(probe_s=40, yes_window_s=62, up_s=89)
    assert slow.fault() is None, "подготовка: связка цифр сходится — иначе шлюз не голосует"
    rig.qput(timing=slow.digits().to_dict())
    rig.probes()
    see(rig)
    d = rig.dgram(M.H_ADDR)
    sent = len(d.probes(M.H_RESP))
    for _ in range(2):
        rig.qtick(16)
    assert len(d.probes(M.H_RESP)) == sent, "плановая проба ушла раньше интервала лидера"
    rig.qtick(16)
    assert len(d.probes(M.H_RESP)) == sent + 1


def test_an_unsent_probe_is_not_the_silence_of_the_leader(rig):
    """Сокет зонда не открылся — своя слепота, а не молчание лидера: «не вижу» не наступает."""
    rig.host.reset("net.socket").refuse("net.socket", "failed", why="no_ns", detail="DUMMY")
    rig.qput()
    rig.probes()
    for _ in range(40):
        rig.qtick(5)
    assert rig.api.vote().view != "uns"


# ── эпоха ────────────────────────────────────────────────────────────────────
# Слова кандидата о своём сервере идут от резерва гостевым каналом; от своего сервера `qask`, `qtake`, `qrel`,
# `qneed` — о его клоне у резерва (сервер в отъезде — кандидат своего возврата), `qpause` — о самом сервере,
# `qstate` — эпоха линии. Голос `vote()` — голосующего зонда к своему серверу, он появляется тактом голосующего.
def _reserve(rig):
    rig.qput()
    rsv = rig.guest()
    rsv.say(GwState(state="idle", move=0))
    rsv.sync()
    rig.qtick()
    return rsv


def _from_reserve(rsv, word) -> None:
    rsv.say(word)
    rsv.sync()


def test_qtake_raises_the_epoch_and_qrel_rolls_it_back_to_the_fact(rig):
    rsv = _reserve(rig)
    _from_reserve(rsv, QTake(l="a", e=M.E, n=1, how="code"))
    assert rig.api.vote().epoch == M.E + 1, "qtake{e} — эпоха e + 1"
    _from_reserve(rsv, QRel(l="a", e=M.E))
    assert rig.api.vote().epoch == M.E, "поднятая по qtake эпоха — назад к факту"


def test_an_epoch_confirmed_by_the_responder_is_not_rolled_back(rig):
    rsv = _reserve(rig)
    rig.probes()
    see(rig, e=M.E + 2)
    assert rig.api.vote().epoch == M.E + 2, "подготовка: эпоха ответа принята фактом"
    _from_reserve(rsv, QTake(l="a", e=M.E + 2, n=1, how="code"))
    _from_reserve(rsv, QRel(l="a", e=M.E + 2))
    assert rig.api.vote().epoch == M.E + 2, "откат ушёл ниже факта"


def test_qstate_raises_the_known_epoch_as_a_fact(rig):
    rsv = _reserve(rig)
    rig.word("qstate", e=M.E + 4, holder="peer", r="holder")
    _from_reserve(rsv, QRel(l="a", e=M.E + 3))
    assert rig.api.vote().epoch == M.E + 4


@pytest.mark.parametrize(("step", "taken"), [(1000, True), (1001, False)])
def test_an_epoch_further_than_1000_ahead_is_not_taken(rig, step, taken):
    """Эпоха из слова или ответа — не дальше известной на 1 000 (ровно 1 000 — ещё принимается)."""
    rsv = _reserve(rig)
    _from_reserve(rsv, QTake(l="a", e=M.E + step - 1, n=1, how="code"))
    assert rig.api.vote().epoch == (M.E + step if taken else M.E)
    rig.word("qstate", e=M.E + step + 1000 + 1, holder="peer", r="holder")
    assert rig.api.vote().epoch == (M.E + step if taken else M.E), "qstate дальше 1 000 — не принят"


def test_the_rollback_survives_a_restart_between_qtake_and_qrel(rig):
    rsv = _reserve(rig)
    _from_reserve(rsv, QTake(l="a", e=M.E, n=1, how="code"))
    rig.restart()
    rig.qtick()
    assert rig.api.vote().epoch == M.E + 1
    rsv = rig.guest()
    rsv.say(GwState(state="serving", move=1))
    rsv.sync()
    _from_reserve(rsv, QRel(l="a", e=M.E))
    assert rig.api.vote().epoch == M.E, "после перезапуска поднятая эпоха откатывается как прежде"


def test_a_quorum_word_with_an_unknown_field_is_still_taken(rig):
    """Слова `q*` своего сервера терпимы к незнакомому полю: сервер более нового выпуска той же линии голоса не
    теряет."""
    _reserve(rig)
    rig.word("qstate", e=M.E + 2, holder="peer", r="holder", future_field="x")
    assert rig.api.vote().epoch == M.E + 2


def test_a_word_of_another_line_is_ignored(rig):
    _reserve(rig)
    rig.part().words()["qstate"]({"l": "b", "e": M.E + 3, "holder": "peer", "r": "holder"})
    assert rig.api.vote().epoch == M.E


def test_qtake_of_the_own_server_is_about_its_clone(rig):
    """Свой сервер в отъезде забирает своих: его `qtake` — голосующему клона (пробы к клону — под e + 1), голосующий
    своего сервера эпоху не поднимает."""
    rig.put(M.section(state="away", move=5))
    rig.qput()
    rig.probes()
    rig.dgram(M.H_ADDR)
    clone = rig.dgram(M.R_ADDR)
    rig.word("qtake", e=M.E, n=1, how="code")
    rig.qtick(16)
    assert clone.probes(M.R_RESP)[-1].e == M.E + 1, "qtake своего сервера — не о клоне"
    assert rig.dgram(M.H_ADDR).probes(M.H_RESP)[-1].e == M.E and rig.api.vote().epoch == M.E


def test_qtake_of_the_reserve_is_about_the_own_server(rig):
    rsv = _reserve(rig)
    rig.probes()
    server = rig.dgram(M.H_ADDR)
    _from_reserve(rsv, QTake(l="a", e=M.E, n=1, how="code"))
    rig.qtick(16)
    assert server.probes(M.H_RESP)[-1].e == M.E + 1, "qtake резерва — не о своём сервере"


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


def test_qask_of_the_own_server_is_answered_with_the_view_of_its_clone(rig):
    """`qask` своего сервера в отъезде — о клоне: ответ — взгляд на клон своему серверу (`target` — `r`), резерву —
    ничего (резерв цель не различает)."""
    rig.put(M.section(state="away", move=5))
    rsv = rig.guest()
    rsv.say(GwState(state="serving", move=5))
    rsv.sync()
    rig.qput()
    rig.probes()
    rig.dgram(M.R_ADDR)
    for _ in range(12):
        rig.qtick(5)
    before = len(_qviews(rig))
    rig.word("qask", g=M.G, e=M.E, n=4)
    views = _qviews(rig)[before:]
    assert views and (views[-1]["w"], views[-1]["target"]) == ("uns", "r") and "le" not in views[-1]
    assert not [w for w in rsv.sync() if isinstance(w, QView) and w.t == "r"], "взгляд на клон ушёл резерву"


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
