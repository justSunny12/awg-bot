"""Действия модуля слотов сервера, открытые экранам: локальные подсети и VPN-транзит, снятие слота,
смена ключей с предложением шлюзу, бот шлюза, замер пинга — тела операций договора на стенде модуля.

- подсети: годные пишутся целиком, каждая не взятая — с кодом и полями, по которым бот соберёт
  прежние слова (пространство, соседняя подсеть и оба адреса в туннеле); убрать все при VPN-транзите
  — `lan_needed`, ни одной годной — `lan_refused` с первыми тремя отказами, список слота прежний;
  прежнее имя (`set_lan_subnets`) отвечает теми же словами, что прежде;
- VPN-транзит: без подсети — `lan_needed`, без устройства — `no_device`, слота нет — `no_slot`;
  включение пишет режим и зовёт доставку шлюзам сразу;
- снятие: отказ перекладки трафика — `switch` со словами обвязки, слот на месте; ответ называет
  устройство, несёт ли трафик другой слот, строку токена, оставшуюся в файле окружения;
- смена ключей: стадия и предложение шлюзу портом слушателя — ушло или нет;
- бот шлюза: токен с ответом Telegram сверяется по нему и запоминает, кто он; «без бота» и токен
  зовут доставку сразу и отвечают, на связи ли шлюз; чтение бота — убрать можно только у шлюза новой
  формы с ботом;
- гостевой экземпляр — подсетям и транзиту отказ до тела.

Цена ошибки: другой код — бот скажет не те слова или промолчит; подсети, записанные при отказе, —
опечатка стирает список; снятие, ответившее «снят» при неудавшейся перекладке, — трафик в никуда;
токен без ответа Telegram в памяти — карточка без ссылки на бота шлюза.
"""
from __future__ import annotations

import pytest

from awgbot.agent.routing._active import RT_ACTIVE_KEY
from awgbot.agent.slots import model as m
from awgbot.agent.slots.acts import model as acts
from awgbot.agent.slots.link.ops import HostError
from awgbot.agent.slots.mark import _lan
from awgbot.agent.slots.wire import Wire
from awgbot.common.gwchan import id1
from awgbot.proto.errors import ApiError
from tests.slotslinkstand import SERVER_BOT, Stand

pytestmark = pytest.mark.unit

TOKEN_A = "222222222:DUMMY-token-of-the-gateway-bot-a"
TOKEN_B = "333333333:DUMMY-token-of-the-gateway-bot-b"


@pytest.fixture()
def st(tmp_path):
    stand = Stand(tmp_path / "acts.db")
    yield stand
    stand.close()


def _why(e: pytest.ExceptionInfo[ApiError]) -> object:
    return e.value.data.get("why")


# ── подсети ──────────────────────────────────────────────────────────────────

def test_good_subnets_are_written_and_each_refused_one_has_its_code(st):
    st.slot(1)
    got = st.mark.lan_nets(1, "192.168.1.0/24, 8.8.8.0/24; foo fd00::/64 10.0.0.0/8 192.168.5.7/32 "
                              "10.8.0.0/25 10.99.99.0/30 192.168.1.128/25")
    assert got.kept == ["192.168.1.0/24"] and st.w.gws[1].lan_subnets == ["192.168.1.0/24"]
    assert [(r.entry, r.why) for r in got.refused] == [
        ("8.8.8.0/24", "public"), ("foo", "format"), ("fd00::/64", "ipv6"), ("10.0.0.0/8", "wide"),
        ("192.168.5.7/32", "host"), ("10.8.0.0/25", "users"), ("10.99.99.0/30", "link"),
        ("192.168.1.128/25", "overlap")]
    assert [(t.real, t.twin) for t in got.twins] == [tuple(x) for x in st.lanmap.twins(st.w.gws[1])]
    assert st.w.calls_of("channel_touch"), "подсети шлюзу — сразу"


