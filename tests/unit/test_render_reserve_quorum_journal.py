"""Шаблоны событий кворума и журнала данных резерва (`render/reserve/events_quorum`,
`events_journal`): шаблон тройки на полях события даёт ровно те байты, что прежняя функция
текста на тех же значениях (прежний путь `domain/notices/reserve_*` берёт пояс показа сам —
здесь он поставлен тем же, что `Shown.tz`); причины, по которым ветвится текст, приходят
кодами и называются словами в `render`; выдача аварийного кода шаблона не имеет.

Цена ошибки: шаблон, разошедшийся с прежней функцией, — после переключения мест выпуска
администратор читает другие слова, чем читал (а вычитка их не видела); причина отключённого
кворума словами из другого места — разные слова одной причине у бота и у события; шаблон у
события с секретом — код в очереди событий и в письме.
"""
from __future__ import annotations

from datetime import timedelta, timezone

import pytest

from awgbot.agent.reserve.journal import follow
from awgbot.agent.reserve.opening import codewin
from awgbot.domain.notices import reserve_quorum as rq
from awgbot.domain.notices import reserve_tail as rt
from awgbot.proto import events as ev
from awgbot.proto import events_load
from awgbot.proto.events_types import fits, optional
from awgbot.render import events as rev
from awgbot.render.reserve import events_journal, quorum_why
from awgbot.util import timeutil

pytestmark = pytest.mark.unit

MINE = ("evt_reserveQuorum_", "evt_reserveJournal_")
ZONES = [timezone(timedelta(hours=5)), timezone(timedelta(hours=-3, minutes=-30))]
SINCE = "2026-11-15T22:30:00+03:00"
AT = "2026-11-15T23:05:00+03:00"
PEER, ME = "A <b>&", "B"
CODES = [None, [], ["DUMMY-unknown"], ["no_gateways"], ["not_acked"], ["blind"], ["keys"], ["timing:3"],
         ["overlap:10.0.0.0/8"], ["slot:9"], ["DUMMY-unknown", "keys", "blind"], ["timing"]]
ROWS = [f"<a data-ref=\"profile:{i}\">P{i} &amp; &lt;x&gt;</a>: DUMMY {i}" for i in range(7)]


@pytest.fixture(params=ZONES, ids=["+5", "-3:30"])
def tz(request, monkeypatch):
    monkeypatch.setattr(timeutil, "TZ", request.param)
    return request.param


def _record(kind: str) -> events_load.Record:
    return events_load.catalog()[kind]


def _shown(kind: str, variant: str, role: str, fields: dict, tz) -> str:
    """Текст тройки на полях; поля сперва проходят схему записи — случай должен быть событием."""
    schema = _record(kind).resolved(variant).fields
    assert set(fields) <= set(schema), (kind, set(fields) - set(schema))
    for name, typ in schema.items():
        assert name in fields or optional(typ), (kind, variant, name)
        if name in fields:
            assert fits(typ, fields[name]), (kind, name, fields[name])
    return rev.registered()[(kind, variant, role)].marked(fields, tz)


def _off(codes):
    return {} if codes is None else {"off": quorum_why.off_code(codes)}


def _need_cases():
    """(поля, входы прежней функции): коды причины согласованы с числом голосующих, как у окна кода."""
    out = []
    for codes in CODES:
        out.append(({"reason": "off", "voters": 3, **_off(codes)} if codes is not None
                    else {"reason": "off", "voters": 0}, codes, 3 if codes is not None else 0))
    out.append(({"reason": "alone", "voters": 1}, None, 1))
    out.append(({"reason": "short", "voters": 5}, None, 5))
    return out


# ── полнота и секрет ─────────────────────────────────────────────────────────

def test_every_triple_of_the_area_has_a_template():
    mine = [k for k in rev.triples() if k[0].startswith(MINE)]
    missing = [k for k in mine if k not in rev.registered()]
    assert missing == []


def test_the_issued_code_is_not_an_event():
    """Выдача аварийного кода — ответ интерфейса нажавшему кнопку, и текст несёт сам код:
    такого события в каталоге нет, и ни одно событие области не несёт поля кода."""
    catalog = events_load.catalog()
    assert "evt_reserveQuorum_code_issued" not in catalog
    assert not any("code" in r.resolved(v).fields for k, r in catalog.items() if k.startswith(MINE)
                   for v in (r.variants or ("",)))


# ── причины кодами ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("codes", CODES, ids=repr)
def test_the_off_reason_words_by_code_are_the_window_words(codes):
    for primary in ("", PEER):
        assert quorum_why.off_words(quorum_why.off_code(codes), primary) == codewin.rn_off_why(codes, primary)
    assert fits("reason_code", quorum_why.off_code(codes)), "код причины — поле события"


