"""Роль шлюза собирается целиком: модули в порядке слоёв, привязанные порты, правила каждой операции, такты по
договору планировщика, шаги старта и такты, которые переживают лежащую службу хоста.

Цена ошибки: модули шлюза сведены со своими тестами по отдельности, а вместе их собирает только функция роли.
Забытый `put` всплывает не на сборке, а при первом вызове на живом шлюзе (вопрос человеку, письмо, слово
сервера); операция без правила или вне `SERVED` — отказ провода или открытая не тем входам операция; такт,
будящий модуль выше себя, — петля побудок; шаг старта или такт, падающий на перезапуске службы хоста, — агент,
который не поднимается или молча не наблюдает шлюз.
"""
from __future__ import annotations

import inspect

import pytest

from awgbot.agent import roles
from awgbot.agent.kernel import starts
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.sched import Job, module_of
from awgbot.agent.kernel.wiring import Built
from awgbot.proto.errors import ApiError
from awgbot.proto.ops import ops_of

from ._make import Rig, assemble, bind_calls, executors, handed, place as _place, rank as _rank
from ._make import register as _register


@pytest.fixture
def rig(tmp_path, monkeypatch) -> Rig:
    return assemble(tmp_path, monkeypatch)


def _expected() -> tuple[str, ...]:
    return roles.GATEWAY_ORDER


def _gateway_jobs(rig: Rig) -> list[Job]:
    """Такты, которые планировщик шлюза ставит: такт с `roles` без шлюза не регистрируется."""
    return [j for m in rig.assembled.modules for j in m.jobs if not j.roles or "gateway" in j.roles]


def _knowable(e: BaseException) -> bool:
    """Отказ, которым модуль честно говорит «не узнать»: отказ службы хоста или отказ договора."""
    return isinstance(e, (HostRefused, ApiError))


# ── состав роли ─────────────────────────────────────────────────────────────
def test_the_modules_are_the_gateway_layers_in_order(rig):
    """Модули роли — ровно порядок слоёв шлюза."""
    assert tuple(rig.names()) == roles.GATEWAY_ORDER, "модули роли — не порядок слоёв шлюза"


def test_defs_follow_the_same_order(rig):
    assert tuple(d.name for d in rig.defs) == _expected(), "объявления роли — не порядок слоёв шлюза"


def test_each_built_carries_the_contract_its_definition_names(rig):
    """Общий договор сервера на шлюзе исполняет модуль шлюза своей частью договора: `Built.contract` — `Api`
    объявления либо протокол, из которого `Api` собран (`peers.Service`, `firewall.Inbound`)."""
    by_name = {d.name: d for d in rig.defs}
    wrong = []
    for m in rig.assembled.modules:
        d = by_name.get(m.name)
        if d is None or m.contract not in d.api.Api.__mro__:
            wrong.append(f"{m.name}: {getattr(m.contract, '__qualname__', m.contract)}")
    assert not wrong, "договор собранного модуля не из его объявления: " + ", ".join(wrong)


def test_the_executor_answers_every_operation_the_role_serves(rig):
    missing = []
    for m in rig.assembled.modules:
        for op in rig.assembled.served.get(m.name, frozenset()):
            if not callable(getattr(m.api, op, None)):
                missing.append(f"{m.name}.{op}")
    assert not missing, "роль исполняет операцию, которой у исполнителя нет: " + ", ".join(missing)


# ── порты ───────────────────────────────────────────────────────────────────
def test_every_port_place_handed_to_a_module_is_bound(rig):
    loose = sorted(p.label for p in rig.places if not p.bound)
    assert loose == [], "порт не привязан сборкой — откажет первый вызов на шлюзе: " + ", ".join(loose)


