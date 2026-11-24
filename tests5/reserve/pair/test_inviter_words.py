"""Слова сопряжения у пригласившего: `pair_hello`, `need_release`, тело `pair_ok`, `pair_admin`; строки `pair.T17`,
`T18`, `T19`, `T25`, `T26`, `T27` и `peer_admin.T01`."""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.pair.api import WordRefused
from awgbot.agent.reserve.pair.model import INVITE_S, SESSIONS_MAX, LineSeen
from awgbot.agent.wire.pair import words

from ._make import (MY_DESC, NEW_PEER_PRIV, NEW_PSK, NEW_SELF_PUB, OWN_HOST, PAIR_CIDR, PEER_HOST,
                    PEER_SUBJECT, SID, SID2, LINE, VERSION, Rig, TestAcceptor, is_row, link_inviter, subjects,
                    to_accepted, to_connected)


def test_pair_hello_answers_with_an_ephemeral_key_and_connects(inviter: Rig):
    """Цена ошибки: принявший подключился, а разового ключа нет — код сопряжения не выводится ни у кого."""
    invited = inviter.pairing.issue()
    inviter.pairing.word_in(TestAcceptor().hello(invited.invite.id), sid=SID)
    inviter.drain()
    ephs = inviter.said_of(words.PairEph)
    assert len(ephs) == 1
    e = ephs[0]
    assert len(e.eph) == 64 and bytes.fromhex(e.eph)
    assert (e.name, e.version, e.line, e.bot) == ("Alpha", VERSION, LINE, "alpha_bot")
    got = inviter.pairing.invite()
    assert (got.state, got.sessions) == ("connected", 1)
    assert inviter.fired("T17"), f"не по строке T17: {inviter.rules()}"
    conn = [x for x in inviter.events.of("evt_reservePair_invite_progress") if x.variant == "connected"]
    assert len(conn) == 1 and conn[0].fields.get("invite") == invited.invite.id


def test_a_reconnect_is_a_new_session_with_a_new_key(inviter: Rig):
    """Цена ошибки: переподключение принявшего не начинает сессию заново — код выводится из ключа прежней сессии."""
    invited = inviter.pairing.issue()
    inviter.pairing.word_in(TestAcceptor().hello(invited.invite.id), sid=SID)
    inviter.drain()
    inviter.pairing.word_in(TestAcceptor().hello(invited.invite.id), sid=SID2)
    inviter.drain()
    ephs = inviter.said_of(words.PairEph)
    assert len(ephs) == 2 and ephs[0].eph != ephs[1].eph, "новая сессия сопряжения — тем же разовым ключом"
    got = inviter.pairing.invite()
    assert (got.state, got.sessions) == ("connected", 2)
    assert inviter.fired("T18"), f"не по строке T18: {inviter.rules()}"


def test_a_new_session_code_is_the_one_that_counts(inviter: Rig):
    """Цена ошибки: после переподключения принимается код прежней сессии — код подсмотрен на сорванной сессии."""
    _invited, first = to_connected(inviter)
    second = TestAcceptor()
    inviter.pairing.word_in(second.hello(first.pair_id), sid=SID2)
    inviter.drain()
    second.eph_in(inviter.said_of(words.PairEph)[-1])
    assert inviter.pairing.code_in(second.code).result == "ok"


def test_pair_hello_after_the_hour_is_refused_as_expired_and_closes(inviter: Rig):
    """Цена ошибки: принявший подключается к приглашению после срока — линк под карантином живёт дольше часа."""
    invited = inviter.pairing.issue()
    inviter.clock.shift(seconds=INVITE_S + 1)
    inviter.pairing.word_in(TestAcceptor().hello(invited.invite.id), sid=SID)
    inviter.drain()
    assert words.PairRefused(code="expired") in inviter.said
    assert inviter.said_of(words.PairEph) == []
    assert inviter.pairing.live() is False and inviter.pair_view().state == "none"
    assert inviter.fired("T19") and inviter.fired("T05"), f"не по строкам T19, T05: {inviter.rules()}"