def test_the_plain_off_reason_is_one_object_everywhere():
    assert codewin.rn_off_why([]) is quorum_why.OFF_PLAIN is rq.OFF_PLAIN is codewin.OFF_PLAIN
    assert quorum_why.off_words("") == ""


def test_the_follow_halt_words_are_the_site_words():
    assert events_journal.FOLLOW_HALT == follow.HALT_WHY


# ── кворум: шаблон = прежняя функция ─────────────────────────────────────────

@pytest.mark.parametrize("same,told", [(False, True), (False, False), (True, True)])
def test_code_needed_at_reserve(tz, same, told):
    for extra, codes, v in _need_cases():
        fields = {"peer": PEER, "me": ME, "since": SINCE, "no": 2, "threshold": 3, "peer_told": told,
                  "same_admin": same, **extra}
        off = codewin.rn_off_why(codes, PEER) if codes is not None else ""
        want = rq.quorum_code_needed_reserve(PEER, SINCE, 2, v, 3, told, off, same_admin=same)
        assert _shown(ev.evt_reserveQuorum_code_needed, "at_reserve", "admin", fields, tz) == want, (codes, v)


def test_code_needed_for_the_one_admin_of_both_servers_is_its_own_variant(tz):
    """Оба сервера ведёт один человек: вариант свой (звук и кнопка — его), слова — те же, что у прежней функции."""
    for extra, codes, v in _need_cases():
        fields = {"peer": PEER, "me": ME, "since": SINCE, "no": 2, "threshold": 3, "peer_told": True, **extra}
        off = codewin.rn_off_why(codes, PEER) if codes is not None else ""
        want = rq.quorum_code_needed_reserve(PEER, SINCE, 2, v, 3, True, off, same_admin=True)
        assert _shown(ev.evt_reserveQuorum_code_needed, "at_reserve_same", "admin", fields, tz) == want, (codes, v)


@pytest.mark.parametrize("role", ["peer_admin", "admin"])
def test_code_needed_at_primary(tz, role):
    for extra, codes, v in _need_cases():
        fields = {"peer": PEER, "me": ME, "since": SINCE, "no": 2, "threshold": 3, **extra}
        off = codewin.rn_off_why(codes) if codes is not None else ""
        want = rq.quorum_code_needed_primary(PEER, ME, SINCE, 2, v, 3, off)
        assert _shown(ev.evt_reserveQuorum_code_needed, "at_primary", role, fields, tz) == want, (codes, v)


@pytest.mark.parametrize("variant", ["taken", "link", "seen", "quorum"])
def test_code_window_closed(tz, variant):
    for role in ("peer_admin", "admin"):
        for me in (ME, None):
            fields = {"peer": PEER} | ({"me": me} if me else {})
            want = rq.code_window_closed(PEER, variant, me or "")
            assert _shown(ev.evt_reserveQuorum_code_window_closed, variant, role, fields, tz) == want


def test_code_wrong_and_open_failed(tz):
    for left in (0, 1, 2):
        assert _shown(ev.evt_reserveQuorum_code_wrong, "", "peer_admin", {"left": left}, tz) == rq.code_wrong(left)
    fields = {"peer": PEER, "reason": "DUMMY <x> & y"}
    assert _shown(ev.evt_reserveQuorum_code_open_failed, "", "admin", fields, tz) == rq.code_open_failed(PEER, "DUMMY <x> & y")


@pytest.mark.parametrize("linked", [True, False])
def test_take_blocked_manual_dns(tz, linked):
    fields = {"peer": PEER, "me": ME, "since": SINCE, "no": 2, "voters": 3, "linked": linked}
    want = rq.quorum_manual_dns(PEER, ME, SINCE, 2, 3, linked=linked)
    assert _shown(ev.evt_reserveQuorum_take_blocked, "manual_dns", "admin", fields, tz) == want


def test_enabled_for_both_admins(tz):
    gws = [{"id": 1, "name": "G <1>"}, {"id": 2, "name": "H"}]
    for gateways in ([], gws):
        for me in (ME, None):
            fields = {"peer": PEER, "gateways": gateways} | ({"me": me} if me else {})
            names = [g["name"] for g in gateways]
            assert _shown(ev.evt_reserveQuorum_enabled, "", "admin", fields, tz) == rq.quorum_enabled(PEER, names, me or "")
            assert _shown(ev.evt_reserveQuorum_enabled, "", "peer_admin", fields, tz) == rq.quorum_enabled_peer(me or "")


