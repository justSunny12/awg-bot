"""«🗺 Подсети» и «🛰 Расхождения конфигурации» шлюза над подставным агентом: подсети с адресами в туннеле и вне их с
причиной каждого вида, выключенные адреса в туннеле и не вставшая таблица словами, страницы и их память; расхождения
настройками обвязки словами уведомления, устройства администратора группами с именами и страницами, не применённое
шлюзом, «актуальна» только при снимке, шлюз не на связи; двери из карточки и ссылки отправленных сообщений, шлюз сняли,
шлюз чужой линии, чужие строки экранированы; шлюзу вызовов нет.

Цена ошибки: администратор не видит, какая подсеть не открывается из туннеля и почему; пустой экран выдаёт выключенные
адреса за «подсетей нет»; экран и уведомление называют одно расхождение по-разному; «конфигурация актуальна» о шлюзе,
который ещё ничего не прислал; данные молчащего шлюза выглядят нынешними; ссылка из уведомления — «внутренняя ошибка»
или главная вместо экрана; имя от человека ломает разметку.
"""
from __future__ import annotations

import dataclasses

import pytest

from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import (NO_SLOT, Cfg, CfgFailed, Channel, Drift, DriftItem, GwReason, Lan, LanIssue, Space,
                                       Twin)
from awgbot.bot import links, screens
from awgbot.bot.callbacks import GwSlotCB, PageCB
from awgbot.bot.handlers import home
from awgbot.bot.keyboards.gateways import terms as gw
from awgbot.bot.middleware import ADMIN
from awgbot.render.gateway import drift as said
from awgbot.render.gateway.why import cfg_why
from awgbot.render.gateways import drift as dwords
from awgbot.render.gateways import nets as nwords
from awgbot.render.gateways import terms
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import Toast
from tests5.bot.gateways._stand import AT, ORION, VEGA, relayed, stand
from tests5.bot.profiles import _card

NETS1, DRIFT1 = GwSlotCB(action=gw.NETS, slot=1), GwSlotCB(action=gw.DRIFT, slot=1)
SPACE = Space(problem=None, table_error="", issues=[])
NO_SENT = {"state": "none", "why": None, "at": None}


def _lan(nets=(), twins=(), issues=(), problem=None, table_error="") -> Lan:
    from awgbot.agent.slots.model import Delivery
    return Lan(slot=1, nets=list(nets), twins=[Twin(real=r, twin=t) for r, t in twins], addr=None,
               space=Space(problem=problem, table_error=table_error, issues=list(issues)), resolver=None, peer_nets=[],
               lists=Delivery(**NO_SENT), peer_ack=None)


def _issue(kind: str, net: str, other: str | None = None) -> LanIssue:
    return LanIssue(kind=kind, net=net, twin=None, other=other, other_twin=None, blocks_link=False)


def _channel(*, online: bool = True, snap: bool = True) -> Channel:
    return Channel(slot=1, online=online, link_fresh=None, since=None, seen_at=AT, ever=True,  # type: ignore[arg-type]
                   has_snap=snap, snapshot_at=AT if snap else None, version="5.0.0", awg_generation=None, outdated=False,
                   other=None, clock_skew=None, egress_ok=None, lan_addr=None, srv_ep=None, fault=None)


def _item(kind: str, key: str = "", mine: str = "", theirs: str = "", name: str = "") -> DriftItem:
    return DriftItem(kind=kind, key=key, mine=mine, theirs=theirs, name=name)


def _drift(*items: DriftItem, cut: bool = False) -> Drift:
    return Drift(slot=1, items=list(items), cut=cut, told=False)


def _cfg(**failed: tuple[str, str]) -> Cfg:
    """Документ слота; `failed` — раздел (`whole` — документ целиком) → (код отказа, о чём он)."""
    return Cfg(slot=1, gen=4, gen_gateway=4, due=[], applied_at=AT, retry=False, env_err=None, link_err=None, uplink_err=None,
               failed=[CfgFailed(section="*" if name == "whole" else name,
                                 why=GwReason(family="cfg", code=code, key=key, n=0, detail=""))
                       for name, (code, key) in failed.items()])


def _stand(sockdir, lan: Lan | None = None, drift: Drift | None = None, channel: Channel | None = None, **slots):
    said_ = {"lan": lan or _lan(), "drift": drift or _drift(), "channel": channel or _channel(), "cfg": _cfg(), **slots}
    return stand(sockdir, served={"slots": (slots_api.Api, ("lan", "drift", "channel", "cfg"))}, answers={"slots": said_})


