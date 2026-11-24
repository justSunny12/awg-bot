"""Слова сопряжения у принявшего: `pair_eph`, `pair_ok`, `pair_refused`, внутренние `accept_commit` и
`accept_abort`; строки `pair.T11`, `T12`, `T13`, `T14`, `T15`, `T16` и `peer_admin.T01`."""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.pair.api import LinkRefused, WordRefused
from awgbot.agent.reserve.pair.model import Abort, Linked
from awgbot.agent.wire import sas
from awgbot.agent.wire.pair import pairing as wpairing
from awgbot.agent.wire.pair import words

from ._make import (ACCEPTOR4, MY_DESC, NEW_PEER_PRIV, NEW_PSK, NEW_SELF_PUB, OTHER_LINE, OWN_HOST, PEER_HOST,
                    PEER_LINK_PORT, PEER_SUBJECT, SID, VERSION, LINE, Rig, TestInviter, is_row, link_acceptor, make,
                    net30, subjects, to_acceptor_connected)

P = "evt_reservePair_invite_progress"


def _refused(rig: Rig) -> list[str]:
    """Причины закрытия, сказанные событием хода сопряжения."""
    return [str(e.fields.get("reason")) for e in rig.events.of(P) if e.variant == "refused"]


def test_pair_eph_connects_the_acceptor(acceptor: Rig):
    """Цена ошибки: принявший получил разовый ключ пригласившего, а код ему не показать — сопряжение стоит."""
    to_acceptor_connected(acceptor)
    assert acceptor.pairing.invite().state == "connected"
    assert acceptor.fired("T11"), f"не по строке T11: {acceptor.rules()}"


def test_pair_eph_to_an_inviter_or_with_a_broken_key_writes_nothing(acceptor: Rig, inviter: Rig):
    """Цена ошибки: разовый ключ, пришедший не той стороне или не той длины, сбивает сопряжение (новый код из
    мусора)."""
    inviter.pairing.issue()
    inviter.pairing.word_in(TestInviter(inviter.clock).eph_word(), sid=SID)
    assert inviter.pair_view().state == "waiting" and inviter.pairing.invite().state == "waiting"
    inv = TestInviter(acceptor.clock)
    acceptor.pairing.accept_go(inv.token(), True)
    acceptor.pairing.word_in(inv.eph_word(eph="ab" * 8), sid=SID)
    assert acceptor.pairing.invite().state == "waiting", "битый разовый ключ сдвинул сопряжение"


def test_pair_ok_puts_the_envelope_keys_answers_with_my_admin_and_writes_the_pair(acceptor: Rig):
    """Цена ошибки: линк принявшего не на ключах из конверта (после смены у пригласившего не встанет), админ второго
    сервера не назван, либо пара у принявшего не записана."""
    inv = link_acceptor(acceptor)
    puts = acceptor.host.calls_of("peer_put")
    assert len(puts) == 1, "ключи из конверта ставились не один раз"
    assert (puts[0]["priv"], puts[0]["peer_pub"], puts[0]["psk"]) == (NEW_PEER_PRIV, NEW_SELF_PUB, NEW_PSK)
    admins = acceptor.said_of(words.PairAdmin)
    assert len(admins) == 1, "pair_admin не сказан"
    box = wpairing.parse_pair_admin(sas.unseal(inv.kp, admins[0].sealed))
    assert [e["s"] for e in box.admin] == [e["s"] for e in MY_DESC] and box.self_host == OWN_HOST
    peer = acceptor.store.peer()
    assert peer is not None, "строки пары нет"
    assert (peer.name, peer.host, peer.role, int(peer.peer_port)) == ("Beta", PEER_HOST, "acceptor", PEER_LINK_PORT)
    assert str(peer.cidr) == net30(ACCEPTOR4)
    assert acceptor.keys.gens() == (1, 1), "первого поколения ключей переезда нет"
    assert subjects(acceptor.identity.calls_of("peer_admin_put")[-1]["bindings"]) == [PEER_SUBJECT]
    assert acceptor.pair_view().state == "linked" and acceptor.pairing.invite() is None
    assert acceptor.fired("T13") and acceptor.fired("T14"), f"не по строкам T13, T14: {acceptor.rules()}"
    assert acceptor.fired("T01", "peer_admin"), f"роль не по строке peer_admin.T01: {acceptor.rules('peer_admin')}"


