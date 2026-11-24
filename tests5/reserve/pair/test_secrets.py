"""Секреты сопряжения — только в памяти процесса: кода, ключа сопряжения, общего секрета разовых ключей и ключей
линка из `pair_ok` нет в базе (строки автомата, очередь действий, журнал переходов, состояние), в событиях,
отказах и исходах."""
from __future__ import annotations

import base64

import pytest

from awgbot.agent.reserve.pair.model import LinkPeerPut
from awgbot.agent.wire import sas

from ._make import (INV_PEER_PRIV, NEW_PEER_PRIV, NEW_PSK, SID, Rig, TestInviter, link_acceptor, link_inviter,
                    refusal_code, to_acceptor_connected, to_connected)


def _forms(*values: str | bytes) -> list[str]:
    out: list[str] = []
    for v in values:
        if isinstance(v, bytes):
            out += [v.hex(), base64.b64encode(v).decode(), base64.urlsafe_b64encode(v).decode().rstrip("=")]
        elif v:
            out += [v, sas.show(v) if len(v) == sas.LENGTH else v]
    return [x for x in out if x]


def _leaks(rig: Rig, secrets: list[str]) -> list[str]:
    places = {"база": rig.db_text(), "события": repr(rig.events.emitted), "строка pair": repr(rig.engine.row("pair")),
              "строка peer_admin": repr(rig.engine.row("peer_admin"))}
    return [f"{where}: {s[:12]}…" for where, text in places.items() for s in secrets if s in text]


def test_the_inviter_keeps_no_pairing_secret_anywhere(inviter: Rig):
    """Цена ошибки: код или ключ сопряжения лежат в базе (копия, реплика, журнал) — тот, кто прочёл базу,
    сопрягается вместо второго сервера; ключи линка из конверта — в открытом виде у агента."""
    _invited, acc = link_inviter(inviter)
    secrets = _forms(acc.code, acc.kp, acc.k, NEW_PEER_PRIV, NEW_PSK)
    assert _leaks(inviter, secrets) == [], "секрет сопряжения вне памяти"


def test_the_acceptor_keeps_no_pairing_secret_anywhere(acceptor: Rig):
    """Цена ошибки: ключи линка, пришедшие конвертом, и ключ сопряжения у принявшего лежат в базе."""
    inv = link_acceptor(acceptor)
    secrets = _forms(inv.code, inv.kp, NEW_PEER_PRIV, NEW_PSK)
    assert _leaks(acceptor, secrets) == [], "секрет сопряжения вне памяти"


def test_the_acceptor_shows_no_secret_while_pairing(acceptor: Rig):
    """Цена ошибки: разовый ключ, код или ключ сопряжения принявшего видны до пары — в базе, событии «подключился»,
    исходе шага ключей или в печати того, чем сеанс ведёт сессию сопряжения."""
    inv = to_acceptor_connected(acceptor)
    link = acceptor.pairing.pairing_link()
    assert link is not None and link.key
    assert all(s not in repr(link) for s in _forms(link.key, inv.code, inv.kp)), "ключ в печати PairingLink"
    assert _leaks(acceptor, _forms(inv.code, inv.kp)) == [], "секрет сопряжения вне памяти до пары"
    acceptor.pairing.word_in(inv.ok_word(), sid=SID)
    assert _leaks(acceptor, _forms(inv.code, inv.kp, NEW_PEER_PRIV, NEW_PSK)) == [], "конверт лёг в очередь действий"
    got = acceptor.pairing.execute(LinkPeerPut(), "pair:e:1:0")
    assert all(s not in repr(got) for s in _forms(inv.code, inv.kp, NEW_PEER_PRIV, NEW_PSK)), "секрет в исходе шага"
    acceptor.drain()
    assert acceptor.pairing.pairing_link() is None, "после пары сеансу всё ещё отдаётся ключ сессии сопряжения"
    assert _leaks(acceptor, _forms(inv.code, inv.kp, NEW_PEER_PRIV, NEW_PSK)) == []


def test_a_connected_invitation_keeps_the_code_in_memory_only(inviter: Rig):
    """Цена ошибки: код сопряжения записан на диск до ввода — его читают до админа."""
    _invited, acc = to_connected(inviter)
    assert _leaks(inviter, _forms(acc.code, acc.kp, acc.k)) == []


def test_answers_of_code_entry_carry_no_code(inviter: Rig):
    """Цена ошибки: ответ на неверный код несёт верный (или ключ сопряжения) — экран показывает его."""
    _invited, acc = to_connected(inviter)
    got = inviter.pairing.code_in("000000")
    assert all(s not in repr(got) for s in _forms(acc.code, acc.kp))


def test_refusals_carry_no_token_or_keys(acceptor: Rig):
    """Цена ошибки: строка приглашения (в ней закрытый ключ линка) уходит в текст отказа — в журнал действий и чат."""
    inv = TestInviter(acceptor.clock, expires_in=-60)
    token = inv.token()
    with pytest.raises(Exception) as got:
        acceptor.pairing.accept_check(token)
    assert refusal_code(got.value) == "expired"
    text = repr(got.value) + str(got.value) + repr(getattr(got.value, "data", {}))
    assert token not in text and token[6:40] not in text, "строка приглашения в отказе"
    assert all(s not in text for s in _forms(base64.b64decode(INV_PEER_PRIV), INV_PEER_PRIV)), "ключ из строки в отказе"