def _gone(h) -> None:
    h.modules["slots"].reset("get").refuse("get", "failed", {"why": NO_SLOT})


@pytest.fixture
def listed(monkeypatch):
    """Список шлюзов — экран соседа; здесь — пробный, чтобы видеть, куда ушёл снятый шлюз."""
    monkeypatch.setattr(screens, "_BUILDERS", dict(screens._BUILDERS))

    async def roster(_ref, **_):
        return rich.para("gateways-list"), None
    screens._BUILDERS[(gw.LIST_KIND, ADMIN)] = roster


# ── подсети ──────────────────────────────────────────────────────────────────
async def test_nets_outside_the_tunnel_come_first_each_with_its_reason_and_the_gateway_is_not_asked(sockdir):
    lan = _lan(nets=["192.168.1.0/24", "10.241.0.0/24", "172.16.0.0/15", "192.168.2.0/24", "192.168.3.0/24"],
               twins=[("192.168.1.0/24", "10.240.1.0/24")],
               issues=[_issue("reserved", "10.241.0.0/24"), _issue("wide", "172.16.0.0/15"),
                       _issue("overlap", "192.168.2.0/24", "192.168.1.0/24"), _issue("overlap", "192.168.3.0/24")])
    async with _stand(sockdir, lan=lan) as h:
        await h.press(NETS1)
        shown = h.shown
        await h.press(NETS1)
        again = h.shown
        sent = relayed(h)
    assert shown == again and sent == []
    assert shown.index("10.241.0.0/24") < shown.index("10.240.1.0/24") and shown.count(nwords.OUTSIDE) == 4
    assert nwords.WHY["reserved"] in shown and nwords.WHY["wide"] in shown
    assert nwords.WHY["overlap"].format(other="<code>192.168.1.0/24</code>") in shown
    assert nwords.WHY["overlap"].format(other=nwords.OVERLAP_ANY) in shown
    assert "<code>10.240.1.0/24</code>" in shown


async def test_no_nets_are_said_and_not_drawn_as_an_empty_table(sockdir):
    async with _stand(sockdir) as h:
        await h.press(NETS1)
        assert nwords.NONE in h.shown and "<table" not in h.shown


@pytest.mark.parametrize("problem", ["format", "users", "links", "service", "mark"])
async def test_addresses_in_the_tunnel_switched_off_say_why_and_no_net_looks_reachable(sockdir, problem):
    async with _stand(sockdir, lan=_lan(nets=["192.168.1.0/24"], problem=problem)) as h:
        await h.press(NETS1)
        shown = h.shown
    assert nwords.SPACE_WHY[problem] in shown and nwords.OUTSIDE in shown and f"{nwords.IN_TUNNEL} <code>" not in shown


async def test_a_table_that_did_not_stand_is_said_with_the_system_text_escaped(sockdir):
    lan = _lan(nets=["192.168.1.0/24"], twins=[("192.168.1.0/24", "10.240.1.0/24")], table_error="<b>nft</b> failed")
    async with _stand(sockdir, lan=lan) as h:
        await h.press(NETS1)
        shown = h.shown
    assert nwords.NO_TABLE in shown and "&lt;b&gt;nft" in shown and "<b>nft" not in shown


async def test_the_nets_turn_pages_and_the_page_is_remembered_per_gateway(sockdir):
    nets = [f"192.168.{n}.0/24" for n in range(25)]
    lan = _lan(nets=nets, twins=[(n, n.replace("192.168", "10.240")) for n in nets])
    async with _stand(sockdir, lan=lan) as h:
        await h.press(NETS1)
        assert "192.168.9.0/24" in h.shown and "192.168.10.0/24" not in h.shown
        turn = PageCB(screen=gw.NETS_KIND, ref=1, page=1, back=NETS1.pack()).pack()
        assert turn in _card.datas(h.shown)
        await h.press(turn)
        assert "192.168.10.0/24" in h.shown and "192.168.9.0/24<" not in h.shown
        await h.press(NETS1)
        assert "192.168.19.0/24" in h.shown, "страница помнится"


