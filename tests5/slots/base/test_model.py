"""Типы договора slots: формы, пределы на проводе, закрытые перечни, настройки и коды отказов; снятое чистым
листом — тестами «не вернулось».

Цена ошибки: номер слота 0 или 65 проходит провод и попадает в имя ключа; подпись в сотни знаков ломает
карточку; заявка с номером не той длины находит чужую; перечень причин сессии канала расширяется без решения
и бот показывает сырой код; прежняя форма канала (возможности шлюза, «старый шлюз», токен в отпечатке)
возвращается в типы, и соседи снова решают по ней; секрет токена бота шлюза читается через настройки.
"""
from __future__ import annotations

import dataclasses
import typing

import pytest

from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots import model as m
from awgbot.proto.codec import MethodCodec
from awgbot.proto.errors import ApiError
from awgbot.proto.ops import ops_of

OPS = ops_of(slots_api.Api, "slots")


def _decode(op: str, **args: object) -> dict[str, object]:
    return MethodCodec(OPS[op], owner="slots").decode_params(args)


def _refused(op: str, **args: object) -> str:
    with pytest.raises(ApiError) as e:
        _decode(op, **args)
    return e.value.name


def _fields(cls: type) -> set[str]:
    return {f.name for f in dataclasses.fields(cls)}


def _values(alias: object) -> set[object]:
    return set(typing.get_args(alias))


# ── формы на проводе ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("slot", [1, 15, 64])
def test_a_slot_number_is_1_to_64_on_the_wire(slot):
    """1…15 — слоты шлюзов, до 64 — предел номера в чтениях соседей."""
    assert _decode("get", slot=slot)["slot"] == slot


@pytest.mark.parametrize("slot", [0, 65, -1])
def test_a_slot_number_out_of_range_is_refused_on_the_wire(slot):
    assert _refused("get", slot=slot) == "invalid", f"номер слота {slot} прошёл провод"


def test_a_label_is_up_to_32_signs():
    assert _decode("label", slot=1, label="ж" * 32)["label"] == "ж" * 32
    assert _decode("label", slot=1, label="")["label"] == "", "пустая подпись (снять) не прошла провод"
    assert _refused("label", slot=1, label="ж" * 33) == "invalid"


@pytest.mark.parametrize("join, ok", [("0123456789abcdef", True), ("0123456789abcde", False),
                                      ("0123456789abcdef0", False)])
def test_a_join_number_is_exactly_16_signs(join, ok):
    if ok:
        assert _decode("join_wait", slot=1, join=join)["join"] == join
    else:
        assert _refused("join_wait", slot=1, join=join) == "invalid", f"номер заявки длины {len(join)} прошёл"


@pytest.mark.parametrize("code, ok", [("A", True), ("X" * 16, True), ("", False), ("X" * 17, False)])
def test_a_typed_code_is_1_to_16_signs(code, ok):
    if ok:
        assert _decode("join_code", slot=1, join="0123456789abcdef", code=code)["code"] == code
    else:
        assert _refused("join_code", slot=1, join="0123456789abcdef", code=code) == "invalid"


@pytest.mark.parametrize("token, ok", [("x" * 20, True), ("x" * 128, True), ("x" * 19, False), ("x" * 129, False)])
def test_a_bot_token_is_20_to_128_signs(token, ok):
    if ok:
        assert _decode("bot_put", slot=1, token=token)["token"] == token
    else:
        assert _refused("bot_put", slot=1, token=token) == "invalid"


def test_lan_text_is_up_to_4096_signs():
    assert _refused("lan_nets", slot=1, text="1" * 4097) == "invalid"
    assert _decode("lan_nets", slot=1, text="")["text"] == "", "пустой текст (убрать все) не прошёл провод"


def test_the_feed_nets_are_capped():
    assert m.FEED_NETS_MAX == 65536
    assert _refused("feeds_put", domains="", nets=["192.0.2.0/24"] * (m.FEED_NETS_MAX + 1),
                    checked_at=None) == "invalid"


# ── закрытые перечни ─────────────────────────────────────────────────────────

def test_the_channel_faults_are_the_envelope_breaks_and_the_session_ones():
    assert _values(m.ChannelFault) == {"too_long", "not_message", "damaged", "signature", "no_kind", "replay",
                                       "nonce", "hello_timeout", "wrong_slot", "displaced", "io"}


def test_the_join_steps_are_the_variants_of_the_join_progress_event():
    from tests5.kit import Catalog
    from tests5.kit.events import CATALOG_PATH
    cat = Catalog.parse(CATALOG_PATH.read_text(encoding="utf-8"))
    assert _values(m.JoinStep) == set(cat.variants("evt_gateway_join_progress")), "ход подключения и событие разошлись"
    assert _values(m.RekeyFail) == set(cat.variants("evt_gateway_rekey_failed"))


