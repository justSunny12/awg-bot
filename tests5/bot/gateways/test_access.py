"""«🛡 SSH-доступ» шлюза: всё читает и пишет агент того шлюза, чей экран; откуда вход открыт всегда, сказано правдой
шлюза (пустой список при включённом фильтре — только сервер AWG, а не «всем»); каждое предупреждение — по своему полю;
до шлюза не достучались — одна строка без кнопок; отказы — словами, исход неизвестен — не «не вышло»; «убрать» не трогает
чужую запись, когда список сдвинулся; ввод порта и адресов — правилами общего ввода, вошедшее в сеть списка названо.

Цена ошибки: администратор запирает себе вход или думает, что вход снаружи закрыт, когда он открыт всем; меняет порт
не тому шлюзу; видит «всё хорошо», когда шлюз не ответил; адрес, который он считает добавленным, вошёл в чужую сеть
списка, и об этом не сказано.
"""
from __future__ import annotations

import html
from dataclasses import replace

import pytest

from awgbot.agent.firewall.model import Added, Filter, Removed, Resolved, Rivals
from awgbot.agent.gw.host import api as host_api
from awgbot.agent.gw.host.model import Plumbing
from awgbot.agent.gw.sshaccess import api as gw_api
from awgbot.agent.gw.sshaccess.model import Always
from awgbot.agent.slots.model import NO_SLOT
from awgbot.agent.sshaccess.model import PortFact, SshdOwner
from awgbot.bot.callbacks import GwSlotCB
from awgbot.bot.keyboards.common import entry_key
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.proto.types import Port
from awgbot.render import chat
from awgbot.render.gateways import access as words
from awgbot.render.gateways import inside
from awgbot.render.gateways import terms as gw
from awgbot.render.settings import fw as same
from awgbot.render.textfmt.atoms import Toast, toast_cap
from tests5.bot.gateways._stand import ORION, VEGA, relayed, stand
from tests5.bot.profiles import _card

SLOT = int(ORION.id)                     # без подписи места: имя целиком встаёт в путь
OPEN = GwSlotCB(action=kb.SSH, slot=SLOT)
A, B, NET = "203.0.113.5", "198.51.100.0/24", "192.0.2.0/25"
LAN_ADDR = "192.0.2.10"
ALWAYS = Always(admin_ips=("198.51.100.2",), admin_extra=(), server="203.0.113.1", lan=(NET,), lan6=(), peer_nets=(),
                plumbing="new", omv_rules=0)
PLUMBING = Plumbing(unit="active", enabled=True, mark="confirmed", lan_addr=LAN_ADDR, router=None, installed=True)
FILTER = Filter(enabled=False, allow=[], ssh_port=Port(22), open_tcp=[], open_udp=[])
PORT = PortFact(table=Port(22), sshd="listening", listening=[Port(22)], why=None, drift=False)
OWNER = SshdOwner(kind="none", port=Port(22), files=[], effective=[Port(22)])
SERVED = {"gw.sshaccess": (gw_api.Api, ("always",)), "gw.host": (host_api.Api, ("plumbing",))}
ANSWERS = {"gw.sshaccess": {"always": ALWAYS}, "gw.host": {"plumbing": PLUMBING},
           "firewall": {"filter": FILTER}, "sshaccess": {"port": PORT, "owner": OWNER}}
OFFLINE = ("unavailable", {"via": "gateway", "why": "offline"})
HOST_DOWN = ("unavailable", {"via": "core", "code": "unavailable"})
GATEWAY_READS = (("firewall", "filter"), ("firewall", "resolved"), ("firewall", "rivals"), ("sshaccess", "port"),
                 ("sshaccess", "owner"), ("gw.sshaccess", "always"))


def _stand(sockdir, **more):
    return stand(sockdir, served=SERVED, answers={**ANSWERS, **more})


