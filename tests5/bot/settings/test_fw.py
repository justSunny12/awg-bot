"""«🛡 SSH-доступ»: фильтр, список адресов и порт пишут свои операции агента, а не ключи; каждый отказ со словами сказан ими;
служба хоста молчит — раздел открыт и честно говорит, чего не узнать; «убрать» не трогает чужую запись, когда список
сдвинулся; кнопки прежних выпусков устарели; чужие строки (записи списка, шапка sshd_config) экранированы.

Цена ошибки: администратор запирает себе вход (фильтр включён при расхождении порта, убран последний адрес), уверен,
что фильтр стоит, когда таблица прежняя, или видит «всё хорошо», когда о sshd ничего не известно; второе касание
«убрать» удаляет соседний адрес.
"""
from __future__ import annotations

import html
from dataclasses import replace

import pytest

from awgbot.agent.firewall.model import Added, Off, Removed, Resolved, Rivals
from awgbot.agent.sshaccess.model import PortChange
from awgbot.bot.callbacks import PageCB, SetCB
from awgbot.bot.keyboards.common import entry_tag
from awgbot.bot.keyboards.settings import terms as kb
from awgbot.proto.errors import HostRefusal
from awgbot.proto.types import Moment, Port
from awgbot.render.settings import fw as words
from awgbot.render.settings import terms
from awgbot.render.textfmt.atoms import Toast, toast_cap
from tests5.bot.profiles import _card
from tests5.bot.settings._stand import FILTER, OWNER, PORT, stand

FW = "fw"
ENABLED, ALLOW, SSH_PORT = "app.firewall.enabled", "app.firewall.ssh_allow", "app.network.ssh_port"
HOST_DOWN = ("unavailable", {"via": "core", "code": "unavailable"})
A, B = "203.0.113.5", "198.51.100.0/24"
ACTS = ("enable", "disable", "allow_add", "allow_remove")


def _listed(h, *entries: str, enabled: bool = False) -> list[str]:
    """Список живёт у подставного агента: `allow_add` и `allow_remove` правят его, `filter` отдаёт как есть."""
    held = list(entries)
    fw = h.modules["firewall"]

    def add(entries):
        held.extend(e for e in entries if e not in held)
        return Added(entries=list(held), applied=True)

    def remove(entries):
        held.remove(entries[0])
        return Removed(allow=list(held), applied=True)
    fw.reset("filter").answer_with("filter", lambda: replace(FILTER, enabled=enabled, allow=list(held)))
    fw.reset("allow_add").answer_with("allow_add", add)
    fw.reset("allow_remove").answer_with("allow_remove", remove)
    return held


def _del(n: int, entry: str) -> SetCB:
    return SetCB(sec=FW, act="do", key="del", val=f"{n}.{entry_tag(entry)}")


def _said(h) -> list[tuple[str, bool]]:
    """Ответы на нажатия, кроме пустых (открытие раздела)."""
    return [a for a in h.answers if a[0]]


# ── служба хоста молчит ──────────────────────────────────────────────────────
async def test_a_silent_host_service_leaves_the_section_open_and_says_what_is_unknown(sockdir):
    async with stand(sockdir) as h:
        fw, ssh = h.modules["firewall"], h.modules["sshaccess"]
        fw.reset("table").refuse("table", *HOST_DOWN)
        fw.reset("rivals").answer("rivals", Rivals(ufw=None, firewalld=None))
        ssh.reset("owner").refuse("owner", *HOST_DOWN)
        why = HostRefusal(op="host.sshd_listening", code="unavailable", why="", detail="", path="", kind="")
        ssh.reset("port").answer("port", replace(PORT, sshd="unknown", listening=[], why=why))
        await h.press(SetCB(sec=FW))
        shown, datas = h.shown, _card.datas(h.shown)
        assert f'right">{words.ADMINS_ANY}</td>' in shown, "число устройств не узнать — его нет, а не ноль"
        assert words.OWNER_UNKNOWN in shown and words.SSHD_UNKNOWN in shown
        assert f"set:fw:edit:{SSH_PORT}:" not in datas, "владельца не узнать — порт отсюда не меняется"
        assert f"set:fw:toggle:{ENABLED}:on" in datas and f"set:fw:edit:{ALLOW}:" in datas
        assert "ufw" not in shown and "firewalld" not in shown