@pytest.mark.parametrize("alias, values", [
    ("JoinKind", {"new", "replace", "same"}),
    ("JoinState", {"waiting", "connected", "accepted", "linked", "closing"}),
    ("JoinWait", {"ask", "wait", "gone"}),
    ("JoinResult", {"ok", "format", "wait", "wrong", "refused", "gone", "expired"}),
    ("JoinClose", {"cancel", "code", "expired"}),
    ("RekeyStage", {"", "staged", "asked", "going", "switched", "declined"}),
    ("RekeyAuto", {"", "i1", "join"}),
    ("BotBad", {"form", "server", "taken", "refused"}),
    ("DeviceBad", {"foreign", "busy", "twin", "no_key", "no_seat", "pool_full", "restart_pending"}),
    ("DeliveryState", {"none", "sent", "ok", "failed"}),
    ("Unbuilt", {"no_device", "conf", "wide_net", "admin", "host"}),
    ("DriftKind", {"env", "contract", "admin_missing", "admin_alien", "admin_gone", "link_unreverted",
                   "env_unreverted"}),
    ("PeersOff", {"", "off", "transit", "few", "line"}),
    ("SmbBlock", {"", "resolver", "admin_dns", "filter"}),
    ("SpaceProblem", {"format", "users", "links", "service", "mark"}),
])
def test_closed_lists(alias, values):
    assert _values(getattr(m, alias)) == values, f"перечень {alias} изменился без решения"


def test_can_add_says_why_not_by_a_closed_list():
    hints = typing.get_type_hints(m.CanAdd, include_extras=True)
    assert _values(hints["why"]) == {"", "not_setup", "max", "no_port", "no_cidr"}


def test_keep_has_no_unsupported_state_any_more():
    """Копию настроек присылает любой шлюз линии: состояния «шлюз без keep1» нет."""
    hints = typing.get_type_hints(m.Keep, include_extras=True)
    assert _values(hints["state"]) == {"none", "saved", "asked"}
    assert _values(hints["asked"]) == {"", "device"}


def test_the_failure_codes_are_the_19_of_the_contract():
    codes = {"NO_SLOT": "no_slot", "NO_ADMIN": "no_admin", "LIMIT": "limit", "DEVICE": "device",
             "NO_DEVICE": "no_device", "FLEET": "fleet", "JOINING": "joining", "JOINED": "joined",
             "REKEY_ACTIVE": "rekey_active", "LINE": "line", "INSTALLING": "installing",
             "LAN_NEEDED": "lan_needed", "LAN_REFUSED": "lan_refused", "BOT": "bot", "SMB": "smb",
             "SWITCH": "switch", "FILTER": "filter", "RELEASE": "release"}
    assert {k: getattr(m, k) for k in codes} == codes
    assert not hasattr(m, "GUEST") and not hasattr(m, "OLD_GATEWAY"), "вернулся код «гость» или «старый шлюз»"


def test_join_tries_and_subnet_cap():
    assert (m.JOIN_TRIES, m.LAN_SUBNETS_MAX, m.SLOTS_MAX) == (3, 64, 15)


# ── слот, канал, итоги ───────────────────────────────────────────────────────

def test_the_slot_is_the_row_with_name_link_replacing_and_usable():
    assert _fields(m.Slot) == {"id", "device", "name", "label", "link", "preferred", "lan_mode", "lan_subnets",
                               "replacing", "usable", "created_at"}


@pytest.mark.parametrize("gone", ["online", "link_ok", "handshake_age", "join", "link_if", "link_port", "link_cidr",
                                  "virtual", "via"])
def test_the_slot_carries_no_live_or_screen_fields(gone):
    assert gone not in _fields(m.Slot), f"Slot.{gone} вернулось"


def test_the_other_line_says_version_line_need_who_and_since():
    """«Голая карточка»: у чужой формы нет линии, выпуск может быть не известен."""
    assert _fields(m.OtherLine) == {"version", "line", "need", "gateway", "since"}
    hints = typing.get_type_hints(m.OtherLine, include_extras=True)
    assert type(None) in typing.get_args(hints["version"]) and type(None) in typing.get_args(hints["line"])
    assert type(None) not in typing.get_args(hints["need"]), "нужный выпуск стал необязательным"


@pytest.mark.parametrize("gone", ["caps", "proto", "prior", "error", "snapshot_age", "ack", "adapters",
                                  "awg_gen_mine", "line_ok"])
def test_the_channel_has_no_capabilities_or_prior_form(gone):
    assert gone not in _fields(m.Channel), f"Channel.{gone} вернулось"