def _listed(h, *entries: str, on: bool = False) -> list[str]:
    """Список живёт у подставного агента: `allow_add` и `allow_remove` правят его, `filter` отдаёт как есть."""
    held = list(entries)
    fw = h.modules["firewall"]

    def add(entries):
        held.extend(e for e in entries if e not in held)
        return Added(entries=list(held), applied=True)

    def remove(entries):
        held.remove(entries[0])
        return Removed(allow=list(held), applied=True)
    fw.reset("filter").answer_with("filter", lambda: replace(FILTER, enabled=on, allow=list(held)))
    fw.reset("allow_add").answer_with("allow_add", add)
    fw.reset("allow_remove").answer_with("allow_remove", remove)
    return held


def _answer(h, module: str, op: str, value) -> None:
    h.modules[module].reset(op).answer(op, value)


def _datas(h) -> list[str]:
    return _card.datas(h.shown)


def _said(h) -> list[tuple[str, bool]]:
    return [a for a in h.answers if a[0]]


def _at(action: str, val: str = "") -> str:
    return kb.at(action, SLOT, val).pack()


# ── что показано ─────────────────────────────────────────────────────────────
async def test_every_reading_goes_to_the_gateway_of_the_screen_and_the_rows_say_where_entry_is_open(sockdir):
    async with _stand(sockdir) as h:
        await h.press(OPEN)
        sent = relayed(h)
        assert {f"{m}.{op}" for m, op in GATEWAY_READS} <= {op for op, _ in sent} and {to for _, to in sent} == {SLOT}
        shown, datas = h.shown, _datas(h)
        assert ORION.name in shown and VEGA.name not in shown
        assert words.tunnel(1) in shown and f"<code>{NET}</code>" in shown and words.PEERS_LATER in shown
        assert words.LETS_ALL in shown and _at("ssh_filter", kb.ON) in datas
        assert _at(kb.IN_PORT) in datas and _at(kb.IN_ADDRESS) in datas


async def test_an_empty_list_under_the_filter_leaves_only_the_server_outside_not_everyone(sockdir):
    async with _stand(sockdir) as h:
        _listed(h, on=True)
        await h.press(OPEN)
        assert words.LETS_SERVER in h.shown and same.LETS_EMPTY not in h.shown and same.NO_LIST not in h.shown
        assert _at("ssh_filter", kb.OFF) in _datas(h)
        _listed(h, A, on=True)
        await h.press(OPEN)
        assert words.LETS_ONLY in h.shown and _at("ssh_del", entry_key(0, A)) in _datas(h)


async def test_old_plumbing_has_no_filter_to_turn(sockdir):
    async with _stand(sockdir) as h:
        _answer(h, "gw.sshaccess", "always", replace(ALWAYS, plumbing="old"))
        await h.press(OPEN)
        assert words.LETS_LATER in h.shown and not any(d.startswith("gws:ssh_filter") for d in _datas(h))


async def test_no_link_to_the_gateway_opens_one_line_without_buttons(sockdir):
    async with _stand(sockdir) as h:
        for module, op in GATEWAY_READS:
            h.modules[module].reset(op).refuse(op, *OFFLINE)
        await h.press(OPEN)
        assert words.OFFLINE in h.shown and words.PORT not in h.shown
        assert not any(d.startswith("gws:") and not d.startswith("gws:card") for d in _datas(h))


async def test_a_gateway_of_another_release_line_is_offered_nothing(sockdir):
    async with _stand(sockdir, slots={"list": [replace(ORION, usable=False), VEGA]}) as h:
        for module, op in GATEWAY_READS:
            h.modules[module].reset(op).refuse(op, "unavailable", {"via": "gateway", "why": "line"})
        await h.press(OPEN)
        assert gw.OTHER_LINE in h.shown and not any(d.startswith("gws:ssh") for d in _datas(h))


async def test_a_silent_host_service_of_the_gateway_says_what_is_unknown(sockdir):
    async with _stand(sockdir) as h:
        h.modules["gw.sshaccess"].reset("always").refuse("always", *HOST_DOWN)
        h.modules["sshaccess"].reset("owner").refuse("owner", *HOST_DOWN)
        await h.press(OPEN)
        shown = h.shown
        assert same.OWNER_UNKNOWN in shown and words.NETS_UNKNOWN in shown and words.tunnel(None) in shown
        assert _at(kb.IN_PORT) not in _datas(h), "владельца не узнать — порт отсюда не меняется"