# ── расхождения ──────────────────────────────────────────────────────────────
async def test_settings_of_the_wrapper_say_the_same_as_the_notification_and_what_was_not_applied(sockdir):
    drift = _drift(_item("env_unreverted"), _item("env", "lan_subnets", "192.168.1.0/24", ""),
                   _item("env", "lan_mode", "1", "0"), _item("contract"))
    async with _stand(sockdir, drift=drift) as h:
        await h.press(DRIFT1)
        shown = h.shown
        sent = relayed(h)
    for key, value in (("LAN_SUBNETS", ("192.168.1.0/24", "")), ("LAN_MODE", ("1", "0"))):
        human = next(h_ for k, h_ in said.ENV_KEYS.values() if k == key)
        line = said.drift_lines([(key, human, *value)], html=True)[0]
        assert human in shown and line.split(": ", 1)[1] in shown
    assert dwords.count(4) in shown and dwords.broken(["env_unreverted", "contract"], {}) in shown and sent == []
    assert dwords.FRESH not in shown and dwords.CUT not in shown


async def test_admin_devices_are_named_in_groups_and_their_address_list_is_not_repeated(sockdir):
    drift = _drift(_item("env", "admin_ips", "10.8.1.2/32", "10.8.1.3/32 10.8.1.4/32"),
                   _item("admin_missing", mine="10.8.1.2/32", name="<b>ноут</b>"),
                   _item("admin_alien", theirs="10.8.1.3/32"), _item("admin_gone", theirs="10.8.1.4/32", name="старый"))
    async with _stand(sockdir, drift=drift) as h:
        await h.press(DRIFT1)
        shown = h.shown
    assert said.ENV_KEYS["admin_ips"][1] not in shown and dwords.count(3) in shown
    assert all(words[0] in shown for words in (said.ADMIN_MISSING, said.ADMIN_ALIEN, said.ADMIN_GONE))
    assert "&lt;b&gt;ноут&lt;/b&gt; (<code>10.8.1.2/32</code>)" in shown and "<b>ноут" not in shown
    assert "старый (<code>10.8.1.4/32</code>)" in shown and " · <code>10.8.1.3/32</code>" in shown


async def test_the_admin_address_setting_is_shown_when_there_is_no_group_to_say(sockdir):
    drift = _drift(_item("env", "admin_ips", "10.8.1.2/32 10.8.1.3/32", "10.8.1.3/32 10.8.1.2/32"))
    async with _stand(sockdir, drift=drift) as h:
        await h.press(DRIFT1)
        assert said.ENV_KEYS["admin_ips"][1] in h.shown


async def test_many_devices_turn_pages_and_the_group_head_agrees_with_the_whole_number(sockdir):
    gone = [_item("admin_gone", theirs=f"10.8.1.{100 + n}/32") for n in range(21)]
    async with _stand(sockdir, drift=_drift(*gone)) as h:
        await h.press(DRIFT1)
        first = h.shown
        await h.press(PageCB(screen=gw.DRIFT_KIND, ref=1, page=2, back=DRIFT1.pack()).pack())
        last = h.shown
    assert "10.8.1.109/32" in first and "10.8.1.110/32" not in first and said.ADMIN_GONE[1] in first
    assert "10.8.1.120/32" in last and said.ADMIN_GONE[1] in last and said.ADMIN_GONE[0] not in last


async def test_what_the_gateway_did_not_apply_is_told_with_its_reason(sockdir):
    """Уведомление с причиной человек мог уже убрать: экран обязан сказать её сам."""
    cfg = _cfg(link=("link_keepalive", ""), watch=("watch_value", "app.x"))
    async with _stand(sockdir, drift=_drift(_item("contract")), cfg=cfg) as h:
        await h.press(DRIFT1)
        why = {"link": cfg_why("link_keepalive"), "watch": cfg_why("watch_value", "app.x")}
        assert all(why.values()) and dwords.count(1) in h.shown
        assert why["link"].startswith(said.LINK_ROW[1]) and why["link"] not in h.shown, "имя раздела сказано дважды"
        assert dwords.broken(["contract"], why) in h.shown and dwords.refused(why, ["contract"]) in h.shown


@pytest.mark.parametrize("code", ["not_dict", "no-such-code"])
async def test_a_document_refused_as_a_whole_is_not_told_as_settled(sockdir, code):
    async with _stand(sockdir, cfg=_cfg(whole=(code, ""))) as h:
        await h.press(DRIFT1)
        assert dwords.refused({"*": cfg_why(code)}, []) in h.shown and dwords.FRESH not in h.shown
        assert (dwords.NO_WHY in h.shown) is (cfg_why(code) == "")


async def test_the_differences_are_shown_when_the_document_is_not_read(sockdir):
    async with _stand(sockdir, drift=_drift(_item("contract"))) as h:
        h.modules["slots"].reset("cfg").refuse("cfg", "failed", {"why": "io"})
        await h.press(DRIFT1)
        assert dwords.broken(["contract"], {}) in h.shown