def test_each_place_holds_the_executor_of_its_row_and_each_place_is_handed_to_one_build(rig):
    """Место → класс исполнения на все места шлюза; место — по тому, чьей сборке и под каким аргументом передано."""
    from awgbot.agent.access import serves as access_serves
    from awgbot.agent.gw.calls import part as calls_part
    from awgbot.agent.gw.notes import part as notes_part
    from awgbot.agent.gw.cfg import serves as cfg_serves
    from awgbot.agent.gw.join import serves as join_serves
    from awgbot.agent.gw.keep import serves as keep_serves
    from awgbot.agent.gw.lan import serves as lan_serves
    from awgbot.agent.gw.own import serves as own_serves
    from awgbot.agent.gw.rekey import serves as rekey_serves
    from awgbot.agent.gw.svc import serves as svc_serves
    from awgbot.agent.gw.upd import serves as upd_serves
    from awgbot.agent.identity import serves as identity_serves
    from awgbot.agent.kernel.wiring import Solo
    from awgbot.agent.settings import serves as settings_serves
    want = {
        "kernel.writes": (Solo,), "access.actors": (identity_serves.Actors,),
        "access.owners": (access_serves.NoOwners,), "identity.completes.profile": (identity_serves.NoCompletes,),
        "identity.completes.holder": (identity_serves.NoCompletes,),
        "identity.admin_profile": (identity_serves.NoAdminProfile,), "settings.owners": (settings_serves.Owners,),
        "gw.channel.parts": (lan_serves.Part, own_serves.Part, svc_serves.Part, rekey_serves.Part, join_serves.Part,
                             cfg_serves.Part, keep_serves.Part, upd_serves.Part, notes_part.Part,
                             calls_part.Part),
        "gw.rekey.join": (join_serves.JoinSide,), "gw.join.past": (cfg_serves.Past,),
        "updates.sweep": (upd_serves.SweepGate,),
    }
    got = handed(rig)
    assert {k: tuple(type(x) for x in executors(p.get())) for k, (_, p) in got.items()} == want
    assert len(rig.places) == bind_calls("gateway") == len(want), "место создано мимо записи или не передано сборке"
    assert {id(p) for _, p in got.values()} == {id(p) for p in rig.places}, "место не передано ровно одной сборке"


def test_the_gateway_names_its_outward_net_and_has_no_waiting_ui_parts(rig):
    from awgbot.agent.updates._net import GitHub
    assert isinstance(rig.calls["updates"]["net"], GitHub), "сеть наружу обновлений — умолчанием сборки"
    assert rig.assembled.ui is None
    assert "channels.telegram" not in rig.calls
    assert "channels.telegram" not in rig.names()
    assert "channels.telegram" not in rig.assembled.served
    assert rig.calls["updates"]["telegram"] is None
    assert rig.assembled.role == "gateway"


def test_the_kernel_port_says_the_gateway_writes_alone(rig):
    writes = rig.assembled.writes.get()
    assert writes.here() is True and writes.barred() is False, "у шлюза без пары запись не своя или запрещена"


def test_channel_parts_come_in_layer_order_with_one_owner_per_word(rig):
    parts = _place(rig, "gw.channel.parts").get()
    names = [p.name() for p in parts]
    want = ["gw.lan", "gw.own", "gw.svc", "gw.rekey", "gw.join", "gw.cfg", "gw.keep", "gw.upd", "gw.notes", "gw.calls"]
    assert names == want, "части канала — не модули выше канала в порядке слоёв"
    owners: dict[str, list[str]] = {}
    for p in parts:
        for word in p.words():
            owners.setdefault(word, []).append(p.name())
    twice = {w: o for w, o in owners.items() if len(o) > 1}
    assert not twice, f"слово канала разбирают две части: {twice}"


def test_no_module_asks_a_person_on_the_gateway(rig):
    """Ключи линка, аплинк, администраторы и копия настроек решаются без вопроса: модуля вопросов в роли нет."""
    assert not [m.name for m in rig.assembled.modules if m.name.rpartition(".")[2] == "ask"]
    assert not [p.label for p in rig.places if ".ask." in p.label]


# ── правила и исполняемые операции ──────────────────────────────────────────
def test_the_rule_table_covers_every_operation_of_every_api(rig):
    want = {f"{d.name}.{op}" for d in rig.defs for op in ops_of(d.api.Api, d.name)}
    have = set(rig.assembled.rules)
    assert not want - have, "операция без правила: " + ", ".join(sorted(want - have))
    assert not have - want, "правило без операции: " + ", ".join(sorted(have - want))


