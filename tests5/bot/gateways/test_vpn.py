"""«🔀 VPN за шлюзом» и свои домены над подставным агентом: режим по слоту сервера и «включить» без подсетей окном; состояние
по проверкам шлюза — 🟢 только при ответе и без провалов; шлюз молчит — режим и роутер на месте, прочее «нет связи»; шлюз
на другой версии — без действий; свои домены по порядку страницами; ввод делит и проверяет введённое, не принятое названо,
уже бывшее подсвечено; «убрать» уходит один раз и не трогает чужой домен; каждый отказ — словами; чужие строки
экранированы.

Цена ошибки: администратор видит «работает», когда шлюз не ответил или проверка провалилась; добавленный, по его мнению,
домен не добавлен и об этом не сказано; общая для всех шлюзов правка уходит дважды или убирает соседний домен; оборванная
связь выдаётся за «не убран».
"""
from __future__ import annotations

import asyncio
import html
import threading
from dataclasses import replace
from typing import get_args

import pytest

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.channel.model import Server
from awgbot.agent.gw.lan import api as lan_api
from awgbot.agent.gw.lan.model import Transit
from awgbot.agent.gw.model import Check
from awgbot.agent.gw.mon import api as mon_api
from awgbot.agent.gw.mon.model import Health
from awgbot.agent.gw.own import api as own_api
from awgbot.agent.gw.own.model import Edited, Item, Own, Rejected, Result
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import NO_SLOT, Delivery, Lan, Smb, SmbBlock, SmbTunnel, Space
from awgbot.bot import screens
from awgbot.bot.callbacks import CancelCB, GwSlotCB, PageCB
from awgbot.bot.keyboards.gateways import domains as owned
from awgbot.bot.keyboards.gateways import terms as kb
from awgbot.bot.keyboards.gateways import vpn as vkb
from awgbot.bot.middleware import ADMIN
from awgbot.render import chat
from awgbot.render.gateways import domains as dw
from awgbot.render.gateways import terms as words
from awgbot.render.gateways import vpn as vw
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import Toast, toast_cap
from tests5.bot._agent import until
from tests5.bot.gateways._stand import AT, ORION, VEGA, relayed, stand
from tests5.bot.profiles import _card

ON = replace(ORION, lan_mode=True, lan_subnets=["192.0.2.0/24"])
NONE = Delivery(state="none", why=None, at=None)
SENT = Delivery(state="ok", why=None, at=AT)
LAN = Lan(slot=1, nets=["192.0.2.0/24"], twins=[], addr=None, space=Space(problem=None, table_error="", issues=[]),
          resolver=None, peer_nets=[], lists=NONE, peer_ack=None)
SMB = Smb(slot=1, own=2, peer=1, delivery=SENT, tunnel=False)
TRANSIT = Transit(iface="eth0", addr="192.0.2.20", subnet="192.0.2.0/24", resolver="192.0.2.20", uplink="awg-up",
                  domains=120, nets=40, updated_at=AT, lan_pkts=7, at=AT)
SYNCED = Own(vpn=2, ru=1, active=True, sync="synced", pending=0, broken="", detail="", rejected=())
SERVER = Server(role="active", standby=False, slot_name="Орион", version=None, lan_virtual=("10.240.1.0/24",))
FINE = Health(fresh=True, checks=(Check("transit", True, "lan"), Check("lan_table", True, "lan")), egress_ok=True,
              problems=0, at=AT)
ITEMS = [Item("vpn", "b.example.org"), Item("ru", "z.example.org"), Item("vpn", "a.example.org")]
SERVED = {
    "slots": (slots_api.Api, ("lan", "smb", "smb_tunnel")),
    "gw.lan": (lan_api.Api, ("state",)),
    "gw.own": (own_api.Api, ("state", "items", "edit")),
    "gw.channel": (channel_api.Api, ("server",)),
    "gw.mon": (mon_api.Api, ("state",)),
}
ANSWERS = {"slots": {"lan": LAN, "smb": SMB, "smb_tunnel": SmbTunnel(blocked="", applied=True)}, "gw.lan": {"state": TRANSIT}, "gw.own": {"state": SYNCED, "items": ITEMS},
           "gw.channel": {"server": SERVER}, "gw.mon": {"state": FINE}}
AWAY = ("unavailable", {"via": "gateway", "why": "offline"})
HOST_DOWN = ("unavailable", {"via": "core", "code": "unavailable"})
OPEN = GwSlotCB(action=kb.VPN, slot=1)


