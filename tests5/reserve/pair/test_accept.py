"""`Pairing.accept_check` (ничего не пишет) и `accept_go` («🛟 Подключиться»): отказы строки приглашения кодами,
предупреждения, линк принявшего на ключах приглашения; строки `pair.T08`, `T09`, `T10`."""
from __future__ import annotations

import base64

import pytest

from awgbot.agent.channels.telegram.model import Adapter
from awgbot.agent.reserve.pair.api import LinkRefused
from awgbot.agent.wire import token as wtoken
from awgbot.agent.wire.pair import invite as winvite

from ._make import (CHANNEL_PORT, INV_PEER_PRIV, INV_SELF_PUB, INVITER4, LINE, PEER_HOST, PEER_LINK_PORT, VERSION,
                    Rig, TestInviter, refusal_code, unix)


def _quiet(rig: Rig) -> None:
    """Ничего не записано и у службы хоста ничего не тронуто."""
    assert rig.host_writes() == [], f"линк тронут: {rig.host_writes()}"
    assert rig.rules() == [], f"автомат pair сделал переход: {rig.rules()}"
    assert rig.conf.puts == [], f"настройка записана: {rig.conf.puts}"
    assert rig.pairing.invite() is None and rig.store.peer() is None


def _damaged(token: str) -> str:
    body = token[len(winvite.PREFIX):]
    mid = len(body) // 2
    swap = "A" if body[mid] != "A" else "B"
    return winvite.PREFIX + body[:mid] + swap + body[mid + 1:]


def _newer_form(token: str) -> str:
    b64 = token[len(winvite.PREFIX):]
    raw = base64.urlsafe_b64decode(b64 + "=" * (-len(b64) % 4))
    body = raw[:-wtoken.SUM]
    return wtoken.wrap(winvite.PREFIX, bytes([wtoken.FORMAT + 1]) + body[1:])


def test_a_good_invitation_is_described_and_nothing_is_written(acceptor: Rig):
    """Цена ошибки: проверка строки поднимает линк или пишет запись — админ, который передумал, остаётся с
    полуподключением к чужому серверу."""
    inv = TestInviter(acceptor.clock)
    info = acceptor.pairing.accept_check(inv.token())
    assert (info.host, info.port, info.version) == (PEER_HOST, PEER_LINK_PORT, VERSION)
    assert info.warn == () and info.ask_version is False and info.has_gateway is True
    _quiet(acceptor)


@pytest.mark.parametrize("text,want", [("hello", "not_token"), ("AWGJ1.abcdef", "not_token")])
def test_not_an_invitation_is_not_token(acceptor: Rig, text: str, want: str):
    """Цена ошибки: админ вставил строку подключения шлюза или просто текст — ему говорят «повреждено» и он ищет
    поломку там, где её нет."""
    with pytest.raises(Exception) as got:
        acceptor.pairing.accept_check(text)
    assert refusal_code(got.value) == want
    _quiet(acceptor)


def test_a_corrupted_character_is_damaged_and_a_newer_frame_is_newer_form(acceptor: Rig):
    """Цена ошибки: «обнови бот» на испорченную при копировании строку (или «повреждено» на строку нового формата)
    — админ делает не то, что поможет."""
    token = TestInviter(acceptor.clock).token()
    with pytest.raises(Exception) as got:
        acceptor.pairing.accept_check(_damaged(token))
    assert refusal_code(got.value) == "damaged"
    with pytest.raises(Exception) as got:
        acceptor.pairing.accept_check(_newer_form(token))
    assert refusal_code(got.value) == "newer_form"
    _quiet(acceptor)


def test_an_expired_invitation_names_its_time(acceptor: Rig):
    """Цена ошибки: срок вышел, а принявший поднимает линк к приглашению, которого у пригласившего уже нет."""
    inv = TestInviter(acceptor.clock, expires_in=-60)
    with pytest.raises(Exception) as got:
        acceptor.pairing.accept_check(inv.token())
    assert refusal_code(got.value) == "expired"
    assert unix(str(got.value.data["expires"])) == inv.expires, "в отказе не срок приглашения"
    _quiet(acceptor)


def test_a_server_with_a_pair_refuses_another_and_names_its_peer(acceptor: Rig):
    """Цена ошибки: вторая пара поверх живой — ключи и строка прежней пары перезаписаны молча."""
    acceptor.seed_peer(role="acceptor", name="Gamma")
    with pytest.raises(Exception) as got:
        acceptor.pairing.accept_check(TestInviter(acceptor.clock).token())
    assert refusal_code(got.value) == "paired"
    assert got.value.data.get("peer") == "Gamma"