def test_served_is_the_gateway_part_of_each_definition(rig):
    want = {d.name: frozenset(d.api.SERVED["gateway"]) for d in rig.defs}
    assert dict(rig.assembled.served) == want, "исполняемые операции — не SERVED роли шлюза"


def test_served_is_not_wider_than_the_built_contract(rig):
    built = {m.name: m for m in rig.assembled.modules}
    wide = []
    for name, ops in rig.assembled.served.items():
        m = built.get(name)
        if m is None:
            wide.append(f"{name}: модуля в сборке нет")
            continue
        extra = ops - set(ops_of(m.contract, name))
        if extra:
            wide.append(f"{name}: {sorted(extra)}")
    assert not wide, "роль исполняет операции вне договора собранного модуля: " + "; ".join(wide)


# ── такты и задачи ───────────────────────────────────────────────────────────
def test_ticks_register_with_the_scheduler(rig):
    _register(rig)


def test_tick_and_task_names_are_unique_and_belong_to_their_module(rig):
    jobs = [(m.name, j.name) for m in rig.assembled.modules for j in m.jobs]
    tasks = [(m.name, t.name) for m in rig.assembled.modules for t in m.tasks]
    for kind, items in (("такт", jobs), ("задача", tasks)):
        names = [n for _, n in items]
        assert len(names) == len(set(names)), f"{kind}: имя дважды — {sorted(n for n in names if names.count(n) > 1)}"
        stray = [n for owner, n in items if module_of(n) != owner]
        assert not stray, f"{kind} не своего модуля: {stray}"


def test_wake_names_only_lower_layers(rig):
    rank = _rank(rig)
    wrong = []
    for m in rig.assembled.modules:
        for j in m.jobs:
            for w in j.wake:
                if w in rank and rank[w] >= rank[m.name]:
                    wrong.append(f"{j.name} → {w}")
    assert not wrong, "такт будится модулем не ниже себя: " + ", ".join(wrong)


# ── шаги старта при лежащей службе хоста ─────────────────────────────────────
def test_start_steps_go_in_layer_order_and_belong_to_their_module(rig):
    rank = _rank(rig)
    for group in (False, True):
        steps = [(m.name, s.name) for m in rig.assembled.modules for s in m.starts if s.after_listen is group]
        stray = [n for owner, n in steps if module_of(n) != owner]
        assert not stray, f"шаг старта не своего модуля: {stray}"
        ranks = [rank[owner] for owner, _ in steps]
        assert ranks == sorted(ranks), "шаги старта идут не в порядке слоёв"


def test_the_first_start_mark_is_set_before_the_settings_copy_base(rig):
    """Свежая установка: отметка первого запуска (`gw.join`, признак «база от установщика») ставится шагом старта
    раньше мерила копии настроек (`gw.keep.base`) — иначе копия чистой установки неотличима от правленой."""
    steps = [s.name for m in rig.assembled.modules for s in m.starts if not s.after_listen]
    assert "gw.join.first_start" in steps, "шага отметки первого запуска нет — признак свежей установки не передан"
    assert steps.index("gw.join.first_start") < steps.index("gw.keep.base"), "мерило копии раньше отметки"


def test_start_steps_on_a_down_host_only_say_unknown(rig):
    """Шаг, чей отказ — не «не узнать» (ошибка сборки, непривязанный порт, тип не тот), ядро записало бы строкой
    журнала и пошло дальше — тест ловит его здесь."""
    _register(rig)
    broken = []
    for group in (False, True):
        for m in rig.assembled.modules:
            for s in m.starts:
                if s.after_listen is not group:
                    continue
                try:
                    s.run()
                except Exception as e:                           # noqa: BLE001 — разбор вида отказа
                    if not _knowable(e):
                        broken.append(f"{s.name}{' (fatal)' if s.fatal else ''}: {type(e).__name__}: {e}")
    assert not broken, "шаг старта на лежащей службе хоста падает не отказом «не узнать»:\n  " + "\n  ".join(broken)