def test_the_legacy_name_says_the_same_words_as_before(st):
    st.slot(1)
    res = _lan.set_lan_subnets(st.mark, 1, "192.168.1.0/24 8.8.8.0/24 foo")
    assert res["kept"] == ["192.168.1.0/24"]
    assert res["rejected"] == [("8.8.8.0/24", "нужна частная подсеть: 10.0.0.0/8, 172.16.0.0/12 или 192.168.0.0/16"),
                               ("foo", "не похоже на подсеть")]


def test_more_than_the_limit_is_refused_by_count(st):
    st.slot(1)
    nets = " ".join(f"192.168.{n}.0/24" for n in range(acts.LAN_SUBNETS_MAX + 1))
    got = st.mark.lan_nets(1, nets)
    assert len(got.kept) == acts.LAN_SUBNETS_MAX and [r.why for r in got.refused] == ["many"]


def test_reserved_and_twin_clash_carry_what_the_words_need(st, monkeypatch):
    st.slot(1)
    space = st.ports.lan.space()
    inside = next(iter(space.subnets(new_prefix=24)))
    got = st.mark.lan_nets(1, f"192.168.1.0/24 {inside}")
    [reserved] = got.refused
    assert (reserved.why, reserved.other) == ("reserved", str(space))
    monkeypatch.setattr(st.ports.lan, "twin_clash",
                        lambda slot, net, kept, *sp: "192.168.1.0/24" if str(net) == "172.16.4.0/24" else "")
    got = st.mark.lan_nets(1, "192.168.1.0/24 172.16.4.0/24")
    clash = got.refused[0]
    assert (clash.why, clash.other) == ("twin", "192.168.1.0/24")
    assert clash.twin == str(st.ports.lan.twin_net(1, "172.16.4.0/24", space))
    assert clash.other_twin == str(st.ports.lan.twin_net(1, "192.168.1.0/24", space))


def test_nothing_good_keeps_the_list_and_says_the_first_refusals(st):
    st.slot(1, lan_subnets=["192.168.1.0/24"])
    with pytest.raises(ApiError) as e:
        st.mark.lan_nets(1, "8.8.8.0/24 foo fd00::/64 1.1.1.0/24")
    assert _why(e) == m.LAN_REFUSED
    assert [(r["entry"], r["why"]) for r in e.value.data["refused"]] == [
        ("8.8.8.0/24", "public"), ("foo", "format"), ("fd00::/64", "ipv6")]
    assert st.w.gws[1].lan_subnets == ["192.168.1.0/24"], "опечатка стёрла список"


def test_clearing_under_transit_is_refused_and_a_missing_slot_too(st):
    st.slot(1, lan_subnets=["192.168.1.0/24"], lan_mode=1)
    for text in ("", "—", "-"):
        with pytest.raises(ApiError) as e:
            st.mark.lan_nets(1, text)
        assert _why(e) == m.LAN_NEEDED
    assert st.w.gws[1].lan_subnets == ["192.168.1.0/24"]
    with pytest.raises(ApiError) as e:
        st.mark.lan_nets(5, "192.168.1.0/24")
    assert _why(e) == m.NO_SLOT


def test_clearing_without_transit_removes_all(st):
    st.slot(1, lan_subnets=["192.168.1.0/24"])
    got = st.mark.lan_nets(1, "—")
    assert got.kept == [] and got.refused == [] and st.w.gws[1].lan_subnets == []


# ── VPN-транзит ──────────────────────────────────────────────────────────────

def test_transit_needs_a_subnet_and_a_device(st):
    st.slot(1)
    with pytest.raises(ApiError) as e:
        st.peers.lan_mode(1, True)
    assert _why(e) == m.LAN_NEEDED and st.w.gws[1].lan_mode == 0
    st.w.gws[1].lan_subnets = ["192.168.1.0/24"]
    st.w.devs.clear()
    with pytest.raises(ApiError) as e:
        st.peers.lan_mode(1, True)
    assert _why(e) == m.NO_DEVICE
    with pytest.raises(ApiError) as e:
        st.peers.lan_mode(4, False)
    assert _why(e) == m.NO_SLOT