@pytest.mark.parametrize("snap", [True, False], ids=["fresh", "never-sent"])
async def test_no_drift_is_fresh_only_when_the_gateway_has_sent_its_settings(sockdir, snap):
    async with _stand(sockdir, channel=_channel(snap=snap)) as h:
        await h.press(DRIFT1)
        shown = h.shown
    assert (dwords.FRESH in shown) is snap and (dwords.NO_SNAP in shown) is not snap


@pytest.mark.parametrize("online", [True, False])
async def test_a_gateway_out_of_touch_is_compared_by_its_last_data_and_that_is_said(sockdir, online):
    stale = dwords.head(True, "@")[0].split("@")[0]
    async with _stand(sockdir, channel=_channel(online=online),
                      drift=_drift(_item("env", "resolver", "10.8.0.1", ""))) as h:
        await h.press(DRIFT1)
        shown = h.shown
    assert (stale in shown) is not online


async def test_values_cut_by_the_server_are_said_to_be_cut(sockdir):
    async with _stand(sockdir, drift=_drift(_item("env", "peer_lan_nets", "", "10.0.0.0/24 …"), cut=True)) as h:
        await h.press(DRIFT1)
        assert dwords.CUT in h.shown


# ── двери, ссылки, снятый шлюз, чужая линия, имена ──────────────────────────
@pytest.mark.parametrize("payload, said_", [("list-gwnets-1", nwords.IN_TUNNEL), ("list-gwpeers-1", nwords.IN_TUNNEL),
                                            ("list-drift-1-n", dwords.FRESH)], ids=["gwnets", "gwpeers", "drift"])
async def test_links_of_sent_messages_open_the_screens(sockdir, payload, said_):
    lan = _lan(nets=["192.168.1.0/24"], twins=[("192.168.1.0/24", "10.240.1.0/24")])
    async with _stand(sockdir, lan=lan) as h:
        await h.say(f"/start {payload}")
        assert said_ in h.shown and ORION.name in h.shown


def test_the_list_links_with_a_gateway_are_parsed_and_others_are_not():
    assert links.parse_admin("list-gwnets-2") == (gw.NETS_KIND, 2)
    assert links.parse_admin("list-gwpeers-2") == (gw.NETS_KIND, 2)
    assert links.parse_admin("list-drift-3") == (gw.DRIFT_KIND, 3)
    assert links.parse_admin("list-gwnets") is None and links.parse_admin("list-drift-abcdefghij") is None
    assert links.parse_admin("list-peernets-2") is None and links.parse_admin("list-migdrop-2") is None
    assert links.strip_new("list-drift-1-n") == ("list-drift-1", True)


@pytest.mark.parametrize("pressed", [NETS1, DRIFT1], ids=["nets", "drift"])
async def test_a_removed_gateway_opens_the_list(sockdir, listed, pressed):
    async with _stand(sockdir) as h:
        _gone(h)
        await h.press(pressed)
        assert "gateways-list" in h.shown and h.answers[-1] == (Toast.no_slot, True)


@pytest.mark.parametrize("payload", ["list-gwnets-9", "list-drift-9-n"])
async def test_a_link_to_a_removed_gateway_opens_the_main_screen(sockdir, monkeypatch, payload):
    async def main(**_):
        return rich.para("main-screen"), None
    monkeypatch.setitem(home.MAINS, ADMIN, main)
    async with _stand(sockdir) as h:
        _gone(h)
        await h.say(f"/start {payload}")
        assert "main-screen" in h.shown


@pytest.mark.parametrize("pressed", [NETS1, DRIFT1], ids=["nets", "drift"])
async def test_a_gateway_of_another_release_line_is_said_so(sockdir, pressed):
    async with _stand(sockdir, list=[dataclasses.replace(ORION, usable=False), VEGA]) as h:
        await h.press(pressed)
        assert terms.OTHER_LINE in h.shown


@pytest.mark.parametrize("pressed", [NETS1, DRIFT1], ids=["nets", "drift"])
async def test_the_gateway_name_from_people_is_escaped(sockdir, pressed):
    async with _stand(sockdir, list=[dataclasses.replace(ORION, name="<i>Орион</i>"), VEGA]) as h:
        await h.press(pressed)
        assert "&lt;i&gt;Орион" in h.shown and "<i>Орион" not in h.shown