def _stand(sockdir, slot=ON, **answers):
    said = {k: dict(v) for k, v in ANSWERS.items()}
    said["slots"]["list"] = [slot, VEGA]
    for key, value in answers.items():
        module, op = key.split("__")
        said[module.replace("_", ".", 1) if module.startswith("gw_") else module][op] = value
    return stand(sockdir, served=SERVED, answers=said)


def _held(h, *items: Item) -> list[Item]:
    """Свои домены живут у подставного шлюза: правка добавляет и убирает, `items` отдаёт как есть."""
    held = list(items)
    own = h.modules["gw.own"]

    def edit(cmd, domains):
        if cmd == "del":
            held[:] = [i for i in held if i.domain not in domains]
            return Edited(results=tuple(Result(d, "removed") for d in domains), tail="")
        kind = "vpn" if cmd == "add" else "ru"
        was = {i.domain for i in held if i.kind == kind}
        held.extend(Item(kind, d) for d in domains if d not in was)
        return Edited(results=tuple(Result(d, "present" if d in was else "added") for d in domains), tail="online")
    own.reset("items").answer_with("items", lambda: list(held))
    own.reset("edit").answer_with("edit", edit)
    return held


def _del(n: int, item: Item) -> GwSlotCB:
    return GwSlotCB(action=owned.DEL, slot=1, val=f"{n}.{owned.tag(item)}")


def _alerts(h) -> list[str]:
    return [text for text, alert in h.answers if alert]


@pytest.fixture(autouse=True)
def listed(monkeypatch):
    """Список шлюзов пишет другой экран: здесь — пробный, чтобы «шлюз сняли» было куда вернуть."""
    async def build(_ref, **_):
        return rich.para("probe-list"), None
    monkeypatch.setattr(screens, "_BUILDERS", dict(screens._BUILDERS))
    monkeypatch.setitem(screens._BUILDERS, (kb.LIST_KIND, ADMIN), build)


# ── режим ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("slot, button", [
    (ON, kb.at(kb.TRANSIT_ASK, 1, kb.OFF)),
    (replace(ORION, lan_subnets=["192.0.2.0/24"]), kb.at(kb.TRANSIT_ASK, 1, kb.ON)),
], ids=["on", "off"])
async def test_the_mode_word_asks_for_the_other_position(sockdir, slot, button):
    async with _stand(sockdir, slot) as h:
        await h.press(OPEN)
        assert button.pack() in _card.datas(h.shown) and (vkb.router(1) in h.shown) is slot.lan_mode


async def test_turning_on_without_subnets_says_so_in_a_window_and_leads_nowhere(sockdir):
    async with _stand(sockdir, ORION, slots__lan=replace(LAN, nets=[])) as h:
        await h.press(OPEN)
        datas = _card.datas(h.shown)
        assert kb.at(kb.VPN, 1, vkb.NO_NETS).pack() in datas and not any(":lan_ask:" in d for d in datas)
        assert vw.STATE not in h.shown, "выключен — состояния нет"
        shown = h.shown
        await h.press(kb.at(kb.VPN, 1, vkb.NO_NETS))
        assert _alerts(h) == [toast_cap(vw.NETS_FIRST)] and h.shown == shown


@pytest.mark.parametrize("silent", [False, True], ids=["answers", "silent"])
async def test_own_domains_of_a_gateway_turned_off_are_not_asked_for(sockdir, silent):
    """Скрипта списков на выключенном шлюзе нет: вопрос кончился бы отказом, а «нет» было бы неправдой — списки целы."""
    async with _stand(sockdir, replace(ORION, lan_subnets=["192.0.2.0/24"])) as h:
        if silent:
            h.modules["gw.own"].reset("state").refuse("state", *AWAY)
        await h.press(OPEN)
        assert h.modules["gw.own"].calls_of("items") == []
        assert dw.WHEN_OFF in h.shown and dw.ITEMS_UNREAD not in h.shown and dw.row("ru", "z.example.org") not in h.shown
        assert not any(f":{a}:" in d for d in _card.datas(h.shown) for a in (owned.DEL, kb.IN_TUNNEL, kb.IN_DIRECT))