def test_the_channel_names_other_line_bot_attn_and_fault_by_code():
    f = _fields(m.Channel)
    assert {"other", "bot", "no_bot", "attn", "srv_ep", "fault", "seen_at", "online"} <= f
    # перечень закрыт: поля «убрать бота можно» у канала нет — бот шлюза меняется только новым токеном
    assert f == {"slot", "online", "link_fresh", "since", "seen_at", "ever", "has_snap", "snapshot_at", "version",
                 "awg_generation", "outdated", "other", "clock_skew", "egress_ok", "lan_addr", "bot", "no_bot", "attn",
                 "srv_ep", "fault", "bot_heard"}
    hints = typing.get_type_hints(m.Fault, include_extras=True)
    assert hints["code"] is m.ChannelFault or _values(hints["code"]) == _values(m.ChannelFault)


def test_removed_names_device_name_and_a_token_left_but_no_host_paths():
    assert _fields(m.Removed) == {"device", "name", "token_left"}


def test_the_bot_read_and_the_old_uplink_are_by_slot_number():
    assert _fields(m.Bot) == {"slot", "token", "identity", "token_print"}
    # у заявки и у бота шлюза выбора «без бота» нет: без токена шлюз подключается и ждёт токен
    assert _fields(m.Join) == {"slot", "id", "kind", "state", "name", "row", "version", "kit", "expires_at", "hosts",
                               "left", "bot_token", "bot_me"}
    assert {n for n in m.__all__ if n.startswith("Bot")} == {"Bot", "BotBad", "BotIdent", "BotPut", "BotToken"}
    assert _fields(m.OldUplink) == {"slot", "no_bot"}


def test_the_gateway_reason_is_a_code_not_a_wire_type():
    assert _fields(m.GwReason) == {"family", "code", "key", "n", "detail"}


def test_slot_route_has_no_via():
    assert _fields(m.SlotRoute) == {"slot", "link"}


@pytest.mark.parametrize("gone", ["BotMe", "BotIdentity", "BotState", "Row", "Card", "Overview", "JoinNew",
                                  "ChannelCard", "CfgAck", "Failed", "NamedSlots", "When", "Named", "Adapter",
                                  "Reason", "JoinRec"])
def test_screen_kinds_and_wire_twins_are_not_model_types(gone):
    """Виды для экрана сняты; «кто бот токена» — тип `channels.telegram.model.BotIdentity`, своего у слотов нет."""
    assert gone not in m.__all__ and not hasattr(m, gone), f"slots.model.{gone} вернулся"


def test_the_token_identity_is_the_telegram_type():
    from awgbot.agent.channels.telegram.model import BotIdentity
    for op in ("join_bot_put", "bot_put"):
        hints = typing.get_type_hints(OPS[op])
        assert BotIdentity in typing.get_args(hints["me"]), f"slots.{op}: `me` не BotIdentity мессенджера"


# ── настройки ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("decl, key, default, hot, file", [
    (m.GW_INTERFACE, "app.routing.gw_interface", "", False, "agent/routing.yaml"),
    (m.GATEWAYS_MAX, "app.routing.gateways_max", 2, False, "agent/gateways.yaml"),
    (m.LINK_PORTS, "app.routing.link_ports", [443, 8443], False, "agent/gateways.yaml"),
    (m.LINK_CIDRS, "app.routing.link_cidrs", ["10.99.99.0/30", "10.99.99.4/30"], False, "agent/gateways.yaml"),
    (m.LAN_SPACE, "app.routing.lan_space", "10.240.0.0/12", False, "agent/gateways.yaml"),
    (m.CHANNEL_PORT, "app.routing.link_channel_port", 8787, True, "agent/gateways.yaml"),
    (m.SMB_TUNNEL, "app.routing.smb_tunnel", False, True, "agent/gateways.yaml"),
])
def test_settings(decl, key, default, hot, file):
    assert (decl.key, decl.default, decl.hot, decl.file, decl.secret) == (key, default, hot, file, False)


def test_the_slot_ceiling_is_1_to_15():
    assert (m.GATEWAYS_MAX.limits.lo, m.GATEWAYS_MAX.limits.hi) == (1, 15)


def test_the_bot_tokens_are_15_secrets_of_the_agent():
    """Токены ботов шлюзов — секреты агента (`GW_BOT_TOKEN_1…15`), через настройки не читаются."""
    assert [d.key for d in m.BOT_TOKENS] == [f"GW_BOT_TOKEN_{n}" for n in range(1, 16)]
    assert all(d.secret and d.file == "agent/secrets.env" for d in m.BOT_TOKENS)
    assert [d.key for d in m.JOIN_BOT_TOKENS] == [f"GW_JOIN_BOT_TOKEN_{n}" for n in range(1, 16)]
    assert all(d.secret and d.file == "agent/secrets.env" for d in m.JOIN_BOT_TOKENS)
    assert m.SETTINGS == (m.GW_INTERFACE, m.GATEWAYS_MAX, m.LINK_PORTS, m.LINK_CIDRS, m.LAN_SPACE, m.CHANNEL_PORT,
                          m.SMB_TUNNEL, *m.BOT_TOKENS, *m.JOIN_BOT_TOKENS)
