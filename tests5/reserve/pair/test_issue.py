"""`Pairing.issue` («📤 Пригласить»): проверки до линка, линк на ключах приглашения, строка приглашения, прежнее
приглашение снимается; строки `pair.T01`, `T02`, `T03`."""
from __future__ import annotations

import base64

import pytest

from awgbot.agent.identity.model import Binding, Participant
from awgbot.agent.kernel.host.errors import HostRefusal, HostRefused
from awgbot.agent.reserve.pair.api import LinkRefused
from awgbot.agent.reserve.pair.model import INVITE_S
from awgbot.agent.wire.pair import invite as winvite

from ._make import (ACCEPTOR4, INV_PEER_PRIV, INV_SELF_PUB, LINE, OWN_HOST, PAIR_CIDR, PAIR_PORT, VERSION, Rig,
                    refusal_code, unix)


def test_issue_stages_the_link_and_the_token_carries_its_keys_and_the_inviters_address(inviter: Rig):
    """Цена ошибки: строка приглашения не та, что поднята у службы хоста (чужой ключ, не тот адрес /30, не тот
    порт), — принявший поднимает линк, который никуда не ведёт, а администратор не знает почему."""
    invited = inviter.pairing.issue()
    tok = winvite.decode(invited.token)
    staged = inviter.host.calls_of("stage")
    assert len(staged) == 1, "линк приглашения ставился не один раз"
    link = staged[0]["link"]
    assert (str(link.net), int(link.port), link.pair_id) == (PAIR_CIDR, PAIR_PORT, invited.invite.id)
    assert tok.pair_id == invited.invite.id and len(tok.pair_id) == 16
    assert (tok.version, tok.line) == (VERSION, LINE), "в строке не свой выпуск и линия — ранний отказ не сработает"
    assert (tok.host, tok.pair_port, tok.peer_addr) == (OWN_HOST, PAIR_PORT, ACCEPTOR4)
    assert tok.inviter_pub == base64.b64decode(INV_SELF_PUB), "в строке не открытый ключ, поднятый службой хоста"
    assert tok.peer_priv == base64.b64decode(INV_PEER_PRIV), "в строке не ключ принимающей стороны от службы хоста"
    assert tok.expires == unix(inviter.clock.clock.after(INVITE_S)), "срок приглашения не час"
    assert invited.stale == ""
    got = inviter.pairing.invite()
    assert (got.id, got.role, got.state, got.sessions) == (invited.invite.id, "inviter", "waiting", 0)
    assert inviter.fired("T01"), f"переход не по строке T01: {inviter.rules()}"


def test_a_new_issue_drops_the_previous_invitation_first(inviter: Rig):
    """Цена ошибки: два живых приглашения — по старой строке подключается кто угодно, у кого она осталась в чате."""
    first = inviter.pairing.issue()
    second = inviter.pairing.issue()
    assert second.invite.id != first.invite.id, "новое приглашение с прежним номером"
    assert second.stale == first.invite.id, "номер прежнего приглашения не отдан — его сообщение не снимут"
    assert inviter.host_writes() == ["stage", "rollback", "stage"], "прежний линк не снят до нового"
    assert inviter.pairing.invite().id == second.invite.id
    assert inviter.fired("T02"), f"второе приглашение не по строке T02: {inviter.rules()}"


def _no_telegram_binding(rig: Rig) -> None:
    root = Binding(provider="cli", subject="root", label="", handle="", seen_at=None, seen_by=None,
                   created_at=rig.clock.moment())
    rig.set(rig.identity, "admin", Participant(id=1, name="", roles=["admin"], bindings=[root], chat=None))


def _adapter_off(rig: Rig) -> None:
    from awgbot.agent.channels.telegram.model import Adapter
    rig.set(rig.telegram, "adapter", Adapter(on=False))


CASES = {
    "paired": lambda r: r.seed_peer(),
    "no_telegram_adapter": _adapter_off,
    "no_telegram_binding": _no_telegram_binding,
    "not_ready": lambda r: r.conf.change("reserve.ready", False),
    "no_host": lambda r: r.set(r.configs, "own_host", ""),
}


@pytest.mark.parametrize("case", list(CASES))
def test_refusals_before_the_link_write_nothing_and_stage_nothing(inviter: Rig, case: str):
    """Цена ошибки: приглашение без пары условий (бота, готовности, адреса, при живой паре) — линк под карантином
    висит, второй сервер подключается к тому, кто не может быть резервом."""
    CASES[case](inviter)
    with pytest.raises(Exception) as got:
        inviter.pairing.issue()
    want = case.split("_adapter")[0].split("_binding")[0]
    assert refusal_code(got.value) == want, f"отказ не тем кодом: {refusal_code(got.value)}"
    assert inviter.host.calls_of("stage") == [], "линк ставился при отказе до линка"
    assert inviter.pairing.invite() is None and inviter.pairing.live() is False
    assert inviter.pair_view().state == "none"


@pytest.mark.parametrize("first,second,want", [("paired", "no_host", "paired"), ("no_host", "not_ready", "no_host")])
def test_refusal_order_is_pair_then_address_then_readiness(inviter: Rig, first: str, second: str, want: str):
    """Цена ошибки: администратору с живой парой говорят «включи готовность» — он включает и снова получает отказ."""
    CASES[first](inviter)
    CASES[second](inviter)
    with pytest.raises(Exception) as got:
        inviter.pairing.issue()
    assert refusal_code(got.value) == want


def test_a_failed_stage_is_a_link_refusal_with_its_step_and_code_and_rolls_back(inviter: Rig):
    """Цена ошибки: после сорванной постановки на хосте остаётся конфиг со штампом приглашения, а у агента —
    приглашение, по которому подключиться нельзя."""
    inviter.host.reset("stage").raises("stage", LinkRefused("self_install", "DUMMY tail"))
    with pytest.raises(Exception) as got:
        inviter.pairing.issue()
    assert refusal_code(got.value) == "link"
    assert getattr(got.value, "data", {}).get("step") == "stage"
    assert getattr(got.value, "data", {}).get("code") == "self_install"
    assert "rollback" in inviter.host_writes()[1:], "после отказа постановки линк не снят"
    assert inviter.pairing.invite() is None and inviter.pair_view().state == "none"


def test_a_host_refusal_at_the_stage_rolls_back_and_leaves_no_invitation(inviter: Rig):
    """Цена ошибки: служба хоста не ответила на постановке — агент считает приглашение выпущенным."""
    inviter.host.reset("stage").raises("stage", HostRefused(HostRefusal(op="link.pair_stage", code="busy")))
    with pytest.raises(Exception):
        inviter.pairing.issue()
    assert "rollback" in inviter.host.ops(), "после отказа службы хоста линк не снят"
    assert inviter.pairing.invite() is None and inviter.pairing.live() is False


def test_the_token_is_shown_once_and_never_read_back(inviter: Rig):
    """Цена ошибки: строка приглашения (в ней закрытый ключ линка) читается экраном снова — её видит каждый, кто
    откроет раздел позже."""
    invited = inviter.pairing.issue()
    assert invited.token.startswith(winvite.PREFIX)
    assert invited.token not in repr(inviter.pairing.invite()), "строка приглашения в ресурсе экрана"
    assert invited.token not in repr(inviter.events.emitted), "строка приглашения в событии"