# ── состояние ────────────────────────────────────────────────────────────────
async def test_the_state_is_green_only_when_every_check_passed(sockdir):
    async with _stand(sockdir) as h:
        await h.press(OPEN)
        assert vw.WORKS in h.shown
        mon = h.modules["gw.mon"]
        for checks, said in (((Check("lan_table", False, "lan"), Check("own_lists", False, "lan")),
                              vw.broken(["lan_table", "own_lists"])),
                             ((Check("transit", None, "lan"),), vw.UNCHECKED), ((), vw.UNCHECKED)):
            mon.reset("state").answer("state", replace(FINE, checks=checks))
            await h.press(OPEN)
            assert said in h.shown and vw.WORKS not in h.shown


async def test_unread_checks_and_list_are_said_and_not_shown_as_fine(sockdir):
    async with _stand(sockdir) as h:
        h.modules["gw.mon"].reset("state").refuse("state", *HOST_DOWN)
        h.modules["gw.own"].reset("items").refuse("items", *HOST_DOWN)
        await h.press(OPEN)
        assert vw.UNKNOWN in h.shown and vw.WORKS not in h.shown and dw.ITEMS_UNREAD in h.shown
        assert kb.at(kb.IN_TUNNEL, 1).pack() in _card.datas(h.shown), "добавить можно и тогда"


# ── связи нет, шлюз чужой линии, шлюза нет ───────────────────────────────────
async def test_a_silent_gateway_leaves_what_the_server_knows(sockdir):
    async with _stand(sockdir) as h:
        for module, ops in (("gw.lan", ("state",)), ("gw.own", ("state", "items")), ("gw.channel", ("server",)),
                            ("gw.mon", ("state",))):
            for op in ops:
                h.modules[module].reset(op).refuse(op, *AWAY)
        await h.press(OPEN)
        shown, datas = h.shown, _card.datas(h.shown)
        assert h.answers == [("", False)] and vw.ON in shown and vkb.router(1) in shown
        assert shown.count(words.NO_LINK) >= 3 and vw.WORKS not in shown
        assert not any(f":{owned.DEL}:" in d or f":{kb.IN_TUNNEL}:" in d for d in datas)
        assert {slot for _op, slot in relayed(h)} == {1}


async def test_a_gateway_of_another_line_is_offered_nothing(sockdir):
    async with _stand(sockdir, replace(ON, usable=False)) as h:
        await h.press(OPEN)
        datas = _card.datas(h.shown)
        assert words.OTHER_LINE in h.shown and vw.ON in h.shown
        assert not any(f":{a}:" in d for d in datas for a in (kb.TRANSIT_ASK, owned.DEL, kb.IN_TUNNEL, kb.IN_DIRECT))


async def test_a_removed_gateway_opens_the_list(sockdir):
    async with _stand(sockdir) as h:
        h.modules["slots"].reset("get").refuse("get", "failed", {"why": NO_SLOT})
        await h.press(OPEN)
        assert h.answers == [(Toast.no_slot, True)] and "probe-list" in h.shown


# ── таблица и подробности ────────────────────────────────────────────────────
async def test_own_domains_go_direct_first_then_tunnel_alphabetically_in_pages(sockdir):
    many = [Item("vpn", f"t{n:02}.example.org") for n in range(11)]
    async with _stand(sockdir, gw_own__items=[*ITEMS, *many]) as h:
        await h.press(OPEN)
        shown = h.shown
        at = [shown.index(dw.row(i.kind, i.domain)) for i in (ITEMS[1], ITEMS[2], ITEMS[0])]
        assert at == sorted(at) and sum(f":{owned.DEL}:" in d for d in _card.datas(shown)) == 10
        turn = PageCB(screen=owned.LIST, ref=1, page=1, back=OPEN.pack()).pack()
        assert turn in _card.datas(shown)
        await h.press(turn)
        assert dw.row("vpn", "t10.example.org") in h.shown and dw.row("ru", "z.example.org") not in h.shown


async def test_details_name_the_tunnel_addresses_and_door_the_rest(sockdir):
    nets = ("10.240.1.0/24", "10.240.2.0/24", "10.240.3.0/24")
    async with _stand(sockdir, gw_channel__server=replace(SERVER, lan_virtual=nets[:2]),
                      slots__smb=replace(SMB, delivery=NONE)) as h:
        await h.press(OPEN)
        assert all(f"<code>{n}</code>" in h.shown for n in nets[:2]) and vw.SMB_WAIT in h.shown
        assert kb.at(kb.TUNNEL, 1).pack() not in _card.datas(h.shown)
        h.modules["gw.channel"].reset("server").answer("server", replace(SERVER, lan_virtual=nets))
        await h.press(OPEN)
        assert kb.at(kb.TUNNEL, 1).pack() in _card.datas(h.shown) and vw.rest(2) in h.shown
        assert f"<code>{nets[2]}</code>" not in h.shown