def test_fenced_and_unfenced(tz):
    fields = {"server": PEER, "yes": 1, "voters": 3, "since": SINCE}
    assert _shown(ev.evt_reserveQuorum_fenced, "", "admin", fields, tz) == rq.quorum_fenced(PEER, 1, 3, SINCE)
    fields = {"server": PEER, "yes": 2, "voters": 3}
    assert _shown(ev.evt_reserveQuorum_unfenced, "", "admin", fields, tz) == rq.quorum_unfenced(PEER, 2, 3)


def _tie_cases():
    """(поля справки, справка прежней функции, чьих слов)."""
    info = {"online": 2, "flow": True, "info_at": AT, "info_by": "G3 «X»"}
    return [({}, None, ""), (info, {"hs": 2, "flow": True, "at": AT}, "G3 «X»"),
            ({"online": 0, "flow": False, "info_by": "G"}, {"hs": 0, "flow": False, "at": ""}, "G")]


@pytest.mark.parametrize("see,no", [(["G", "G2 «A&B»"], ["<H>"]), ([], [])])
def test_tie_candidate_and_peer(tz, see, no):
    for extra, info, said in _tie_cases():
        for told in (True, False):
            fields = {"peer": PEER, "since": SINCE, "see": see, "no": no, "peer_told": told, **extra}
            want = rq.quorum_tie_candidate(PEER, SINCE, see, no, info, said, told)
            assert _shown(ev.evt_reserveQuorum_tie, "candidate", "admin", fields, tz) == want
            want = rq.quorum_tie_peer(PEER, SINCE, see, no, info, said)
            assert _shown(ev.evt_reserveQuorum_tie, "candidate", "peer_admin", fields, tz) == want


def test_tie_leader(tz):
    fields = {"peer": PEER, "me": ME, "since": SINCE, "see": ["G"], "no": ["H"], "online": 3, "flow": False,
              "info_at": AT}
    want = rq.quorum_tie_leader(ME, PEER, SINCE, ["G"], ["H"], {"hs": 3, "flow": False, "at": AT})
    assert _shown(ev.evt_reserveQuorum_tie, "leader", "admin", fields, tz) == want


@pytest.mark.parametrize("outcome", ["moved", "stayed", "fenced"])
def test_tie_over_on_both_sides(tz, outcome):
    """Кандидат говорит о втором сервере, лидер — о себе (`mine`): у его итогов слова те же."""
    for mine in (False, True):
        fields = {"server": PEER, "yes": 2, "voters": 4} | ({"mine": True} if mine else {})
        want = rq.quorum_tie_over(PEER, 2, 4, outcome, mine=mine)
        for role in ("admin", "peer_admin"):
            assert _shown(ev.evt_reserveQuorum_tie_over, outcome, role, fields, tz) == want


# ── журнал данных: шаблон = прежняя функция ──────────────────────────────────

def test_follow_stalled_and_ok(tz):
    halt = _shown(ev.evt_reserveJournal_follow_stalled, "", "admin", {"peer": PEER, "reason": "halt"}, tz)
    assert halt == rt.follow_stalled(PEER, follow.HALT_WHY)
    late = _shown(ev.evt_reserveJournal_follow_stalled, "", "admin", {"peer": PEER, "reason": "lag", "at": AT}, tz)
    clock = timeutil.iso_clock(AT)
    assert clock and late.endswith(clock) and late.startswith(rt.follow_stalled(PEER, "")[:-1])
    bare = _shown(ev.evt_reserveJournal_follow_stalled, "", "admin", {"peer": PEER, "reason": "lag"}, tz)
    assert bare != late and clock not in bare and bare.startswith(rt.follow_stalled(PEER, "")[:-1])
    assert _shown(ev.evt_reserveJournal_follow_ok, "", "admin", {"peer": PEER}, tz) == rt.follow_ok(PEER)


@pytest.mark.parametrize("variant,no_space", [("no_space", True), ("io", False)])
def test_keep_write_failed(tz, variant, no_space):
    fields = {"peer": PEER, "reason": "[Errno 28] <DUMMY>"}
    want = rt.keep_write_failed(PEER, "[Errno 28] <DUMMY>", no_space=no_space)
    assert _shown(ev.evt_reserveJournal_keep_write_failed, variant, "admin", fields, tz) == want