def test_transit_is_written_and_goes_to_the_gateways_at_once(st):
    st.slot(1, lan_subnets=["192.168.1.0/24"])
    st.peers.lan_mode(1, True)
    assert st.w.gws[1].lan_mode == 1 and st.w.calls_of("channel_touch") and st.w.calls_of("reconcile_ssh_access")
    st.peers.lan_mode(1, False)
    assert st.w.gws[1].lan_mode == 0


def test_the_legacy_transit_name_keeps_its_words(st):
    from awgbot.agent.kernel.transit import ServiceError
    st.slot(1)
    with pytest.raises(ServiceError) as e:
        st.peers.set_lan_mode(1, True)
    assert str(e.value) == "сначала задай локальную подсеть шлюза: по ней шлюз находит свой адрес"


@pytest.mark.parametrize("op", ["lan_nets", "lan_mode"])
def test_the_guest_is_refused_before_the_body(st, op):
    st.slot(1, lan_subnets=["192.168.1.0/24"])
    st.w.guest = True
    with pytest.raises(ApiError) as e:
        st.mark.lan_nets(1, "192.168.2.0/24") if op == "lan_nets" else st.peers.lan_mode(1, True)
    assert _why(e) == m.GUEST
    assert st.w.gws[1].lan_subnets == ["192.168.1.0/24"] and st.w.gws[1].lan_mode == 0 and st.w.calls == []


# ── снятие ───────────────────────────────────────────────────────────────────

def test_a_refused_traffic_move_is_a_code_and_the_slot_stays(st, monkeypatch):
    st.slot(1)
    st.slot(2)
    st.link.store.put(RT_ACTIVE_KEY, "1")

    def refuse(slot, *, manual, wait):
        raise HostError("DUMMY: маршрут не переложен")
    monkeypatch.setattr(st.rt, "gateway_switch", refuse)
    with pytest.raises(ApiError) as e:
        st.mark.remove(1)
    assert e.value.data == {"why": m.SWITCH, "detail": "DUMMY: маршрут не переложен"}
    assert sorted(st.w.gws) == [1, 2], "слот снят при неудавшейся перекладке"


def test_the_answer_names_the_device_the_traffic_and_a_token_left_behind(st, monkeypatch):
    st.slot(1)
    st.slot(2)
    st.w.tokens[2] = TOKEN_A
    monkeypatch.setattr(st.ports.h, "forget_gw_bot_token", lambda slot: None, raising=False)
    got = st.mark.remove(2)
    assert (got.device, got.name, got.active) == (st.w.gws[1].device_id + 1, "NASPi", True)
    assert (got.token_var, got.token_path) == ("GW_BOT_TOKEN_2", "/etc/awg-bot/env")
    st.w.tokens.clear()
    got = st.mark.remove(1)
    assert got.active is False and (got.token_var, got.token_path) == ("", ""), "последний снят — трафика нет"


def test_a_slot_without_its_device_is_removed_and_says_so(st):
    st.slot(1)
    st.w.devs.clear()
    got = st.mark.remove(1)
    assert got == acts.Removed(device=None, name="", active=False, token_var="", token_path="")
    assert 1 not in st.w.gws


# ── смена ключей ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("sent", [True, False])
def test_the_new_keys_are_offered_through_the_listener_port(st, sent):
    st.slot(1)
    asked: list[int] = []
    st.ports.nb.channel_rekey = lambda slot: asked.append(slot) or sent   # type: ignore[attr-defined]
    got = st.rekey.rekey(1)
    assert got.sent is sent and got.rekey.stage == "staged" and asked == [1]


def test_a_refused_stage_offers_nothing(st):
    st.slot(1)
    st.w.outdated.add(1)
    asked: list[int] = []
    st.ports.nb.channel_rekey = lambda slot: asked.append(slot) or True    # type: ignore[attr-defined]
    with pytest.raises(ApiError) as e:
        st.rekey.rekey(1)
    assert _why(e) == m.OLD_AGENT and asked == []


# ── бот шлюза ────────────────────────────────────────────────────────────────