def test_its_own_invitation_is_refused(acceptor: Rig):
    """Цена ошибки: сервер сопрягается сам с собой — пара, в которой «второй сервер» — он же."""
    invited = acceptor.pairing.issue()
    calls = len(acceptor.host_writes())
    with pytest.raises(Exception) as got:
        acceptor.pairing.accept_check(invited.token)
    assert refusal_code(got.value) == "own"
    assert len(acceptor.host_writes()) == calls, "проверка своей строки тронула линк"


def test_another_line_is_a_release_refusal_with_the_needed_release(acceptor: Rig):
    """Цена ошибки: сервер другой линии поднимает линк и стучится сессией, которая кончится `need_release`, — админ
    узнаёт про выпуск только по молчанию."""
    with pytest.raises(Exception) as got:
        acceptor.pairing.accept_check(TestInviter(acceptor.clock, version="5.1.0", line="5.1.0").token())
    assert refusal_code(got.value) == "release"
    assert got.value.data.get("need") == "5.1.0"
    _quiet(acceptor)


def test_another_line_is_said_before_readiness(acceptor: Rig):
    """Цена ошибки: админу говорят «включи готовность», он включает — и получает «нужен другой выпуск»."""
    acceptor.conf.change("reserve.ready", False)
    with pytest.raises(Exception) as got:
        acceptor.pairing.accept_check(TestInviter(acceptor.clock, version="5.1.0", line="5.1.0").token())
    assert refusal_code(got.value) == "release"


def test_readiness_off_refuses(acceptor: Rig):
    """Цена ошибки: сервер, который не готов быть резервом, встаёт в пару — его выбирают для переезда зря."""
    acceptor.conf.change("reserve.ready", False)
    with pytest.raises(Exception) as got:
        acceptor.pairing.accept_check(TestInviter(acceptor.clock).token())
    assert refusal_code(got.value) == "not_ready"


def test_another_awg_generation_refuses_and_names_both(acceptor: Rig):
    """Цена ошибки: пара серверов разных поколений AmneziaWG — клоны пользователей не поднимутся при переезде."""
    with pytest.raises(Exception) as got:
        acceptor.pairing.accept_check(TestInviter(acceptor.clock, gen=3).token())
    assert refusal_code(got.value) == "awg_gen"
    assert (got.value.data.get("mine"), got.value.data.get("theirs")) == (2, 3)


def test_without_telegram_here_the_check_refuses(acceptor: Rig):
    """Цена ошибки: резерв собирается без бота на этом сервере — после переезда пользователям некому ответить."""
    acceptor.set(acceptor.telegram, "adapter", Adapter(on=False))
    with pytest.raises(Exception) as got:
        acceptor.pairing.accept_check(TestInviter(acceptor.clock).token())
    assert refusal_code(got.value) == "no_telegram"
    _quiet(acceptor)


def test_no_own_gateway_is_a_warning_not_a_refusal(acceptor: Rig):
    """Цена ошибки: сервер без шлюза не может подключиться вовсе — либо подключается, не узнав, что его
    пользователи не переедут."""
    acceptor.set(acceptor.slots, "list", [])
    info = acceptor.pairing.accept_check(TestInviter(acceptor.clock).token())
    assert info.warn == ("no_gateway",) and info.has_gateway is False


def test_a_newer_inviter_is_a_question_not_a_refusal(acceptor: Rig):
    """Цена ошибки: выпуск пригласившего новее — подключение отказано (или не предложено сначала обновиться)."""
    x, y = VERSION.split(".")[:2]
    newer = f"{x}.{int(y) + 1}.0"
    info = acceptor.pairing.accept_check(TestInviter(acceptor.clock, version=newer).token())
    assert info.ask_version is True and info.version == newer


# ── accept_go ────────────────────────────────────────────────────────────────
def test_connect_brings_the_link_up_on_the_invitation_keys(acceptor: Rig):
    """Цена ошибки: линк принявшего поднят не на ключах из строки или не к адресу пригласившего — сессия
    сопряжения не встанет никогда."""
    inv = TestInviter(acceptor.clock)
    got = acceptor.pairing.accept_go(inv.token(), False)
    joins = acceptor.host.calls_of("join")
    assert len(joins) == 1, "линк принявшего поднимался не один раз"
    j = joins[0]
    assert (j["priv"], j["peer_pub"]) == (INV_PEER_PRIV, INV_SELF_PUB), "линк не на ключах приглашения"
    assert j["endpoint"] == f"{PEER_HOST}:{PEER_LINK_PORT}"
    assert j["link"].pair_id == inv.pair_id
    assert (got.id, got.role, got.state) == (inv.pair_id, "acceptor", "waiting")
    assert ("reserve.rf_via_mine", False) in acceptor.conf.puts, "«Шлюзы для резерва» не записаны"
    assert acceptor.fired("T08"), f"подключение не по строке T08: {acceptor.rules()}"