def test_a_foreign_or_broken_hello_writes_nothing(inviter: Rig):
    """Цена ошибки: `pair_hello` чужого приглашения или с битым ключом заводит сессию и код."""
    invited = inviter.pairing.issue()
    inviter.pairing.word_in(TestAcceptor().hello("ffffffffffffffff"), sid=SID)
    inviter.pairing.word_in(TestAcceptor().hello(invited.invite.id, eph="ab" * 8), sid=SID2)
    inviter.drain()
    assert inviter.said_of(words.PairEph) == []
    got = inviter.pairing.invite()
    assert (got.state, got.sessions) == ("waiting", 0)


def test_sessions_are_capped(inviter: Rig):
    """Цена ошибки: подключений к одному приглашению без предела — код перебирают новыми сессиями."""
    invited = inviter.pairing.issue()
    for n in range(SESSIONS_MAX + 1):
        inviter.pairing.word_in(TestAcceptor().hello(invited.invite.id), sid=f"s{n}")
        inviter.drain()                                  # новая сессия снимает неотданные слова прежней
    assert len(inviter.said_of(words.PairEph)) == SESSIONS_MAX, "сессий сопряжения больше потолка"
    assert inviter.pairing.invite().sessions == SESSIONS_MAX


def test_nobody_has_a_gateway_and_no_session_starts(inviter: Rig):
    """Цена ошибки: пара без единого шлюза у обеих сторон — ни одно направление не готово, а администраторам сказано
    «резерв есть»."""
    inviter.mine = replace(inviter.mine, gw=False)
    inviter.set(inviter.slots, "list", [])
    invited = inviter.pairing.issue()
    inviter.pairing.word_in(TestAcceptor(gw=False).hello(invited.invite.id), sid=SID)
    inviter.drain()
    assert inviter.said_of(words.PairEph) == [], "сопряжение без шлюзов у обеих сторон начато"
    assert inviter.pair_view().state != "connected"


def test_need_release_keeps_the_invitation_and_tells_the_admin_once(inviter: Rig):
    """Цена ошибки: сервер другой линии рвёт приглашение (или администратор не узнаёт, почему никто не
    подключился)."""
    invited = inviter.pairing.issue()
    inviter.engine.send("pair", Event("word:need_release", LineSeen(version="5.1.0", line="5.1.0")))
    got = inviter.pairing.invite()
    assert inviter.pairing.live() is True and got.state == "waiting", "приглашение не живо после need_release"
    assert got.refused_version == "5.1.0"
    rel = [e for e in inviter.events.of("evt_reservePair_invite_progress") if e.variant == "refused_release"]
    assert len(rel) == 1
    assert (rel[0].fields.get("invite"), rel[0].fields.get("version"), rel[0].fields.get("need")) == (
        invited.invite.id, "5.1.0", "5.1.0")


def test_pair_ok_carries_the_new_link_keys_my_admin_and_address_under_the_pairing_key(inviter: Rig):
    """Цена ошибки: принявший получает не те ключи (линк после смены не встанет) или не узнаёт администратора и
    адрес пригласившего."""
    _invited, _acc, box = to_accepted(inviter)
    assert len(inviter.host.calls_of("rekey_stage")) == 1, "новые ключи линка ставились не один раз"
    assert (box.psk, box.priv, box.peer_pub) == (NEW_PSK, NEW_PEER_PRIV, NEW_SELF_PUB)
    assert [e["s"] for e in box.admin] == [e["s"] for e in MY_DESC]
    assert box.self_host == OWN_HOST


def test_a_repeated_pair_ok_request_gives_the_same_body_without_new_keys(inviter: Rig):
    """Цена ошибки: повторная просьба тела ставит новые ключи — принявший получил одни, а линк ждёт других."""
    _invited, acc, box = to_accepted(inviter)
    got = inviter.engine.send("pair", Event("word:pair_ok_body"))
    inviter.drain()
    assert is_row(got, "T25"), f"просьба тела не по строке T25: {got!r}"
    assert len(inviter.host.calls_of("rekey_stage")) == 1
    again = acc.open_ok(inviter.said_of(words.PairOk)[-1])
    assert (again.psk, again.priv, again.peer_pub) == (box.psk, box.priv, box.peer_pub)


