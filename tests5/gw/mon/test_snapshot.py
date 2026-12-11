"""Снимок серверу (такт `gw.mon.push`): собран только из локального, по форме провода; `srv_ep` — адрес сервера при
свежем рукопожатии; `attn` — только у шлюза с ботом до /start; будится коммитами
нижних.

Цена ошибки: снимок, который ходит к хосту или наружу, — такт снимка становится маячком и тормозит канал; `srv_ep`
без свежего рукопожатия — сервер пишет в документ слота адрес, по которому шлюз уже не достучится; `attn` у шлюза
без бота или со своим каналом — «📬 уведомления ждут прочтения», которых никто не ждёт; проглоченный отказ чтения
очереди — сервер читает «ждущих нет», а они есть; снимок не будится коммитом канала — сервер неделю видит старое.
"""
from __future__ import annotations

import dataclasses

import pytest

from awgbot.agent.wire.gwchan import snapshot as wsnap
from awgbot.proto.errors import ApiError
from awgbot.agent.wire.gwchan.snapshot import Adapter, CfgPrints, Snapshot

from ._make import BOT, CONTRACT, LAN_ADDR, LINK_PEER, OTHER_BOT, PUSH, WAKE, mon_stand, tick



def _push(st, scene) -> Snapshot:
    scene.clear()
    st.tick(PUSH)
    snaps = scene.snapshots()
    assert snaps, "такт снимка не отдал снимок каналу"
    return snaps[-1]


def _raw(snap: Snapshot) -> dict:
    """Снимок как его повезёт провод: тип → тело слова `snap`."""
    raw = {f.name: getattr(snap, f.name) for f in dataclasses.fields(snap) if getattr(snap, f.name) is not None}
    if snap.adapters is not None:
        raw["adapters"] = [dataclasses.asdict(a) for a in snap.adapters]
    if snap.cfg is not None:
        raw["cfg"] = {"gen": snap.cfg.gen, **dict(snap.cfg.prints)}
    if raw.get("peer_nets") is not None:
        raw["peer_nets"] = dataclasses.asdict(raw["peer_nets"])
        raw["peer_nets"]["missing"] = list(raw["peer_nets"]["missing"])
    if snap.bundle is not None:
        raw["bundle"] = dict(snap.bundle)
    return raw


def test_the_snapshot_carries_the_last_tick_and_the_local_facts(tmp_path):
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    snap = _push(st, scene)
    assert isinstance(snap, Snapshot)
    assert snap.egress_ok is True, "вердикт выхода наружу последнего такта не доехал"
    assert snap.srv_ep == LINK_PEER, "адрес сервера при свежем рукопожатии не доехал"
    assert (snap.mark_status, snap.lan_addr) == ("confirmed", LAN_ADDR)
    assert snap.adapters == (Adapter(p="telegram", handle="gw_bot", name="DUMMY gw bot", heard="ok"),)
    assert snap.cfg == scene.prints, "отпечатки документа не те, что назвал gw.cfg"
    assert snap.attn is None, "свой канал есть, а серверу едет число ждущих"


def test_the_snapshot_keeps_the_form_of_the_wire(tmp_path):
    """То, что монитор кладёт в канал, проходит приём сервера без потерь в полях, которые сервер сверяет."""
    st, scene = mon_stand(tmp_path)
    scene.seen_by = None
    tick(st, scene)
    snap = _push(st, scene)
    back = wsnap.of(wsnap.sanitize(_raw(snap)))
    for name in ("egress_ok", "srv_ep", "attn", "mark_status", "lan_addr", "adapters", "cfg"):
        assert getattr(back, name) == getattr(snap, name), f"поле {name} не пережило приём сервера"