async def test_omv_takes_the_port_verb_away_and_a_foreign_header_is_escaped(sockdir):
    async with _stand(sockdir) as h:
        _answer(h, "sshaccess", "owner", replace(OWNER, kind="omv"))
        await h.press(OPEN)
        assert words.port_owned(22, "omv") in h.shown and same.OMV in h.shown and _at(kb.IN_PORT) not in _datas(h)
        _answer(h, "sshaccess", "owner", replace(OWNER, kind="generator", files=["/etc/ssh/a&b.conf"],
                                                 detail="<b>do not edit</b>"))
        await h.press(OPEN)
        assert "a&amp;b.conf" in h.shown and "&lt;b&gt;do not edit" in h.shown and "<b>do not edit" not in h.shown


async def test_a_stopped_sshd_is_said_in_the_port_row_and_offers_no_change(sockdir):
    async with _stand(sockdir) as h:
        _answer(h, "sshaccess", "port", replace(PORT, sshd="stopped", listening=[]))
        await h.press(OPEN)
        assert words.port_down(22) in h.shown and _at(kb.IN_PORT) not in _datas(h)


async def test_every_warning_is_said_by_its_own_field_and_all_at_once(sockdir):
    async with _stand(sockdir) as h:
        held = _listed(h, "vpn.example.org", A, on=True)
        _answer(h, "firewall", "resolved", Resolved(allow4=[A], tunnel4=[], unresolved=[held[0]], held=[], open_to_all=False))
        _answer(h, "firewall", "rivals", Rivals(ufw=True, firewalld=False))
        _answer(h, "sshaccess", "owner", replace(OWNER, kind="omv", port=Port(2200), effective=[Port(2201)]))
        _answer(h, "sshaccess", "port", replace(PORT, listening=[Port(22), Port(2022)]))
        _answer(h, "gw.sshaccess", "always", replace(ALWAYS, omv_rules=2))
        await h.press(OPEN)
        shown = h.shown
        for said in (words.omv_port(2200, 22), words.conf_port(2201, 22), words.extra([2022], 22), words.omv_rules(2),
                     same.UFW, same.OMV):
            assert said in shown, said
        assert shown.count(same.UNRESOLVED) == 1


async def test_nets_beyond_the_row_open_a_list_of_all_of_them(sockdir):
    lan = tuple(f"192.0.2.{n * 16}/28" for n in range(5))
    async with _stand(sockdir) as h:
        _answer(h, "gw.sshaccess", "always", replace(ALWAYS, lan=lan, peer_nets=("203.0.113.64/26",)))
        await h.press(OPEN)
        assert words.rest(4) in h.shown and f"<code>{lan[1]}</code>" not in h.shown
        assert f"<code>203.0.113.64/26</code>" in h.shown
        await h.press(_at(kb.SSH_INSIDE))
        shown = h.shown
        assert all(f"<code>{n}</code>" in shown for n in lan) and inside.LAN in shown and inside.PEER in shown
        h.modules["gw.sshaccess"].reset("always").refuse("always", *HOST_DOWN)
        await h.press(_at(kb.SSH_INSIDE))
        assert inside.UNKNOWN in h.shown and inside.NONE not in h.shown


async def test_the_name_of_the_gateway_is_escaped(sockdir):
    async with _stand(sockdir, slots={"list": [replace(ORION, name="<b>x</b>"), VEGA]}) as h:
        await h.press(OPEN)
        assert "&lt;b&gt;x" in h.shown and "<b>x</b>" not in h.shown


async def test_a_removed_gateway_opens_the_list_of_gateways(sockdir):
    async with _stand(sockdir) as h:
        h.modules["slots"].reset("get").refuse("get", "failed", {"why": NO_SLOT})
        await h.press(OPEN)
        assert h.answers == [(Toast.no_slot, True)]


