"""Ход сопряжения целиком на двух сборках (пригласивший и принявший — две временные базы, настоящие `pair/store` и
`pair/keys`): слова сопряжения — прямой передачей `word_in` одной стороны другой с одним номером сессии; пара встаёт
у обеих сторон одной фиксацией."""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.wire import sas
from awgbot.agent.wire.pair import words

from ._make import (ADMIN_SUBJECT, INV_PEER_PRIV, INV_SELF_PUB, NEW_PEER_PRIV, NEW_PSK, NEW_SELF_PUB, PAIR_PORT,
                    PEER_HOST, PEER_LINK_PORT, PEER_SUBJECT, SID, Rig, make, participant, subjects, to_accepted,
                    to_acceptor_connected)

PAIRING_WORDS = (words.PairHello, words.PairEph, words.PairWrong, words.PairRefused, words.PairOk, words.PairAdmin)


def _relay(src: Rig, dst: Rig, seen: dict[int, int]) -> int:
    """Новые слова сопряжения `src` — в `word_in` стороны `dst`; ответ — сколько передано."""
    start = seen.get(id(src), 0)
    batch = [w for w in src.said[start:] if isinstance(w, PAIRING_WORDS)]
    seen[id(src)] = len(src.said)
    for w in batch:
        dst.pairing.word_in(w, sid=SID)
    dst.drain()
    return len(batch)


def _settle(a: Rig, b: Rig, seen: dict[int, int], rounds: int = 8) -> None:
    for _ in range(rounds):
        a.drain()
        b.drain()
        if _relay(a, b, seen) + _relay(b, a, seen) == 0:
            return


def _beta(rig: Rig) -> None:
    """Принявший — сервер «Beta» со своим администратором."""
    rig.set(rig.configs, "server_name", "Beta")
    rig.set(rig.configs, "own_host", PEER_HOST)
    rig.set(rig.identity, "admin", participant(PEER_SUBJECT, 1, ["admin"], rig.clock.moment(), "beta_admin"))


@pytest.fixture
def two(tmp_path, monkeypatch) -> tuple[Rig, Rig, list[str]]:
    codes: list[str] = []
    real = sas.code

    def spy(*args: Any, **kwargs: Any) -> str:
        got = real(*args, **kwargs)
        codes.append(got)
        return got
    monkeypatch.setattr(sas, "code", spy)
    a = make(tmp_path, role="inviter", name="alpha")
    # свой порт линка у принявшего — другой: порт второй стороны в его строке пары виден отдельно от своего
    b = make(tmp_path, role="acceptor", name="beta", clock=a.clock, settings={"reserve.pair_port": PEER_LINK_PORT})
    _beta(b)
    return a, b, codes


def test_the_pair_stands_on_both_sides(two):
    """Цена ошибки: пара встала у одной стороны, а у другой — нет (или с чужими ключами линка): переезд выбирает
    пару, к которой вторая сторона себя не относит."""
    a, b, codes = two
    seen: dict[int, int] = {}
    invited = a.pairing.issue()
    b.pairing.accept_go(invited.token, True)
    j = b.host.calls_of("join")[0]
    assert (j["priv"], j["peer_pub"]) == (INV_PEER_PRIV, INV_SELF_PUB), "линк принявшего не на ключах приглашения"
    hello = b.pairing.pairing_link().hello
    a.pairing.word_in(hello, sid=SID)
    _settle(a, b, seen)
    assert len(set(codes)) == 1 and len(codes) >= 2, f"код сопряжения у сторон не один (перехвачено {len(codes)})"
    assert a.pairing.code_in(codes[-1]).result == "ok"
    a.ask_pair_ok()
    _settle(a, b, seen)
    pa, pb = a.store.peer(), b.store.peer()
    assert pa is not None and pb is not None, "пара встала не у обеих сторон"
    assert (pa.role, pa.name, pa.host) == ("inviter", "Beta", PEER_HOST)
    assert (pb.role, pb.name) == ("acceptor", "Alpha")
    assert a.keys.gens() == (1, 1) and b.keys.gens() == (1, 1), "первого поколения ключей нет у одной из сторон"
    assert subjects(a.identity.calls_of("peer_admin_put")[-1]["bindings"]) == [PEER_SUBJECT]
    assert subjects(b.identity.calls_of("peer_admin_put")[-1]["bindings"]) == [ADMIN_SUBJECT]
    put = b.host.calls_of("peer_put")[-1]
    assert (put["priv"], put["peer_pub"], put["psk"]) == (NEW_PEER_PRIV, NEW_SELF_PUB, NEW_PSK), \
        "принявший поставил не те ключи, что пригласивший выпустил к pair_ok"
    assert a.pair_view().state == "linked" and b.pair_view().state == "linked"
    assert a.admin_view().named and b.admin_view().named
    assert (int(pb.pair_port), int(pb.peer_port)) == (PEER_LINK_PORT, PAIR_PORT), \
        "порт второй стороны у принявшего — не из приглашения"
    assert (int(pa.pair_port), int(pa.peer_port)) == (PAIR_PORT, PAIR_PORT)
    for side in (a, b):
        paired = side.events.of("evt_reservePair_paired")
        assert len(paired) == 1 and paired[0].fields.get("invite") == invited.invite.id, \
            f"«пара встала» у {side.name} сказано не один раз"
    assert a.pairing.invite() is None and b.pairing.invite() is None
    assert a.pairing.pairing_link() is None and b.pairing.pairing_link() is None


def test_a_failure_inside_the_acceptor_fixation_leaves_nothing_half_written_and_is_retried(acceptor: Rig):
    """Цена ошибки: у принявшего строка пары без ключей переезда или роли (сбой посреди записи) — либо после сбоя
    шаг не повторяется и пара остаётся только у пригласившего."""
    inv = to_acceptor_connected(acceptor)
    acceptor.identity.reset("peer_admin_put").raises("peer_admin_put", RuntimeError("DUMMY identity down"))
    acceptor.pairing.word_in(inv.ok_word(), sid=SID)
    acceptor.drain()
    assert acceptor.store.peer() is None, "строка пары записана без роли"
    assert acceptor.keys.gens() == (0, 0), "ключи переезда записаны без строки пары"
    assert acceptor.pair_view().state == "connected" and acceptor.events.of("evt_reservePair_paired") == []
    acceptor.identity.reset("peer_admin_put").answer("peer_admin_put", None)
    acceptor.clock.shift(seconds=12)
    acceptor.drain()
    peer = acceptor.store.peer()
    assert peer is not None and acceptor.keys.gens() == (1, 1), "шаг после сорванной фиксации не повторён"
    assert acceptor.pair_view().state == "linked" and len(acceptor.events.of("evt_reservePair_paired")) == 1


def test_a_failure_inside_the_pairing_fixation_leaves_nothing_half_written(inviter: Rig):
    """Цена ошибки: сбой записи роли оставляет строку пары без ключей (или ключи без строки) — аварийного кода нет, а
    экран говорит «пара есть»."""
    _invited, acc, _box = to_accepted(inviter)
    inviter.identity.reset("peer_admin_put").raises("peer_admin_put", RuntimeError("DUMMY identity down"))
    try:
        inviter.pairing.word_in(acc.admin_word(), sid=SID)
    except RuntimeError:
        pass
    inviter.drain()
    assert inviter.store.peer() is None, "строка пары записана без роли"
    assert inviter.keys.gens() == (0, 0), "ключи переезда записаны без строки пары"
    assert inviter.pair_view().state == "accepted", "автомат ушёл из «принято» при сорванной фиксации"