@pytest.mark.parametrize("own, shown", [
    (replace(SYNCED, sync="pending", pending=37), "37"),
    (replace(SYNCED, sync="failed", broken="no_space"), dw.NO_SPACE),
    (replace(SYNCED, sync="failed", broken="io", detail="EIO <disk>"), html.escape("EIO <disk>")),
    (replace(SYNCED, sync="failed", broken="read_only"), dw.BROKEN["read_only"]),
    (replace(SYNCED, sync="old_script"), dw.OLD_SCRIPT),
], ids=["pending", "no_space", "io", "read_only", "old_script"])
async def test_the_sync_line_says_what_waits_or_broke(sockdir, own, shown):
    async with _stand(sockdir, gw_own__state=own) as h:
        await h.press(OPEN)
        assert shown in h.shown and "EIO <disk>" not in h.shown


async def test_every_domain_the_server_rejected_is_named(sockdir):
    rejected = (Rejected("vpn.example.org", "server_host"), Rejected("x.example.org", "server_host"))
    async with _stand(sockdir, gw_own__state=replace(SYNCED, sync="rejected", rejected=rejected)) as h:
        await h.press(OPEN)
        assert all(f"<code>{r.domain}</code>" in h.shown for r in rejected) and dw.REJECTED["server_host"] in h.shown


async def test_foreign_strings_are_escaped(sockdir):
    async with _stand(sockdir, replace(ON, name="Орион & <i>", label="дача"),
                      gw_own__items=[Item("vpn", "a&b.example.org")]) as h:
        await h.press(OPEN)
        assert "a&amp;b.example.org" in h.shown and "<i>" not in h.shown, "имя шлюза в пути сворачивается, но не сырым"


# ── «убрать» ─────────────────────────────────────────────────────────────────
async def test_remove_takes_the_named_domain_and_an_old_button_finds_the_list_changed(sockdir):
    async with _stand(sockdir) as h:
        held = _held(h, *ITEMS)
        await h.press(OPEN)
        first = owned.ordered(ITEMS)
        await h.press(_del(0, first[0]))
        assert h.modules["gw.own"].calls_of("edit") == [{"cmd": "del", "domains": (first[0].domain,)}]
        assert (dw.removed(first[0].domain), False) in h.answers and first[0] not in held
        await h.press(_del(0, first[0]))                 # прежний показ: под номером 0 уже другой домен
        assert len(h.modules["gw.own"].calls_of("edit")) == 1 and _alerts(h) == [toast_cap(Toast.list_changed)]
        assert ("gw.own.edit", 1) in relayed(h)


async def test_a_second_press_while_the_edit_runs_does_not_go_again(sockdir):
    gate = threading.Event()
    async with _stand(sockdir) as h:
        own = h.modules["gw.own"]
        own.reset("edit").answer_with("edit", lambda cmd, domains: gate.wait(10) and Edited(
            results=tuple(Result(d, "removed") for d in domains), tail=""))
        await h.press(OPEN)
        item = owned.ordered(ITEMS)[1]
        first = asyncio.create_task(h.press(_del(1, item)))
        await until(lambda: len(own.calls_of("edit")) == 1)
        await h.press(_del(1, item))
        gate.set()
        await first
        assert len(own.calls_of("edit")) == 1


@pytest.mark.parametrize("refusal, why", [
    (("failed", {"why": "no_helper"}), dw.NO_HELPER),
    (("failed", {"why": "not_written", "broken": "no_space", "detail": "ENOSPC"}), dw.BROKEN["no_space"]),
    (("busy", {"why": "job"}), dw.BUSY),
], ids=["no_helper", "no_space", "busy"])
async def test_a_refused_removal_says_why_in_a_window(sockdir, refusal, why):
    async with _stand(sockdir) as h:
        h.modules["gw.own"].reset("edit").refuse("edit", *refusal)
        await h.press(OPEN)
        item = owned.ordered(ITEMS)[0]
        await h.press(_del(0, item))
        assert _alerts(h) == [toast_cap(dw.not_removed(item.domain, why))]