# ── фильтр ───────────────────────────────────────────────────────────────────
async def test_the_filter_button_asks_for_the_position_it_names(sockdir):
    async with stand(sockdir) as h:
        fw = h.modules["firewall"]
        off = SetCB(sec=FW, act="toggle", key=ENABLED, val=kb.OFF)
        await h.press(off)
        await h.press(off)
        assert len(fw.calls_of("disable")) == 2 and fw.calls_of("enable") == [], "второе касание не включает"
        assert SetCB(sec=FW, act="toggle", key=ENABLED, val=kb.ON).pack() in _card.datas(h.shown)
        await h.press(SetCB(sec=FW, act="toggle", key=ENABLED, val=kb.ON))
        assert len(fw.calls_of("enable")) == 1 and [alert for _, alert in _said(h)] == [False] * 3


@pytest.mark.parametrize("refusal,said", [
    (("failed", {"why": "no_address"}), words.NO_ADDRESS),
    (("failed", {"why": "port_drift", "table": 22, "listening": [2222]}), words.drift_refused(2222, 22)),
    (("busy", {"why": "job", "kind": "sshdport"}), words.BUSY),
    (("unavailable", {"why": "sshd"}), words.SSHD_BLIND)])
async def test_a_refused_filter_says_why_in_a_window_and_keeps_the_screen(sockdir, refusal, said):
    async with stand(sockdir) as h:
        h.modules["firewall"].reset("enable").refuse("enable", *refusal)
        await h.press(SetCB(sec=FW, act="toggle", key=ENABLED, val=kb.ON))
        assert h.answers == [(toast_cap(said), True)] and _card.bodies(h.s) == []


async def test_a_filter_turned_off_while_the_table_stays_old_is_said_honestly(sockdir):
    async with stand(sockdir) as h:
        h.modules["firewall"].reset("disable").answer("disable", Off(applied=False))
        await h.press(SetCB(sec=FW, act="toggle", key=ENABLED, val=kb.OFF))
        assert _said(h) == [(toast_cap(words.OFF_LATER), True)]


# ── «убрать» ─────────────────────────────────────────────────────────────────
async def test_remove_takes_the_named_address_and_a_second_press_finds_the_list_changed(sockdir):
    async with stand(sockdir) as h:
        held = _listed(h, A, B)
        await h.press(SetCB(sec=FW))
        await h.press(_del(0, A))
        await h.press(_del(0, A))                         # кнопка прежнего показа: под номером 0 уже другой адрес
        assert h.modules["firewall"].calls_of("allow_remove") == [{"entries": [A]}] and held == [B]
        assert _said(h) == [(words.removed(A), False), (Toast.list_changed, True)]
        assert _del(0, B).pack() in _card.datas(h.shown)


@pytest.mark.parametrize("refusal,said", [
    (("failed", {"why": "last_address"}), toast_cap(words.LAST_ADDRESS)),
    (("failed", {"why": "absent"}), Toast.list_changed),
    (("busy", {"why": "job", "kind": "sshdport"}), toast_cap(words.BUSY))])
async def test_a_refused_removal_says_why(sockdir, refusal, said):
    async with stand(sockdir) as h:
        _listed(h, A, enabled=True)
        h.modules["firewall"].reset("allow_remove").refuse("allow_remove", *refusal)
        await h.press(_del(0, A))
        assert _said(h) == [(said, True)]


async def test_a_removal_the_table_has_not_caught_up_with_is_said(sockdir):
    async with stand(sockdir) as h:
        _listed(h, A, B)
        h.modules["firewall"].reset("allow_remove").answer("allow_remove", Removed(allow=[B], applied=False))
        await h.press(_del(0, A))
        assert _said(h) == [(words.removed_later(A), False)]


@pytest.mark.parametrize("data", ["set:fw:do:confirm:", "set:fw:do:rollback:", "set:fw:do:port_retry:",
                                  "set:fw:do:port_back:",
                                  "set:fw:do:on:", "set:fw:edit:port:"])
async def test_buttons_of_the_old_release_are_stale_and_act_on_nothing(sockdir, data):
    async with stand(sockdir) as h:
        await h.press(data)
        assert h.answers == [(Toast.stale, True)] and _card.bodies(h.s) == []
        assert [op for op in ACTS if h.modules["firewall"].calls_of(op)] == []
        assert h.modules["sshaccess"].calls_of("port_change") == []