def test_pair_admin_commits_the_keys_and_writes_the_pair(inviter: Rig):
    """Цена ошибки: пара встала наполовину — строка есть, а ключей переезда или роли администратора второго
    сервера нет (или линк остался на ключах приглашения)."""
    invited, _acc = link_inviter(inviter)
    peer = inviter.store.peer()
    assert peer is not None, "строки пары нет"
    assert (peer.name, peer.host, peer.bot, peer.role, str(peer.cidr)) == ("Beta", PEER_HOST, "beta_bot", "inviter",
                                                                          PAIR_CIDR)
    assert inviter.keys.gens() == (1, 1), "первого поколения ключей переезда нет"
    assert [c["step"] for c in inviter.host.calls_of("rekey")][:1] == ["commit"], "линк не переведён на новые ключи"
    assert subjects(inviter.identity.calls_of("peer_admin_put")[-1]["bindings"]) == [PEER_SUBJECT]
    view = inviter.pair_view()
    assert (view.state, view.confirmed) == ("linked", False)
    assert inviter.pairing.invite() is None and inviter.pairing.live() is False
    paired = inviter.events.of("evt_reservePair_paired")
    assert len(paired) == 1 and paired[0].fields.get("invite") == invited.invite.id
    assert paired[0].fields.get("peer") == "Beta"
    assert inviter.fired("T26"), f"не по строке T26: {inviter.rules()}"
    assert inviter.fired("T01", "peer_admin"), f"роль не по строке peer_admin.T01: {inviter.rules('peer_admin')}"


def test_a_pair_admin_sealed_by_someone_else_writes_nothing(inviter: Rig):
    """Цена ошибки: держатель строки приглашения без кода (не знает ключа сопряжения) дописывает пару."""
    _invited, acc, _box = to_accepted(inviter)
    for word in (acc.admin_word(kp=b"\x07" * 32), words.PairAdmin(sealed="DUMMY")):
        with pytest.raises(WordRefused) as got:
            inviter.pairing.word_in(word, sid=SID)
        text = repr(got.value) + str(got.value)
        assert got.value.__context__ is None and word.sealed not in text and acc.kp.hex() not in text, \
            "отказ слова несёт конверт, ключ или цепочку причин"
    inviter.drain()
    assert inviter.store.peer() is None and inviter.keys.gens() == (0, 0)
    assert inviter.pair_view().state == "accepted" and inviter.pairing.live() is True, "приглашение не живо"
    assert inviter.identity.calls_of("peer_admin_put") == []
    inviter.pairing.word_in(acc.admin_word(), sid=SID)     # память сопряжения отказ не тронул: верный конверт идёт
    assert inviter.store.peer() is not None, "после отказа слова верный конверт той же сессии не принят"


def test_the_pair_admin_descriptor_out_of_form_writes_nothing(inviter: Rig):
    """Цена ошибки: описатель администратора не по форме даёт роль в боте кому попало."""
    _invited, acc, _box = to_accepted(inviter)
    with pytest.raises(WordRefused):
        inviter.pairing.word_in(acc.admin_word(({"p": "telegram", "s": "not-a-number"},)), sid=SID)
    inviter.drain()
    assert inviter.store.peer() is None and inviter.pair_view().state == "accepted"


# ── адрес подключившегося ────────────────────────────────────────────────────
SEEN, SEEN2 = "203.0.113.9", "203.0.113.10"              # с каких адресов ядро видит вторую сторону линка приглашения


def _hello(rig: Rig, pair_id: str, sid: str) -> tuple[str, ...]:
    rig.pairing.word_in(TestAcceptor().hello(pair_id), sid=sid)
    rig.drain()
    return tuple(rig.pairing.invite().endpoints)


