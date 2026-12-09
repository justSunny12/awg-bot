"""Причина отказа шлюза в событии о расхождении (`evt_gateway_config_drift`: `reason`, `key`, `n`, `os`) — из ответа
на текущий документ, одна: документ, отвергнутый целиком, иначе отказ транзакции env + link (он один на оба
раздела); причины токена, почты и аплинка сюда не идут.

Цена ошибки: бот сервера называет не ту причину (отказ токена вместо отказа обвязки) или вовсе молчит, почему шлюз
не применил конфигурацию; смена одной лишь причины повторяет то же уведомление.
"""
from __future__ import annotations

from awgbot.agent.wire.gwchan import doc
from awgbot.agent.wire.gwchan.reasons import Reason

from ._make import Sess, bundle_of, first_doc, settled

DRIFT = "evt_gateway_config_drift"
WHY_FIELDS = ("reason", "key", "n", "os")


def _settled(w, n=1):
    w.usable_slot(n)
    s = Sess(w, n)
    d = first_doc(s)
    settled(s, d, bundle=bundle_of(d), link_contract=doc.LINK_CONTRACT)
    return s, d


def _refused(w, failed, *, env_drift=True):
    """Шлюз на связи отверг разделы текущего документа (`failed`); `env_drift` — строка обвязки разошлась."""
    s, d = _settled(w)
    if env_drift:
        s.delta(bundle={**bundle_of(d), "lan_mode": "1"})
    s.ack(d, failed=failed)
    s.settle()
    w.tick("slots.drift")
    return s, d


def _why(w):
    return [{k: e.fields[k] for k in WHY_FIELDS if k in e.fields} for e in w.events("slots").of(DRIFT)]


def test_the_event_carries_the_reason_of_the_unit_in_parts(w):
    _refused(w, {"env": Reason("link_down", k="no_handshake", n=90, d="DUMMY: нет рукопожатия")})
    assert _why(w) == [{"reason": "link_down", "key": "no_handshake", "n": 90, "os": "DUMMY: нет рукопожатия"}]


def test_empty_parts_of_the_reason_are_not_named(w):
    _refused(w, {"env": Reason("write")})
    assert _why(w) == [{"reason": "write"}]


def test_the_unit_reason_wins_over_the_token_and_the_link(w):
    _refused(w, {"bot": Reason("bot_refused"), "link": Reason("link_down"), "env": Reason("unit", k="reassert")})
    assert _why(w) == [{"reason": "unit", "key": "reassert"}]


def test_the_link_reason_wins_over_the_token(w):
    _refused(w, {"bot": Reason("bot_refused"), "link": Reason("write", k="link_write")}, env_drift=False)
    assert _why(w) == [{"reason": "write", "key": "link_write"}]


def test_a_document_refused_whole_names_its_own_reason(w):
    _refused(w, {"*": Reason("peer_net_overlap", k="198.51.100.0/24")})
    assert _why(w) == [{"reason": "peer_net_overlap", "key": "198.51.100.0/24"}]


def test_another_reason_for_the_same_set_is_not_said_again(w):
    """Подпись набора — расхождение и документ, не причина: та же картина с другим текстом отказа не повторяется."""
    s, d = _refused(w, {"env": Reason("write")})
    s.ack(d, failed={"env": Reason("unit", d="DUMMY")})
    s.settle()
    w.tick("slots.drift")
    assert _why(w) == [{"reason": "write"}]


def test_a_refusal_of_the_token_alone_gives_no_drift_reason(w):
    _refused(w, {"bot": Reason("bot_refused")})
    assert _why(w) == []