def test_pair_ok_under_another_key_or_out_of_form_writes_nothing(acceptor: Rig):
    """Цена ошибки: конверт, которого не открыть ключом сопряжения (или с лишним полем — строкой в конфиг), ставит
    ключи линка и пишет пару."""
    inv = to_acceptor_connected(acceptor)
    raw = wpairing.pack_pair_ok(inv.ok_box())
    raw["extra"] = "DUMMY"
    for word in (inv.ok_word(kp=b"\x09" * 32), inv.ok_word(raw=raw)):
        with pytest.raises(WordRefused) as got:
            acceptor.pairing.word_in(word, sid=SID)
        text = repr(got.value) + str(got.value)
        assert got.value.__context__ is None, "отказ слова несёт цепочку причин (в ней — разбор конверта)"
        assert all(s not in text for s in (NEW_PSK, NEW_PEER_PRIV, word.sealed, inv.kp.hex())), "секрет в отказе"
    acceptor.drain()
    assert acceptor.host.calls_of("peer_put") == [], "ключи из чужого конверта поставлены"
    assert acceptor.said_of(words.PairAdmin) == []
    assert acceptor.store.peer() is None and acceptor.keys.gens() == (0, 0)
    assert acceptor.pairing.live() is True, "приглашение не живо после битого конверта"
    assert acceptor.pair_view().state == "connected" and _refused(acceptor) == []
    acceptor.pairing.word_in(inv.ok_word(), sid=SID)       # память сопряжения отказ не тронул: верный конверт идёт
    acceptor.drain()
    assert acceptor.store.peer() is not None, "после отказа слова верный конверт той же сессии не принят"


def test_a_commit_without_a_checked_pair_ok_writes_nothing(acceptor: Rig):
    """Цена ошибки: «пара у принявшего» без открытого конверта — строка пары без ключей линка и администратора."""
    linked = Linked(peer="Beta", host=PEER_HOST, bot="beta_bot", version=VERSION, line=LINE, peer_port=PEER_LINK_PORT)
    got = acceptor.engine.send("pair", Event("word:accept_commit", linked))
    assert acceptor.pair_view().state == "none" and acceptor.store.peer() is None
    assert got == "" or is_row(got, "T15"), f"фиксация без конверта сработала строкой {got!r}"


def test_an_abort_rolls_the_connection_back(acceptor: Rig):
    """Цена ошибки: сопряжение сорвалось, а линк принявшего на ключах приглашения живёт до конца срока."""
    to_acceptor_connected(acceptor)
    acceptor.engine.send("pair", Event("word:accept_abort", Abort(why="refused", code="expired")))
    acceptor.drain()
    assert acceptor.pair_view().state == "none" and acceptor.pairing.invite() is None
    assert "rollback" in acceptor.host.ops(), "линк принявшего не снят"
    assert acceptor.fired("T16"), f"не по строке T16: {acceptor.rules()}"


def test_a_pair_refused_from_the_inviter_ends_the_connection(acceptor: Rig):
    """Цена ошибки: пригласивший отказал (третий код, срок), а принявший ждёт кода, которого не будет."""
    to_acceptor_connected(acceptor)
    acceptor.pairing.word_in(words.PairRefused(code="expired"), sid=SID)
    acceptor.drain()
    assert acceptor.pair_view().state == "none" and acceptor.pairing.live() is False
    assert "rollback" in acceptor.host.ops()
    assert _refused(acceptor) == ["expired"], "закрытие словом пригласившего не названо событием с его кодом"