def _online(st, slots: set[int]) -> None:
    st.ports.nb.channel_online = lambda slot: slot in slots                # type: ignore[attr-defined]


def test_a_token_with_the_telegram_answer_is_checked_by_it_and_remembered(st):
    st.slot(1)
    _online(st, {1})
    got = st.token.bot_put(1, TOKEN_A, acts.BotMe(id=222222222, username="pi_gw_bot", name="Pi"))
    assert got == acts.BotPut(new_bot=False, online=True)
    assert st.token.identity(1) == {"username": "pi_gw_bot", "name": "Pi"}
    assert st.w.calls_of("channel_touch"), "документ с токеном — шлюзу сразу"
    got = st.token.bot_put(1, TOKEN_B, acts.BotMe(id=333333333, username="other_gw_bot", name="Other"))
    assert got.new_bot is True, "бот сменился — у нового нажать «Запустить»"


def test_the_telegram_answer_naming_another_bot_or_a_taken_name_is_refused(st):
    st.slot(1)
    st.slot(2)
    with pytest.raises(ApiError) as e:
        st.token.bot_put(1, TOKEN_A, acts.BotMe(id=999999999, username="x_bot", name="X"))
    assert (_why(e), e.value.data["bot"]) == (m.BOT, "refused")
    st.w.tokens[2] = TOKEN_B
    st.token.set_identity(2, "pi2_gw_bot", "Pi2")              # ответ Telegram — по нынешнему токену слота
    with pytest.raises(ApiError) as e:
        st.token.bot_put(1, TOKEN_A, acts.BotMe(id=222222222, username="PI2_gw_bot", name="Pi2"))
    assert (_why(e), e.value.data["bot"]) == (m.BOT, "taken") and "шлюза" in str(e.value.data["detail"])
    with pytest.raises(ApiError) as e:
        st.token.bot_put(1, f"{SERVER_BOT}:DUMMY-another-token-of-the-server",
                         acts.BotMe(id=int(SERVER_BOT), username="srv_bot", name="Srv"))
    assert e.value.data["bot"] == "server" and 1 not in st.w.tokens


def test_no_bot_goes_to_the_gateway_at_once_and_says_if_it_is_online(st):
    st.slot(1)
    st.w.tokens[1] = TOKEN_A
    _online(st, set())
    assert st.token.bot_off(1) is False and st.token.off(1) and 1 not in st.w.tokens
    assert st.w.calls_of("channel_touch")
    with pytest.raises(ApiError) as e:
        st.token.bot_off(3)
    assert _why(e) == m.NO_SLOT


def _wire(st) -> Wire:
    return Wire(link=st.link, mark=st.mark, rekey_ops=st.rekey, token=st.token, peers=st.peers,
                chan=None, join=None)  # type: ignore[arg-type]


def test_the_bot_read_removable_only_for_a_new_form_gateway_with_its_bot(st, monkeypatch):
    st.slot(1)
    has = st.ports.nb.has
    monkeypatch.setattr(st.ports.nb, "has", lambda name: name == "gwlink_agent_caps" or has(name))
    w = _wire(st)
    assert w.bot(1) == acts.BotState(token=False, off=False, no_bot=False, removable=False), "прежняя форма канала"
    st.w.caps[1] = [id1.CAP]
    st.w.tokens[1] = TOKEN_A
    assert w.bot(1) == acts.BotState(token=True, off=False, no_bot=False, removable=True)
    st.token.turn_off(1)
    assert w.bot(1) == acts.BotState(token=False, off=True, no_bot=True, removable=False)
    assert w.bot(2) == acts.BotState(token=False, off=False, no_bot=False, removable=False), "номер без слота"


def test_the_ping_is_measured_for_an_existing_slot_only(st, monkeypatch):
    st.slot(1)
    monkeypatch.setattr(st.ports.host, "ping_peer", lambda link_if: 17.0)
    w = _wire(st)
    assert w.ping(1) == 17 and st.link.ping_cached(1)[0] == 17
    with pytest.raises(ApiError) as e:
        w.ping(2)
    assert _why(e) == m.NO_SLOT