def test_open_gap_self_failed_and_dropped(tz):
    for gap, lost in ((0, 0), (3, 0), (0, 2), (4, 5)):
        fields = {"peer": PEER, "gap": gap, "lost": lost}
        assert _shown(ev.evt_reserveJournal_open_gap, "", "admin", fields, tz) == rt.open_gap(PEER, gap, lost)
    fields = {"peer": PEER, "reason": "database is locked <x>"}
    assert _shown(ev.evt_reserveJournal_tail_self_failed, "", "admin", fields, tz) == \
        rt.tail_self_failed(PEER, "database is locked <x>")
    assert _shown(ev.evt_reserveJournal_wait_dropped, "", "admin", {"peer": PEER}, tz) == rt.c9_dropped(PEER)
    for lost in (1, 3, 12):
        assert _shown(ev.evt_reserveJournal_own_changes_lost, "", "admin", {"peer": PEER, "lost": lost}, tz) == \
            rt.own_changes_lost(PEER, lost)
    assert rt.own_changes_lost(PEER, 1).startswith("⚠️ 1 изменение этого сервера не вернётся\n")
    assert rt.own_changes_lost(PEER, 3).startswith("⚠️ 3 изменения этого сервера не вернутся\n")


@pytest.mark.parametrize("variant", events_journal.TAIL_VARIANTS)
def test_tail_moved_and_replaced(tz, variant):
    for moved in (1, 12):
        want = rt.tail_moved(variant, PEER, moved)
        assert _shown(ev.evt_reserveJournal_tail_moved, variant, "admin", {"peer": PEER, "moved": moved}, tz) == want
    for moved, rows, total, replaced in ((0, ROWS[:1], 1, 1), (3, ROWS[:5], 5, 0), (2, ROWS, 9, 6), (0, ROWS[:6], 6, 4)):
        fields = {"peer": PEER, "moved": moved, "replaced": replaced, "total": total, "rows": rows}
        want = rt.tail_replaced(variant, PEER, moved, rows[:rt.TAIL_LINES_MAX], total, "", replaced=replaced)
        assert _shown(ev.evt_reserveJournal_tail_replaced, variant, "admin", fields, tz) == want


def test_the_c9_summary_carries_the_guest_unmoved_line(tz):
    """Гость, остановленный основой, не перенёс хвост из открытия: строка о неприменённых правках —
    та же, что в итоге возврата, — под сводкой С9; сводки нет — одна строка."""
    line = rt.jrn_lost(PEER, 1, 4)
    moved = rt.tail_moved("c9", PEER, 2)
    got = _shown(ev.evt_reserveJournal_tail_moved, "c9", "admin", {"peer": PEER, "moved": 2, "unmoved": 4}, tz)
    assert got == moved + "\n\n" + line
    fields = {"peer": PEER, "moved": 1, "replaced": 2, "total": 2, "rows": ROWS[:2]}
    summary = rt.tail_replaced("c9", PEER, 1, ROWS[:2], 2, "", replaced=2)
    assert _shown(ev.evt_reserveJournal_tail_replaced, "c9", "admin", fields, tz) == summary
    assert _shown(ev.evt_reserveJournal_tail_replaced, "c9", "admin", fields | {"unmoved": 4}, tz) == summary + "\n\n" + line
    alone = {"peer": PEER, "moved": 0, "replaced": 0, "total": 0, "rows": [], "unmoved": 4}
    assert _shown(ev.evt_reserveJournal_tail_replaced, "c9", "admin", alone, tz) == line


@pytest.mark.parametrize("bot, key", [("test_bot", "a1b2c3d4e5"), ("", "a1b2c3d4e5"), ("test_bot", "")])
def test_the_rest_of_the_summary_links_the_snapshot_by_its_key(tz, bot, key):
    """Хвост «… и ещё N» — ссылкой на снимок по ключу из поля события (адрес ставит интерфейс): те же
    байты, что у прежней функции со строкой-хвостом; имени бота или ключа нет — хвост текстом."""
    from types import SimpleNamespace
    from awgbot.bot.events import href
    from awgbot.render.textfmt.tail import more_line
    rows = [f"P{i} — DUMMY {i} &amp;" for i in range(9)]
    fields = {"peer": PEER, "moved": 2, "replaced": 6, "total": 9, "rows": rows[:rt.TAIL_LINES_MAX], "more": 4,
              **({"snap": key} if key else {})}
    got = rev.resolve_refs(_shown(ev.evt_reserveJournal_tail_replaced, "crash", "admin", fields, tz),
                           href.of(SimpleNamespace(bot_username=bot)))
    more = more_line(4, bot, f"list-snap-{key}") if bot and key else ""
    assert got == rt.tail_replaced("crash", PEER, 2, rows[:rt.TAIL_LINES_MAX], 9, more, replaced=6)


def test_the_display_zone_is_the_one_of_the_shown_event():
    """Пояс — из `Shown.tz`, а не из настройки процесса: два пояса — разные часы."""
    fields = {"server": PEER, "yes": 1, "voters": 3, "since": SINCE}
    tpl = rev.registered()[(ev.evt_reserveQuorum_fenced, "", "admin")]
    assert tpl.marked(fields, ZONES[0]) != tpl.marked(fields, ZONES[1])