def test_cancelling_on_the_acceptor_side_is_answered_and_tells_nobody(acceptor: Rig):
    """Цена ошибки: отмена кнопкой у принявшего шлёт ещё и событие — бот закрывает сообщение дважды (по ответу и по
    событию) либо говорит пригласившему слово, которого 4.2.0 не говорила."""
    inv = to_acceptor_connected(acceptor)
    got = acceptor.pairing.cancel(inv.pair_id)
    acceptor.drain()
    assert (got.id, got.role) == (inv.pair_id, "acceptor"), "ответ отмены не называет закрытое подключение"
    assert [e.variant for e in acceptor.events.of(P)] == ["connected"], "отмена своим действием выпустила событие"
    assert acceptor.said_of(words.PairRefused) == []
    assert acceptor.pair_view().state == "none" and "rollback" in acceptor.host.ops()


@pytest.mark.parametrize("mine,stands", [("zz-my-base", True), (OTHER_LINE, False)])
def test_the_base_line_of_the_envelope_is_checked_against_mine(tmp_path, mine: str, stands: bool):
    """Цена ошибки: пара двух серверов над одной базой (второй поднят из копии первого) — журнал не различает
    стороны; либо сверка отказывает серверам с разными базами."""
    rig = make(tmp_path, role="acceptor", name="acc", base_line=mine)
    link_acceptor(rig)                                     # в конверте — линия OTHER_LINE
    if stands:
        assert rig.store.peer() is not None and rig.pair_view().state == "linked" and _refused(rig) == []
        return
    assert rig.store.peer() is None and rig.keys.gens() == (0, 0), "пара над одной базой записана"
    assert rig.host.calls_of("peer_put") == [] and rig.said_of(words.PairAdmin) == []
    assert _refused(rig) == ["same_base"]
    assert words.PairRefused(code="same_base") in rig.said, "пригласившему причина не названа"
    assert rig.pair_view().state == "none" and "rollback" in rig.host.ops()


def test_refused_link_keys_close_the_connection_by_the_table(acceptor: Rig):
    """Цена ошибки: ключи из конверта не встали, а подключение живёт до срока приглашения (или закрыто без события —
    администратор не знает, что пары не будет)."""
    inv = to_acceptor_connected(acceptor)
    acceptor.host.reset("peer_put").raises("peer_put", LinkRefused("link_down", "DUMMY tail"))
    acceptor.pairing.word_in(inv.ok_word(), sid=SID)
    acceptor.drain()
    assert acceptor.fired("T13r") and not acceptor.fired("T16"), f"закрытие не правилом T13r: {acceptor.rules()}"
    assert _refused(acceptor) == ["link"]
    assert acceptor.store.peer() is None and acceptor.keys.gens() == (0, 0)
    assert acceptor.pair_view().state == "none" and acceptor.pairing.live() is False
    assert "rollback" in acceptor.host.ops(), "линк на ключах приглашения не снят"


def test_a_restart_between_pair_ok_and_the_keys_closes_the_connection(acceptor: Rig):
    """Цена ошибки: шаг ключей пережил перезапуск, а конверт — нет: действие висит в очереди до срока приглашения,
    сеансу стучаться нечем, администратор ждёт пару, которой не будет."""
    inv = to_acceptor_connected(acceptor)
    acceptor.pairing.word_in(inv.ok_word(), sid=SID)       # шаг ключей — в очереди действий
    assert acceptor.host.calls_of("peer_put") == []
    acceptor.rebuild()
    acceptor.drain()
    assert acceptor.host.calls_of("peer_put") == [], "ключи поставлены без памяти сопряжения"
    assert acceptor.fired("T13r") and _refused(acceptor) == ["link"]
    assert acceptor.store.peer() is None and acceptor.pair_view().state == "none"


def test_the_good_keys_outcome_is_taken_silently_and_the_step_is_not_repeated(acceptor: Rig):
    """Цена ошибки: удачный исход шага ключей без правила движок считает несделанным и ставит ключи снова — либо по
    нему срабатывает чужое правило уже при паре."""
    link_acceptor(acceptor)
    acceptor.clock.shift(minutes=5)
    acceptor.drain()
    assert len(acceptor.host.calls_of("peer_put")) == 1, "шаг ключей повторён"
    assert [r for r in acceptor.rules() if r[1] == "effect:link"] == [], "по удачному исходу сработало правило"
    assert acceptor.pair_view().state == "linked" and len(acceptor.events.of("evt_reservePair_paired")) == 1