def test_the_start_sequence_does_not_stop_the_process_on_a_down_host(rig):
    _register(rig)
    try:
        starts.run(rig.assembled.modules, after_listen=False)
        starts.run(rig.assembled.modules, after_listen=True)
    except Exception as e:                                       # noqa: BLE001 — какой шаг остановил процесс
        fatal = [s.name for m in rig.assembled.modules for s in m.starts if s.fatal]
        pytest.fail(f"процесс остановлен на лежащей службе хоста ({type(e).__name__}: {e}); шаги fatal: {fatal}")
    starts.remarks(rig.assembled.modules, rig.base.events)
    assert not rig.queue.refused, "событие не по каталогу: " + "; ".join(rig.queue.refused)
    assert not rig.queue.foreign(rig.names()), "событие чужого владельца: " + "; ".join(rig.queue.foreign(rig.names()))


# ── один проход каждого такта при лежащей службе хоста ───────────────────────
def _tick_all(rig: Rig, network: list[str]) -> tuple[list[str], list[str], list[str]]:
    """(исключения, кроме отказа службы хоста; отказы службы хоста наружу; несетевые такты, ходившие в сеть)."""
    _register(rig)
    starts.run(rig.assembled.modules, after_listen=False)
    starts.run(rig.assembled.modules, after_listen=True)
    network.clear()
    odd: list[str] = []
    refused: list[str] = []
    outward: list[str] = []
    jobs = _gateway_jobs(rig)
    assert jobs, "у роли шлюза нет ни одного такта"
    for j in jobs:
        try:
            j.run()
        except Exception as e:                                   # noqa: BLE001 — разбор вида отказа
            (refused if isinstance(e, HostRefused) else odd).append(f"{j.name}: {type(e).__name__}: {e}")
        if network and not j.network:
            outward.append(f"{j.name}: {network[0]}")
        network.clear()
    return odd, refused, outward


def test_one_pass_of_every_tick_on_a_down_host_raises_only_host_refusals(rig, network):
    odd, _, _ = _tick_all(rig, network)
    assert not odd, "такт на лежащей службе хоста падает не отказом службы хоста:\n  " + "\n  ".join(odd)


def test_one_pass_of_every_tick_on_a_down_host_keeps_the_refusal_inside(rig, network):
    """Отказ службы хоста такт переводит в «не узнать» и не отдаёт наружу."""
    _, refused, _ = _tick_all(rig, network)
    assert not refused, "такт отдаёт отказ службы хоста наружу:\n  " + "\n  ".join(refused)


def test_only_network_ticks_go_outward(rig, network):
    _, _, outward = _tick_all(rig, network)
    assert not outward, "такт без пометки network ходил в сеть: " + "; ".join(outward)


def test_events_of_the_pass_follow_the_catalog(rig, network):
    _tick_all(rig, network)
    assert not rig.queue.refused, "событие не по каталогу: " + "; ".join(rig.queue.refused)
    assert not rig.queue.foreign(rig.names()), "событие чужого владельца: " + "; ".join(rig.queue.foreign(rig.names()))


def test_built_values_are_built(rig):
    assert all(isinstance(m, Built) for m in rig.assembled.modules)
    assert all(inspect.isclass(m.contract) for m in rig.assembled.modules)


def test_a_built_module_is_found_by_its_wire_name_and_a_missing_one_is_an_assembly_error(rig):
    from awgbot.agent.kernel.wiring import AssemblyError
    assert rig.assembled.of("gw.host").name == "gw.host"
    with pytest.raises(AssemblyError):
        rig.assembled.of("reserve")


def test_gateway_does_not_serve_identity_chat_operations(rig):
    from awgbot.agent import serve
    from awgbot.agent.kernel.actlog import ActionLog
    from awgbot.agent.kernel.idem import DbIdem
    from awgbot.proto.errors import RemoteError
    from awgbot.proto.transport.inproc import InProc

    assert rig.assembled.served["identity"] == {"of_binding", "admin", "admin_put"}
    dispatcher = serve.dispatcher(rig.assembled, idem=DbIdem(rig.kernel), log=ActionLog(rig.kernel))
    client = InProc(dispatcher, client="bot", part="bot", via=serve.PART)
    client.hello()
    with pytest.raises(RemoteError) as err:
        client.call("identity.claim", {"code": "DUMMY"}, actor="telegram:5")
    assert err.value.name == "unknown_op"