async def test_a_remove_button_without_its_tag_removes_nothing(sockdir):
    async with stand(sockdir) as h:
        _listed(h, A, B)
        await h.press("set:fw:do:del:1")
        assert h.modules["firewall"].calls_of("allow_remove") == [] and _said(h) == [(Toast.list_changed, True)]


# ── список: ввод ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("said,sent", [(A, [A]), (f"{A}, {B}\nvpn.example.org  {A}", [A, B, "vpn.example.org"])])
async def test_entries_go_to_the_agent_split_and_once_and_the_named_rows_are_marked(sockdir, said, sent):
    async with stand(sockdir) as h:
        _listed(h, B)
        await h.press(SetCB(sec=FW, act="edit", key=ALLOW))
        await h.say(said)
        assert h.modules["firewall"].calls_of("allow_add") == [{"entries": sent}]
        assert h.shown.count("<mark>") == len(sent), "уже бывший в списке тоже подсвечен: не ошибка"
        assert not await h.waiting()


async def test_an_address_the_table_has_not_caught_up_with_is_said(sockdir):
    async with stand(sockdir) as h:
        h.modules["firewall"].reset("allow_add").answer("allow_add", Added(entries=[A], applied=False))
        await h.press(SetCB(sec=FW, act="edit", key=ALLOW))
        await h.say(A)
        assert words.ADDED_LATER[1:] in h.shown and not await h.waiting() and "<mark>" not in h.shown


@pytest.mark.parametrize("said,why", [(" , ", terms.EMPTY),
                                      (" ".join(f"198.51.100.{n}" for n in range(65)), words.too_many(64)),
                                      ("a" * 254, terms.too_long(words.ENTRY_WHAT, 253))])
async def test_entries_beyond_the_declaration_never_reach_the_agent(sockdir, said, why):
    async with stand(sockdir) as h:
        await h.press(SetCB(sec=FW, act="edit", key=ALLOW))
        await h.say(said)
        assert html.escape(why, quote=False) in h.shown and await h.waiting()
        assert h.modules["firewall"].calls_of("allow_add") == []


@pytest.mark.parametrize("data,said", [({"entry": "<b>x</b>", "shape": "chars"}, words.not_entry("<b>x</b>")),
                                       ({"entry": "2001:db8::1", "shape": "ipv6"}, words.ipv6("2001:db8::1"))])
async def test_an_entry_the_agent_refuses_is_named_escaped_and_the_input_stays(sockdir, data, said):
    async with stand(sockdir) as h:
        h.modules["firewall"].reset("allow_add").refuse("allow_add", "failed", {"why": "entry", **data})
        await h.press(SetCB(sec=FW, act="edit", key=ALLOW))
        await h.say(f"{A} {data['entry']}")
        assert html.escape(said, quote=False) in h.shown and "<b>x</b>" not in h.shown and await h.waiting()


# ── порт ─────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("refusal,said,alive", [
    (("failed", {"why": "same", "port": 22}), words.same(22), True),
    (("failed", {"why": "port_taken", "port": 2222, "by": "nginx"}), words.taken(2222, "nginx"), True),
    (("failed", {"why": "port_taken", "port": 2222, "by": None}), words.taken(2222, ""), True),
    (("busy", {"why": "job", "kind": "sshdport"}), words.BUSY, True),
    (("failed", {"why": "foreign_owner", "kind": "omv", "listening": 22}), words.FOREIGN, False)])
async def test_a_refused_port_says_why_and_only_a_foreign_owner_closes_the_input(sockdir, refusal, said, alive):
    async with stand(sockdir) as h:
        h.modules["sshaccess"].reset("port_change").refuse("port_change", *refusal)
        await h.press(SetCB(sec=FW, act="edit", key=SSH_PORT))
        await h.say("2222")
        assert html.escape(said, quote=False) in h.shown and await h.waiting() == alive


async def test_a_port_out_of_range_never_reaches_the_agent(sockdir):
    async with stand(sockdir) as h:
        await h.press(SetCB(sec=FW, act="edit", key=SSH_PORT))
        for said in ("0", "70000", "порт"):
            await h.say(said)
            assert terms.bad_number(words.PORT_WHAT, 1, 65535, "") in h.shown and await h.waiting(), said
        assert h.modules["sshaccess"].calls_of("port_change") == []