# ── фильтр ───────────────────────────────────────────────────────────────────
async def test_the_filter_button_writes_the_position_it_names_to_that_gateway(sockdir):
    async with _stand(sockdir) as h:
        off = GwSlotCB(action="ssh_filter", slot=SLOT, val=kb.OFF)
        await h.press(off)
        await h.press(off)
        fw = h.modules["firewall"]
        assert len(fw.calls_of("disable")) == 2 and fw.calls_of("enable") == [], "второе касание не включает"
        assert ("firewall.disable", SLOT) in relayed(h)
        assert _said(h) == [(words.TURNED_OFF, False)] * 2
        await h.press(GwSlotCB(action="ssh_filter", slot=SLOT, val="maybe"))
        assert h.answers[-1] == (Toast.stale, True) and fw.calls_of("enable") == []


@pytest.mark.parametrize("refusal,said", [
    (("failed", {"why": "old_plumbing"}), same.OLD_PLUMBING),
    (("failed", {"why": "no_plumbing"}), same.NO_PLUMBING),
    (("failed", {"why": "timeout", "on": True}), same.timed_out(True)),
    (("busy", {"why": "applying"}), same.APPLYING),
    (("busy", {"why": "job", "kind": "sshdport"}), same.BUSY)])
async def test_a_refused_filter_says_why_and_keeps_the_screen(sockdir, refusal, said):
    async with _stand(sockdir) as h:
        h.modules["firewall"].reset("enable").refuse("enable", *refusal)
        await h.press(GwSlotCB(action="ssh_filter", slot=SLOT, val=kb.ON))
        assert h.answers == [(toast_cap(said), True)] and _card.bodies(h.s) == []


async def test_a_switch_without_an_answer_is_unknown_not_failed(sockdir):
    async with _stand(sockdir) as h:
        h.modules["firewall"].reset("disable").refuse("disable", "unavailable", {"via": "gateway", "why": "closed"})
        await h.press(GwSlotCB(action="ssh_filter", slot=SLOT, val=kb.OFF))
        assert chat.TIMED_OUT.split(" — ")[0] in h.answers[-1][0] and _card.bodies(h.s) == []


# ── «убрать» ─────────────────────────────────────────────────────────────────
async def test_remove_takes_the_named_address_and_a_second_press_finds_the_list_changed(sockdir):
    async with _stand(sockdir) as h:
        held = _listed(h, A, B)
        await h.press(OPEN)
        press = GwSlotCB(action="ssh_del", slot=SLOT, val=entry_key(0, A))
        await h.press(press)
        await h.press(press)
        assert h.modules["firewall"].calls_of("allow_remove") == [{"entries": [A]}] and held == [B]
        assert ("firewall.allow_remove", SLOT) in relayed(h)
        assert _said(h) == [(same.removed(A), False), (Toast.list_changed, True)]
        await h.press(GwSlotCB(action="ssh_del", slot=SLOT, val="1"))
        assert h.modules["firewall"].calls_of("allow_remove") == [{"entries": [A]}]


# ── ввод порта ───────────────────────────────────────────────────────────────
async def test_the_port_prompt_names_the_lan_address_of_the_gateway_or_goes_without_it(sockdir):
    async with _stand(sockdir) as h:
        await h.press(_at(kb.IN_PORT))
        assert f"<code>{LAN_ADDR}</code>" in h.shown and await h.waiting()
        h.modules["gw.host"].reset("plumbing").refuse("plumbing", *HOST_DOWN)
        await h.press(_at(kb.IN_PORT))
        assert LAN_ADDR not in h.shown and words.PORT_HINT in h.shown


async def test_an_accepted_port_goes_to_that_gateway_once_and_marks_the_port_row(sockdir):
    async with _stand(sockdir) as h:
        _answer(h, "sshaccess", "port_change", replace(PORT, table=Port(2222), listening=[Port(2222)]))
        await h.press(_at(kb.IN_PORT))
        await h.say("2222")
        ssh = h.modules["sshaccess"]
        assert ssh.calls_of("port_change") == [{"port": 2222}] and ("sshaccess.port_change", SLOT) in relayed(h)
        assert not await h.waiting() and h.shown.count("<mark>") == 1
        await h.say("2223")
        assert len(ssh.calls_of("port_change")) == 1