@pytest.mark.parametrize("refusal", [("busy", {"why": "job"}), ("timeout", {})], ids=["words", "unsure"])
async def test_a_refused_removal_leaves_an_input_opened_beside_it(sockdir, refusal):
    """Своего диалога у «убрать» нет: открытый рядом ввод — не его, и отказ его не закрывает."""
    async with _stand(sockdir) as h:
        h.modules["gw.own"].reset("edit").refuse("edit", *refusal)
        await h.press(GwSlotCB(action=kb.IN_TUNNEL, slot=1))
        await h.press(_del(0, owned.ordered(ITEMS)[0]))
        assert len(_alerts(h)) == 1 and await h.waiting()


async def test_a_lost_answer_is_not_called_a_refusal(sockdir):
    async with _stand(sockdir) as h:
        h.modules["gw.own"].reset("edit").refuse("edit", "unavailable", {"via": "gateway", "why": "closed"})
        await h.press(OPEN)
        await h.press(_del(0, owned.ordered(ITEMS)[0]))
        assert _alerts(h) == [toast_cap(chat.TIMED_OUT)]


async def test_a_domain_already_gone_is_a_changed_list(sockdir):
    async with _stand(sockdir) as h:
        item = owned.ordered(ITEMS)[0]
        h.modules["gw.own"].reset("edit").answer("edit", Edited(results=(Result(item.domain, "absent"),), tail=""))
        await h.press(OPEN)
        await h.press(_del(0, item))
        assert _alerts(h) == [toast_cap(Toast.list_changed)]


# ── ввод ─────────────────────────────────────────────────────────────────────
async def test_typed_domains_are_split_and_go_to_that_gateway_once(sockdir):
    async with _stand(sockdir) as h:
        held = _held(h)
        await h.press(GwSlotCB(action=kb.IN_DIRECT, slot=1))
        assert dw.ask("ru")[0] in h.shown and await h.waiting()
        await h.say("a.example.org, b.example.org;c.example.org\nd.example.org a.example.org")
        assert h.modules["gw.own"].calls_of("edit") == [
            {"cmd": "ru", "domains": ("a.example.org", "b.example.org", "c.example.org", "d.example.org")}]
        assert not await h.waiting() and len(held) == 4 and ("gw.own.edit", 1) in relayed(h)
        assert f"<tr><td>{dw.row('ru', 'a.example.org')}</td><td align=\"right\"><mark>" in h.shown


@pytest.mark.parametrize("typed, said", [
    (" ,; ", dw.EMPTY),
    (" ".join(f"d{n}.example.org" for n in range(501)), dw.too_many(500, 501)),
    ("x" * 254, dw.too_long(253)),
], ids=["empty", "many", "long"])
async def test_what_does_not_fit_is_not_sent_and_the_prompt_stays(sockdir, typed, said):
    async with _stand(sockdir) as h:
        await h.press(GwSlotCB(action=kb.IN_TUNNEL, slot=1))
        await h.say(typed)
        assert said in h.shown and await h.waiting() and h.modules["gw.own"].calls_of("edit") == []


@pytest.mark.parametrize("pressed, other", [(kb.IN_TUNNEL, kb.IN_DIRECT), (kb.IN_DIRECT, kb.IN_TUNNEL)])
async def test_the_pressed_add_button_leaves_while_its_input_is_open(sockdir, pressed, other):
    """Второе «➕» ведёт в другой список — оно остаётся; «Отмена» возвращает оба."""
    async with _stand(sockdir) as h:
        await h.press(GwSlotCB(action=pressed, slot=1))
        for typed in (None, "x" * 254):
            if typed is not None:
                await h.say(typed)
            datas = _card.datas(h.shown)
            assert await h.waiting() and kb.at(pressed, 1).pack() not in datas and kb.at(other, 1).pack() in datas
        await h.press(CancelCB(kind=kb.VPN_KIND, ref=1))
        assert {kb.at(a, 1).pack() for a in (pressed, other)} <= set(_card.datas(h.shown))


async def test_what_was_not_taken_is_named_and_the_input_stays(sockdir):
    results = (Result("a.example.org", "added"), Result("sber", "not_domain"), Result("vpn.example.org", "server"),
               Result("b.example.org", "present"))
    async with _stand(sockdir) as h:
        h.modules["gw.own"].reset("edit").answer("edit", Edited(results=results, tail="online"))
        await h.press(GwSlotCB(action=kb.IN_TUNNEL, slot=1))
        await h.say("a.example.org sber vpn.example.org b.example.org")
        shown = h.shown
        assert await h.waiting() and all(dw.result(str(r.domain), r.outcome) in shown for r in results[1:])
        assert dw.result("a.example.org", "added") not in shown