async def test_an_accepted_port_change_shows_the_old_port_changing_without_its_verb(sockdir):
    async with stand(sockdir) as h:
        ssh = h.modules["sshaccess"]
        going = replace(PORT, table=Port(2222), change=PortChange(Port(22), Port(2222), Moment("2026-12-26T12:00:00+05:00")))
        await h.press(SetCB(sec=FW, act="edit", key=SSH_PORT))
        ssh.reset("port").answer("port", going)
        ssh.reset("port_change").answer("port_change", going)
        await h.say("2222")
        assert ssh.calls_of("port_change") == [{"port": 2222}] and not await h.waiting()
        assert f"<mark>{words.changing(22, 2222)}</mark>" in h.shown
        assert f"set:fw:edit:{SSH_PORT}:" not in _card.datas(h.shown), "смена идёт — вторую не начинают"


# ── что показано ─────────────────────────────────────────────────────────────
async def test_the_owner_of_sshd_config_takes_the_port_verb_away_and_its_header_is_escaped(sockdir):
    async with stand(sockdir) as h:
        ssh = h.modules["sshaccess"]
        ssh.reset("owner").answer("owner", replace(OWNER, kind="omv"))
        await h.press(SetCB(sec=FW))
        assert words.OMV in h.shown and f"set:fw:edit:{SSH_PORT}:" not in _card.datas(h.shown)
        assert f'right">{words.port(22, "omv")}</td>' in h.shown
        ssh.reset("owner").answer("owner", replace(OWNER, kind="generator", files=["/etc/ssh/a&b.conf"],
                                                   detail="<b>do not edit</b>"))
        await h.press(SetCB(sec=FW))
        assert "a&amp;b.conf" in h.shown and "&lt;b&gt;do not edit&lt;/b&gt;" in h.shown and "<b>do not edit" not in h.shown


@pytest.mark.parametrize("owner,other", [("none", "omv"), ("omv", "none")])
async def test_sshd_on_another_port_is_named_with_what_to_do(sockdir, owner, other):
    """Совет — по владельцу конфига: бот ведёт — сменить порт здесь; другая программа — бот перейдёт сам."""
    async with stand(sockdir) as h:
        _listed(h, A, enabled=True)
        h.modules["sshaccess"].reset("port").answer("port", replace(PORT, listening=[Port(2222)], drift=True))
        h.modules["sshaccess"].reset("owner").answer("owner", replace(OWNER, kind=owner))
        await h.press(SetCB(sec=FW))
        said = [words.sshd("listening", 2222, 22, drift=True, on=True, owner=o) for o in (owner, other)]
        assert said[0] in h.shown and said[1] not in h.shown and "2222" in said[0]


async def test_who_the_filter_lets_in_is_never_shown_as_all_is_well(sockdir):
    async with stand(sockdir) as h:
        fw = h.modules["firewall"]
        held = _listed(h, enabled=True)
        await h.press(SetCB(sec=FW))
        assert words.LETS_EMPTY in h.shown and words.NO_LIST in h.shown
        held += ["a<b.example.org", A]
        fw.reset("resolved").answer("resolved", Resolved(allow4=[], tunnel4=[], unresolved=["a<b.example.org"], held=[],
                                                         open_to_all=True))
        fw.reset("rivals").answer("rivals", Rivals(ufw=True, firewalld=True))
        h.modules["sshaccess"].reset("port").answer("port", replace(PORT, sshd="stopped", listening=[]))
        await h.press(SetCB(sec=FW))
        shown = h.shown
        assert words.LETS_UNRES in shown and shown.count(words.UNRESOLVED) == 1
        assert "<code>a&lt;b.example.org</code>" in shown
        assert words.SSHD_DOWN in shown and words.UFW in shown and words.FIREWALLD in shown


async def test_a_long_list_turns_pages_and_remove_keeps_the_number_in_the_whole_list(sockdir):
    async with stand(sockdir) as h:
        many = [f"198.51.100.{n}" for n in range(15)]
        _listed(h, *many)
        await h.press(SetCB(sec=FW))
        assert sum(d.startswith("set:fw:do:del:") for d in _card.datas(h.shown)) == 5
        await h.press(PageCB(screen=FW, ref=0, page=2, back=SetCB(sec=FW).pack()))
        datas = _card.datas(h.shown)
        assert _del(14, many[14]).pack() in datas and _del(0, many[0]).pack() not in datas