@pytest.mark.parametrize("refusal,said,alive", [
    (("failed", {"why": "same", "port": 22}), same.same(22), True),
    (("failed", {"why": "port_taken", "port": 2222, "by": "nginx"}), same.taken(2222, "nginx"), True),
    (("failed", {"why": "sshd", "how": "restart", "path": "/etc/ssh/sshd_config", "detail": "x"}), same.SSHD_REFUSED, True),
    (("failed", {"why": "sshd_down"}), same.SSHD_STOPPED, False),
    (("failed", {"why": "foreign_owner", "kind": "omv", "listening": 22}), same.FOREIGN, False),
    (("unavailable", {"via": "gateway", "why": "timeout"}), chat.TIMED_OUT, False)])
async def test_a_refused_port_says_why_and_closes_the_input_only_when_a_repeat_is_useless(sockdir, refusal, said, alive):
    async with _stand(sockdir) as h:
        h.modules["sshaccess"].reset("port_change").refuse("port_change", *refusal)
        await h.press(_at(kb.IN_PORT))
        await h.say("2222")
        assert html.escape(said, quote=False) in h.shown and await h.waiting() == alive
        assert "/etc/ssh" not in h.shown


async def test_a_port_out_of_range_never_reaches_the_gateway(sockdir):
    async with _stand(sockdir) as h:
        await h.press(_at(kb.IN_PORT))
        for said in ("0", "70000", "порт"):
            await h.say(said)
            assert await h.waiting(), said
        assert h.modules["sshaccess"].calls_of("port_change") == []


# ── ввод адресов ─────────────────────────────────────────────────────────────
async def test_an_address_inside_a_net_of_the_list_is_named_with_that_net_and_the_rest_is_marked(sockdir):
    async with _stand(sockdir) as h:
        held = _listed(h, B)
        fw = h.modules["firewall"]

        def collapsed(entries):                  # вошедшее в сеть списка шлюз не добавляет
            held.append(A)
            return Added(entries=list(held), applied=True)
        fw.reset("allow_add").answer_with("allow_add", collapsed)
        await h.press(_at(kb.IN_ADDRESS))
        await h.say(f"198.51.100.7, {A}")
        assert fw.calls_of("allow_add") == [{"entries": ["198.51.100.7", A]}] and ("firewall.allow_add", SLOT) in relayed(h)
        shown = h.shown
        assert words.covered("198.51.100.7", B) in shown and await h.waiting() and shown.count("<mark>") == 1


async def test_nothing_new_is_said_and_the_input_stays(sockdir):
    async with _stand(sockdir) as h:
        _listed(h, B, A)
        await h.press(_at(kb.IN_ADDRESS))
        await h.say(A)
        assert words.ALL_THERE in h.shown and await h.waiting()


async def test_new_addresses_are_marked_and_the_input_ends(sockdir):
    async with _stand(sockdir) as h:
        _listed(h, B)
        await h.press(_at(kb.IN_ADDRESS))
        await h.say(f"{A} vpn.example.org")
        assert h.shown.count("<mark>") == 2 and not await h.waiting()


async def test_an_entry_the_gateway_refuses_is_named_escaped(sockdir):
    async with _stand(sockdir) as h:
        h.modules["firewall"].reset("allow_add").refuse("allow_add", "failed", {"why": "entry", "entry": "<b>x</b>",
                                                                                  "shape": "chars"})
        await h.press(_at(kb.IN_ADDRESS))
        await h.say(f"{A} <b>x</b>")
        assert html.escape(same.not_entry("<b>x</b>"), quote=False) in h.shown and "<b>x</b>" not in h.shown
        assert await h.waiting()


async def test_the_screen_costs_four_lines_and_only_long_readings_go_alone(sockdir):
    """Строка слота — у сервера, мгновенное — одной пачкой шлюзу; отдельно — то, за чем шлюз ходит к службе хоста."""
    async with _stand(sockdir) as h:
        got = await h.s.agent.lines_of(lambda: h.press(OPEN))
    assert got == sorted([("slots.get",), ("firewall.filter", "sshaccess.port", "firewall.resolved", "firewall.rivals"),
                          ("gw.sshaccess.always",), ("sshaccess.owner",)])