def test_the_acceptor_pairing_session_goes_to_the_inviter_in_the_30_with_its_hello(acceptor: Rig):
    """Цена ошибки: сеанс принявшего стучится не туда или без своего первого слова — сопряжение не начинается."""
    inv = TestInviter(acceptor.clock)
    acceptor.pairing.accept_go(inv.token(), True)
    link = acceptor.pairing.pairing_link()
    assert link is not None
    assert (link.addr, int(link.port)) == (INVITER4, CHANNEL_PORT)
    hello = link.hello
    assert hello is not None and hello.pair == inv.pair_id
    assert len(hello.eph) == 64 and bytes.fromhex(hello.eph), "разовый ключ не 32 байта hex"
    assert (hello.version, hello.line, hello.name, hello.bot) == (VERSION, LINE, "Alpha", "alpha_bot")


def test_connecting_drops_an_own_invitation_first(acceptor: Rig):
    """Цена ошибки: своё приглашение живо, пока сервер подключается к чужому, — два сопряжения на одном линке."""
    acceptor.pairing.issue()
    acceptor.host.reset("rollback").answer("rollback", None)
    inv = TestInviter(acceptor.clock)
    acceptor.pairing.accept_go(inv.token(), True)
    ops = acceptor.host_writes()
    assert "rollback" in ops and ops.index("rollback") < ops.index("join"), "своё приглашение не снято до подключения"
    got = acceptor.pairing.invite()
    assert (got.id, got.role) == (inv.pair_id, "acceptor")
    assert acceptor.fired("T09"), f"не по строке T09: {acceptor.rules()}"


@pytest.mark.parametrize("make_token,want", [
    (lambda r: TestInviter(r.clock, expires_in=-1).token(), "expired"),
    (lambda r: TestInviter(r.clock, version="5.1.0", line="5.1.0").token(), "release"),
    (lambda r: "garbage", "not_token"),
])
def test_connect_refuses_as_the_check_and_writes_nothing(acceptor: Rig, make_token, want):
    """Цена ошибки: «Подключиться» обходит проверки строки — линк к приглашению, которое не годится."""
    with pytest.raises(Exception) as got:
        acceptor.pairing.accept_go(make_token(acceptor), True)
    assert refusal_code(got.value) == want
    _quiet(acceptor)


def test_connect_without_telegram_refuses(acceptor: Rig):
    """Цена ошибки: проверка бота есть только в проверке строки — «Подключиться» по старой кнопке её обходит."""
    acceptor.set(acceptor.telegram, "adapter", Adapter(on=False))
    with pytest.raises(Exception) as got:
        acceptor.pairing.accept_go(TestInviter(acceptor.clock).token(), True)
    assert refusal_code(got.value) == "no_telegram"
    _quiet(acceptor)


def test_a_failed_join_is_a_link_refusal_and_leaves_no_connection(acceptor: Rig):
    """Цена ошибки: линк не встал, а запись принявшего есть — сеанс стучится в никуда до конца срока."""
    acceptor.host.reset("join").raises("join", LinkRefused("link_down", "DUMMY tail"))
    with pytest.raises(Exception) as got:
        acceptor.pairing.accept_go(TestInviter(acceptor.clock).token(), True)
    assert refusal_code(got.value) == "link"
    assert (got.value.data.get("step"), got.value.data.get("code")) == ("join", "link_down")
    assert acceptor.pairing.invite() is None and acceptor.pairing.live() is False
    ops = acceptor.host_writes()
    assert ops.index("join") < len(ops) - 1 and ops[-1] == "rollback", f"после отказа линк не снят: {ops}"
    assert acceptor.pairing.pairing_link() is None and acceptor.conf.puts == []


def test_the_firewall_is_redrawn_after_the_record_and_its_failure_rolls_the_connection_back(acceptor: Rig):
    """Цена ошибки: линк к чужому серверу поднят, а карантина на нём нет (перерисовка не прошла молча) — либо
    перерисовка идёт до записи и карантин рисуется по состоянию «подключения нет»."""
    seen: list[str] = []

    def sync(*args: object, **kwargs: object) -> object:
        seen.append(acceptor.pair_view().state)
        raise RuntimeError("DUMMY firewall")
    acceptor.firewall.reset("sync").answer_with("sync", sync)
    with pytest.raises(RuntimeError):
        acceptor.pairing.accept_go(TestInviter(acceptor.clock).token(), True)
    assert seen == ["waiting"], "перерисовка файервола — не после фиксации подключения"
    acceptor.firewall.reset("sync").answer("sync", "ok")
    acceptor.drain()
    assert acceptor.pairing.live() is False and acceptor.pairing.invite() is None
    ops = acceptor.host_writes()
    assert "join" in ops and ops[-1] == "rollback", f"подключение не откатано: {ops}"
    assert acceptor.events.of("evt_reservePair_invite_progress") == []