def test_no_server_address_without_a_fresh_handshake(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.peer_fresh = False
    tick(st, scene)
    assert _push(st, scene).srv_ep is None


def test_a_dead_link_gives_no_server_address(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.link_state = "dead"
    tick(st, scene)
    assert _push(st, scene).srv_ep is None


def test_the_snapshot_is_taken_only_from_local_facts(tmp_path):
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    _push(st, scene)                                     # журнал и шов сети — с чистого листа
    ops = set(scene.ops())
    assert not ops & {"gw.host.probe", "gw.lan.observe", "gw.svc.observe", "gw.own.observe", "gw.sshaccess.follow", "health.hardware", "gw.host.heal", "gw.host.reassert"}, \
        f"снимок ходил к хосту: {sorted(ops)}"
    assert scene.net.rounds() == 0, "снимок ходил наружу"


def test_before_the_first_tick_the_egress_is_unknown(tmp_path):
    st, scene = mon_stand(tmp_path)
    snap = _push(st, scene)
    assert snap.egress_ok is None, "такта не было — снимок обязан сказать «не знаю», а не мерить сам"
    assert scene.net.rounds() == 0


def test_a_gateway_whose_bot_does_not_work_sends_no_adapters_and_the_waiting_count(tmp_path):
    """Адаптер выключен (бот шлюза не работает) — как до /start: события ждут, серверу едет их число."""
    st, scene = mon_stand(tmp_path)
    scene.bot_on = False
    scene.waiting = 3
    tick(st, scene)
    snap = _push(st, scene)
    assert snap.adapters == (), "адаптер выключен, а серверу едет адаптер"
    assert snap.attn == 3, "у шлюза с неработающим ботом число ждущих не едет серверу"


@pytest.mark.parametrize("seen_by", [None, f"telegram:{OTHER_BOT}"])
def test_before_start_in_the_current_bot_the_waiting_count_travels(tmp_path, seen_by):
    """Администратор не нажал /start в нынешнем боте (или писал прежнему боту) — серверу едет число ждущих."""
    st, scene = mon_stand(tmp_path)
    scene.seen_by = seen_by
    scene.waiting = 7
    tick(st, scene)
    assert _push(st, scene).attn == 7


def test_after_start_in_the_current_bot_no_attn(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.seen_by = f"telegram:{BOT}"
    tick(st, scene)
    assert _push(st, scene).attn is None


def test_zero_waiting_before_start_travels_as_zero(tmp_path):
    """Ноль ждущих — тоже факт: сервер снимает «ждут прочтения», когда шлюз сказал 0."""
    st, scene = mon_stand(tmp_path)
    scene.seen_by, scene.waiting = None, 0
    tick(st, scene)
    assert _push(st, scene).attn == 0


def test_a_refused_waiting_count_is_not_swallowed_into_no_attn(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.seen_by = None
    tick(st, scene)
    scene.eventq.reset("waiting_count").raises("waiting_count", RuntimeError("DUMMY read failed"))
    scene.clear()
    try:
        st.tick(PUSH)
    except RuntimeError:
        pass
    assert all(s.attn is not None for s in scene.snapshots()), \
        "отказ чтения ждущих проглочен: снимок без поля — сервер прочтёт «ждущих нет»"


def test_the_attn_follows_a_new_bot_without_a_restart(tmp_path):
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    assert _push(st, scene).attn is None
    scene.seen_by = f"telegram:{OTHER_BOT}"               # бот сменился: отметка прежнего бота диалога не доказывает
    assert _push(st, scene).attn == scene.waiting


# ── штамп контракта линка ────────────────────────────────────────────────────

def test_the_snapshot_never_reads_the_secret_link_conf(tmp_path):
    """Штамп — несекретное поле обхода `gw.host` (`Plumbing.contract`): снимок будится каждым коммитом нижних, и
    секретный конфиг линка ради штампа он не читает вовсе."""
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    for _ in range(3):
        assert _push(st, scene).link_contract == CONTRACT
    scene.prints = CfgPrints(gen=4, prints={"env": "0123456789abcdef", "link": "fedcba9876543210"})
    assert _push(st, scene).link_contract == CONTRACT
    assert scene.gwhost.calls_of("link_conf") == [], "снимок читал секретный конфиг линка"


def test_the_link_contract_follows_the_plumbing_of_the_host(tmp_path):
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    assert _push(st, scene).link_contract == CONTRACT
    scene.contract = "3"
    assert _push(st, scene).link_contract == "3", "новый штамп обхода не доехал до снимка"


def test_an_unknown_contract_keeps_the_last_one(tmp_path):
    """Обход не прочитал конфиг линка — «не узнать»: поле прежнее, удачно прочитанное этим процессом, а до первого
    удачного — поля нет (сервер не читает «штамп исчез»)."""
    st, scene = mon_stand(tmp_path)
    scene.contract = None
    assert _push(st, scene).link_contract is None, "штамп не узнан ни разу, а снимок его назвал"
    scene.contract = CONTRACT
    assert _push(st, scene).link_contract == CONTRACT
    scene.contract = None
    assert _push(st, scene).link_contract == CONTRACT, "отказ чтения стёр штамп на сервере"


def test_no_link_conf_is_an_empty_contract(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.contract = ""
    tick(st, scene)
    assert _push(st, scene).link_contract == ""


# ── «разбудить такт снимка» ─────────────────────────────────────────────────

@pytest.mark.parametrize("owner", sorted(WAKE))
def test_a_commit_of_a_lower_module_wakes_the_snapshot(tmp_path, owner):
    st, scene = mon_stand(tmp_path)
    st.commit_of(owner)
    assert PUSH in st.sched.woken(), f"коммит {owner} не разбудил снимок"


def test_a_commit_of_the_channel_puts_a_fresh_snapshot(tmp_path):
    """Сессия открылась или сервер попросил снимок — такт снимка кладёт свежий снимок каналу."""
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    scene.clear()
    scene.waiting, scene.seen_by = 3, None
    st.commit_of("gw.channel")
    assert PUSH in st.sched.run_woken()
    assert [s.attn for s in scene.snapshots()] == [3]


def test_a_commit_of_an_unrelated_module_does_not_wake_the_snapshot(tmp_path):
    st, scene = mon_stand(tmp_path)
    st.commit_of("health")
    assert PUSH not in st.sched.woken()


# ── связь бота шлюза с Telegram ─────────────────────────────────────────────

@pytest.mark.parametrize("heard", ["ok", "refused", "unreachable", None])
def test_the_word_of_the_bot_travels_in_the_adapter_and_unknown_has_no_field(tmp_path, heard):
    from awgbot.agent.gw.channel.snap import to_wire
    st, scene = mon_stand(tmp_path)
    scene.heard = heard
    snap = _push(st, scene)
    assert snap.adapters is not None and snap.adapters[0].heard == heard
    body = to_wire(snap)
    assert ("heard" in body["adapters"][0]) is (heard is not None), "«не узнать» уехало полем"
    assert wsnap.of(wsnap.sanitize(body)).adapters[0].heard == heard, "провод потерял слово бота"


def test_a_gateway_without_a_bot_sends_no_word(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.bot_on = False
    scene.heard = "unreachable"
    assert _push(st, scene).adapters == ()


def test_in_a_pairing_session_the_snapshot_is_not_built(tmp_path):
    """Канал в сессии сопряжения снимок не шлёт: собирать его — чтения службы хоста впустую на каждый коммит
    сопряжения."""
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    scene.joining = True
    scene.clear()
    st.tick(PUSH)
    assert scene.snapshots() == []
    assert [op for op in scene.ops() if op.startswith("gw.host.")] == [], scene.ops()


def test_an_unknown_state_of_the_channel_still_builds_the_snapshot(tmp_path):
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    scene.state_error = ApiError("failed", {"why": "io"})
    assert _push(st, scene) is not None


def test_the_snapshot_reads_the_unit_lines_once_and_hands_them_to_the_prints(tmp_path):
    """Строки юнита — одно живое чтение на сборку: из него и `bundle`, и отпечаток раздела `env`."""
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    _push(st, scene)
    reads = [c for c in scene.journal if c[:2] == ("gw.host", "env")]
    asked = [c[2] for c in scene.journal if c[:2] == ("gw.cfg", "prints")]
    assert len(reads) == 1, f"снимок читает строки юнита {len(reads)} раз"
    assert [a["env"] for a in asked] == [scene.env()], asked


def test_unread_unit_lines_reach_the_prints_as_unknown(tmp_path):
    st, scene = mon_stand(tmp_path)
    tick(st, scene)

    def refuse(_args: dict) -> None:
        raise ApiError("unavailable", {"why": "host"})
    scene.listeners[("gw.host", "env")] = refuse
    _push(st, scene)
    asked = [c[2] for c in scene.journal if c[:2] == ("gw.cfg", "prints")]
    assert [a["env"] for a in asked] == [None], asked


def test_the_snapshot_reads_the_tick_facts_once_and_hands_them_to_the_prints(tmp_path):
    """Факты такта — одно чтение базы на сборку: из него и пометка со штампом, и отпечатки линка и аплинка."""
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    _push(st, scene)
    reads = [c for c in scene.journal if c[:2] == ("gw.host", "plumbing")]
    asked = [c[2] for c in scene.journal if c[:2] == ("gw.cfg", "prints")]
    assert len(reads) == 1, f"снимок читает факты такта {len(reads)} раз"
    assert [a["plumbing"] for a in asked] == [scene.plumbing()], asked