async def test_only_already_listed_closes_the_input_and_marks_the_rows(sockdir):
    async with _stand(sockdir) as h:
        _held(h, *ITEMS)
        await h.press(GwSlotCB(action=kb.IN_TUNNEL, slot=1))
        await h.say("a.example.org")
        assert not await h.waiting()
        assert f"<tr><td>{dw.row('vpn', 'a.example.org')}</td><td align=\"right\"><mark>" in h.shown


@pytest.mark.parametrize("done, said", [
    (Edited(results=(), tail="", unread=True), dw.UNREAD),
    (Edited(results=(Result("a.example.org", "added"),), tail="", unfilled=True), dw.UNFILLED),
], ids=["unread", "unfilled"])
async def test_a_written_edit_with_an_unknown_end_says_the_truth(sockdir, done, said):
    async with _stand(sockdir) as h:
        h.modules["gw.own"].reset("edit").answer("edit", done)
        await h.press(GwSlotCB(action=kb.IN_TUNNEL, slot=1))
        await h.say("a.example.org")
        assert html.escape(said, quote=False) in h.shown and not await h.waiting()


async def test_a_refused_edit_says_why_with_the_system_text_escaped(sockdir):
    async with _stand(sockdir) as h:
        h.modules["gw.own"].reset("edit").refuse("edit", "failed", {"why": "not_written", "broken": "io",
                                                                     "detail": "EIO <disk>"})
        await h.press(GwSlotCB(action=kb.IN_TUNNEL, slot=1))
        await h.say("a.example.org")
        assert html.escape(dw.not_added("EIO <disk>"), quote=False) in h.shown and await h.waiting()


@pytest.mark.parametrize("code", get_args(SmbBlock))
async def test_what_keeps_smb_out_of_the_tunnel_is_said_only_when_something_does(sockdir, code):
    """Папки не видны через VPN, а причина — в другом разделе: сказать её здесь. Ничего не мешает — строки нет."""
    async with _stand(sockdir, slots__smb_tunnel=SmbTunnel(blocked=code, applied=not code)) as h:
        await h.press(OPEN)
        assert (vw.SMB_TUNNEL in h.shown) is bool(code)
        assert not code or vw.SMB_BLOCKED[code] in h.shown


async def test_without_smb_servers_or_an_answer_nothing_is_said_of_smb_in_the_tunnel(sockdir):
    blocked = SmbTunnel(blocked="filter", applied=False)
    async with _stand(sockdir, slots__smb=replace(SMB, own=0, peer=0), slots__smb_tunnel=blocked) as h:
        await h.press(OPEN)
        assert vw.SMB_TUNNEL not in h.shown
    async with _stand(sockdir) as h:
        h.modules["slots"].reset("smb_tunnel").refuse("smb_tunnel", "unavailable", {"via": "core", "code": "unavailable"})
        await h.press(OPEN)
        assert vw.SMB in h.shown and vw.SMB_TUNNEL not in h.shown, "не узнать — не «мешает» и не отказ экрана"


@pytest.mark.parametrize("on, smb, alone", [
    (True, SMB, ["gw.own.items", "gw.mon.state", "slots.smb_tunnel"]),
    (True, replace(SMB, own=0), ["gw.own.items", "gw.mon.state", "slots.smb_tunnel"]),
    (True, replace(SMB, own=0, peer=0), ["gw.own.items", "gw.mon.state"]),
    (False, SMB, ["slots.smb_tunnel"]),
    (False, replace(SMB, own=0, peer=0), []),
], ids=["on", "on-peer-smb", "on-no-smb", "off", "off-no-smb"])
async def test_the_screen_asks_the_host_services_only_for_what_it_shows(sockdir, on, smb, alone):
    """Мгновенное — двумя пачками, серверу и шлюзу; долгое — отдельно и только если его строка на экране есть."""
    async with _stand(sockdir, replace(ON, lan_mode=on), slots__smb=smb) as h:
        got = await h.s.agent.lines_of(lambda: h.press(OPEN))
    assert got == sorted([("slots.get", "slots.lan", "slots.smb"), ("gw.lan.state", "gw.own.state", "gw.channel.server"),
                          *((op,) for op in alone)])