def test_the_invitation_remembers_the_address_the_acceptor_came_from(inviter: Rig):
    """Цена ошибки: администратор не видит, откуда подключились к его приглашению (или видит внутренний адрес линка,
    один на всех) — чужое подключение по утёкшей строке не отличить от своего."""
    invited = inviter.pairing.issue()
    inviter.seen_from(SEEN)
    assert _hello(inviter, invited.invite.id, SID) == (SEEN,), "адрес не записан либо записан с портом"
    assert [str(c["iface"]) for c in inviter.link_live.calls_of("link_live")] == ["awgpair"]
    assert _hello(inviter, invited.invite.id, SID2) == (SEEN,), "тот же адрес записан повторно"
    inviter.seen_from(SEEN2)
    assert _hello(inviter, invited.invite.id, "sid-3") == (SEEN, SEEN2), "второй адрес не виден"
    assert inviter.pairing.invite().sessions == 3


def test_only_the_last_four_addresses_are_kept(inviter: Rig):
    """Цена ошибки: перечень адресов растёт с каждым подключением — запись приглашения без предела."""
    invited = inviter.pairing.issue()
    seen = [f"198.51.100.{n}" for n in range(1, 6)]
    got: tuple[str, ...] = ()
    for n, addr in enumerate(seen):
        inviter.seen_from(addr)
        got = _hello(inviter, invited.invite.id, f"s{n}")
    assert got == tuple(seen[1:]), "пятый адрес не вытеснил первый"


@pytest.mark.parametrize("how", ["refused", "no_handshake", "no_peer", "no_reading"])
def test_an_unknown_address_leaves_the_list_empty_and_the_pairing_goes_on(inviter: Rig, how: str):
    """Цена ошибки: сопряжение срывается из-за необязательного чтения ядра либо в перечень ложится адрес, с которого
    рукопожатия не было."""
    if how == "refused":
        inviter.link_live.reset("link_live").raises("link_live", RuntimeError("DUMMY host down"))
    elif how == "no_handshake":
        inviter.seen_from(SEEN)
        seen = inviter.link_live.link_live("awgpair")
        inviter.set(inviter.link_live, "link_live", replace(seen, handshake=None))
    elif how == "no_reading":
        inviter.link_live = None
        inviter.rebuild()
    invited = inviter.pairing.issue()
    assert _hello(inviter, invited.invite.id, SID) == ()
    assert inviter.pairing.invite().state == "connected" and len(inviter.said_of(words.PairEph)) == 1


def test_an_ipv6_address_is_remembered_without_brackets_and_port(inviter: Rig):
    """Цена ошибки: адрес IPv6 ложится в перечень со скобками и портом либо обрезается по первому двоеточию."""
    invited = inviter.pairing.issue()
    inviter.seen_from(SEEN)
    seen = inviter.link_live.link_live("awgpair")
    inviter.set(inviter.link_live, "link_live", replace(seen, endpoint="[2001:db8::9]:51999"))
    assert _hello(inviter, invited.invite.id, SID) == ("2001:db8::9",)


def test_an_address_once_unknown_does_not_erase_the_known_ones(inviter: Rig):
    """Цена ошибки: одно несостоявшееся чтение стирает адреса прежних подключений."""
    invited = inviter.pairing.issue()
    inviter.seen_from(SEEN)
    _hello(inviter, invited.invite.id, SID)
    inviter.link_live.reset("link_live").raises("link_live", RuntimeError("DUMMY host down"))
    assert _hello(inviter, invited.invite.id, SID2) == (SEEN,)


def test_the_address_seen_stands_in_for_an_own_address_the_acceptor_did_not_name(inviter: Rig):
    """Цена ошибки: второй сервер не назвал собственного адреса, и строка пары встаёт без адреса — его пользователей
    некуда направить."""
    inviter.seen_from(SEEN)
    _invited, acc, _box = to_accepted(inviter)
    inviter.pairing.word_in(acc.admin_word(host=""), sid=SID)
    inviter.drain()
    peer = inviter.store.peer()
    assert peer is not None and str(peer.host) == SEEN


def test_a_named_own_address_wins_over_the_address_seen(inviter: Rig):
    """Цена ошибки: названный вторым сервером адрес (имя) подменён адресом, с которого он подключился."""
    inviter.seen_from(SEEN)
    link_inviter(inviter)
    assert str(inviter.store.peer().host) == PEER_HOST
