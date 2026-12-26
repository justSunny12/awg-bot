"""Роль сервера собирается целиком: модули в порядке слоёв, привязанные порты, правила каждой операции, такты и
задачи по договору планировщика, владельцы настроек без пробелов, входы сборки, которые тип не ловит.

Цена ошибки: двадцать три модуля сервера сведены со своими тестами по отдельности, а вместе их собирает только
функция роли. Забытый `put` всплывает при первом вызове на живом сервере (удаление профиля, выдача устройства,
слово шлюза); операция без правила или вне `SERVED` — отказ провода; такт, будящий модуль выше себя, — петля
побудок; шаг старта или такт, падающий на перезапуске службы хоста, — агент, который не поднимается; почта и копии
с разными каталогами — письмо с копией отказывает «файла нет».
"""
from __future__ import annotations

import inspect
import json
from dataclasses import replace
from typing import Any

import pytest

from awgbot.agent import roles
from awgbot.agent.backups import build as backups_build, starts as backups_starts
from awgbot.agent.channels.telegram import build as telegram_build
from awgbot.agent.channels.telegram import serves as telegram_serves
from awgbot.agent.kernel import starts
from awgbot.agent.kernel.events import KERNEL, adopt
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.sched import Job, module_of
from awgbot.agent.kernel.schedrun import Scheduler
from awgbot.agent.kernel.wiring import AssemblyError, Built
from awgbot.agent.roles import server as server_role
from awgbot.agent.settings import model as settings_model
from awgbot.agent.slots import build as slots_build
from awgbot.agent.updates._host.marks import ROLLED
from awgbot.proto import events as ev
from awgbot.proto import events_load
from awgbot.proto.errors import ApiError
from awgbot.proto.ops import ops_of
from awgbot.render.mail import WORDS

from ._make import Rig, assemble, down_host, place as _place, rank as rank_of, register as _register
from ._make import run_task as _run_task, sample as _sample, watch_owners


@pytest.fixture
def rig(tmp_path, monkeypatch) -> Rig:
    return assemble(tmp_path, monkeypatch, role="server")


def _started(rig: Rig) -> None:
    _register(rig)
    starts.run(rig.assembled.modules, after_listen=False)
    starts.run(rig.assembled.modules, after_listen=True)


def _edited(decl: settings_model.Setting[object]) -> object:
    """Значение правки руками, отличное от умолчания: сверка видит изменение только тогда (одинаковое — не правка).
    Владельца с проверкой оно может не пройти — тогда дошла проверка, и этого довольно."""
    lim = decl.limits
    if lim.kind == "bool":
        return not decl.default
    if lim.kind == "int":
        n = int(str(decl.default))
        return n + 1 if lim.hi is None or n + 1 <= lim.hi else n - 1
    if lim.kind == "list":
        return [*tuple(decl.default or ()), "1"]
    return _sample(decl)


def _server_jobs(rig: Rig) -> list[Job]:
    return [j for m in rig.assembled.modules for j in m.jobs if not j.roles or "server" in j.roles]


# ── состав роли ─────────────────────────────────────────────────────────────
def test_the_modules_and_defs_are_the_server_layers_in_order(rig):
    assert rig.names() == roles.SERVER_ORDER, "модули роли — не порядок слоёв сервера"
    assert tuple(d.name for d in rig.defs) == roles.SERVER_ORDER, "объявления роли — не порядок слоёв сервера"


def test_each_built_carries_the_api_of_its_definition(rig):
    """На сервере у каждого имени — полная форма модуля: договор собранного — ровно `Api` объявления."""
    by_name = {d.name: d for d in rig.defs}
    wrong = [m.name for m in rig.assembled.modules if m.contract is not by_name[m.name].api.Api]
    assert not wrong, "договор собранного модуля не `Api` его объявления: " + ", ".join(wrong)
    assert all(isinstance(m, Built) and inspect.isclass(m.contract) for m in rig.assembled.modules)


def test_the_executor_answers_every_operation_the_role_serves(rig):
    missing = [f"{m.name}.{op}" for m in rig.assembled.modules
               for op in rig.assembled.served.get(m.name, frozenset()) if not callable(getattr(m.api, op, None))]
    assert not missing, "роль исполняет операцию, которой у исполнителя нет: " + ", ".join(missing)


def test_a_built_module_is_found_by_its_wire_name(rig):
    assert rig.assembled.of("backups").name == "backups"
    with pytest.raises(AssemblyError):
        rig.assembled.of("gw.host")


# ── порты (места и их исполнения — test_server_ports.py) ─────────────────────
def test_the_kernel_port_says_the_server_writes_alone(rig):
    writes = rig.assembled.writes.get()
    assert writes.here() is True and writes.barred() is False, "у сервера без пары запись не своя или запрещена"


def test_the_bot_port_is_the_place_handed_to_the_channel_module(tmp_path, monkeypatch):
    """`Assembled.ui` — то самое место, которое получил модуль канала: исполнение, поставленное проводом в поле,
    видит модуль; до бота — исполнение «бота нет»."""
    got = assemble(tmp_path, monkeypatch, role="server")
    assert got.assembled.ui is got.calls["channels.telegram"]["ui"], "поле роли — не место модуля канала"
    assert isinstance(got.assembled.ui.get(), telegram_serves.NoUi)


# ── правила и исполняемые операции ──────────────────────────────────────────
def test_the_rule_table_covers_every_operation_of_every_api(rig):
    want = {f"{d.name}.{op}" for d in rig.defs for op in ops_of(d.api.Api, d.name)}
    have = set(rig.assembled.rules)
    assert not want - have, "операция без правила: " + ", ".join(sorted(want - have))
    assert not have - want, "правило без операции: " + ", ".join(sorted(have - want))


def test_served_is_the_server_part_of_each_definition_and_not_wider(rig):
    want = {d.name: frozenset(d.api.SERVED["server"]) for d in rig.defs}
    assert dict(rig.assembled.served) == want, "исполняемые операции — не SERVED роли сервера"
    built = {m.name: m for m in rig.assembled.modules}
    wide = [f"{n}: {sorted(ops - set(ops_of(built[n].contract, n)))}" for n, ops in rig.assembled.served.items()
            if ops - set(ops_of(built[n].contract, n))]
    assert not wide, "роль исполняет операции вне договора собранного модуля: " + "; ".join(wide)


# ── входы сборки, которые тип не ловит ──────────────────────────────────────
def test_mail_and_backups_share_the_copies_dir_under_the_data_dir(rig):
    want = rig.site.data_dir / backups_build.COPIES
    assert rig.calls["notify.mail"]["copies"] == want, "вложения почты — не из каталога копий"
    assert rig.calls["backups"]["copies"] == want, "копии снимаются не туда, откуда почта берёт вложения"
    assert rig.calls["backups"]["conf_root"] == rig.site.conf_dir, "копия не видит каталог частей"


def test_slots_have_no_secret_port_and_keep_feeds_in_the_data_dir(rig):
    assert "secrets" not in rig.calls["slots"]
    assert rig.calls["slots"]["feeds_path"] == rig.site.data_dir / slots_build.FEEDS


def test_contracts_absent_on_the_gateway_reach_the_server_modules(rig):
    api = {m.name: m.api for m in rig.assembled.modules}
    got = {(mod, arg): rig.calls[mod][arg] is api[arg.replace("telegram", "channels.telegram")]
           for mod, args in (("updates", ("slots", "routing", "migration", "telegram")),
                             ("migration", ("sshaccess",)), ("backups", ("configs",)))
           for arg in args}
    assert all(got.values()), "сборке модуля передан не договор собранного соседа: " + \
        ", ".join(f"{m}.{a}" for (m, a), ok in got.items() if not ok)


def test_the_server_queue_takes_the_records_of_the_gateway_modules_with_events_and_slots_lay_notes_in_it(rig):
    """Уведомления шлюза: очередь сервера принимает записи модулей роли шлюза, у которых там есть события (без перечня
    — каждое событие шлюза легло бы запасным шаблоном; модуль без событий на шлюзе — его записи шлюз прислать мог бы
    только с чужим кодом), слоты кладут их в собранную очередь сервера."""
    voiced = {d.name for d in roles.defs("gateway") if d.events is not None}
    assert voiced < {d.name for d in roles.defs("gateway")}, "у всех модулей шлюза есть события — проверка пуста"
    foreign = rig.calls["notify.eventq"]["foreign"]
    assert set(foreign) == voiced | {KERNEL}
    remarks = {"remarks": [{"code": "gateway_autostart", "rank": 1, "data": "{}"}]}
    got, flaw, why = adopt.fit(events_load.catalog(), ev.evt_health_startup_remarks, "", remarks, foreign)
    assert got is not None and not flaw, f"замечания шлюза при запуске легли бы запасным шаблоном: {why}"
    api = {m.name: m.api for m in rig.assembled.modules}
    assert rig.calls["slots"]["eventq"] is api["notify.eventq"], "слотам передана не очередь сервера"


def test_server_letters_reach_the_words(rig, monkeypatch):
    """Письмо события у сервера строит почтальон очереди словами писем; письмо с копией — словами того же поставщика."""
    mailer = _place(rig, "notify.eventq.mailer").get()
    mail = rig.assembled.of("notify.mail").api                  # договор, над которым почтальон собран
    sent: list[tuple[Any, ...]] = []
    monkeypatch.setattr(mail, "fallback_on", lambda: True)
    monkeypatch.setattr(mail, "box", lambda: object())
    monkeypatch.setattr(mail, "send", lambda *a: sent.append(a) or True)
    assert mailer.alert("событие сервера", "2026-01-15T12:00:00+03:00") is True
    kind, subject, body, files = sent[0]
    assert (kind, subject, files) == ("alert", WORDS.alert_subject(), [])
    assert body == WORDS.alert_body("событие сервера", "2026-01-15T12:00:00+03:00")
    assert rig.calls["notify.mail"]["words"] is WORDS and rig.calls["backups"]["words"] is WORDS


def test_the_backups_copies_dir_is_the_one_the_host_service_names():
    """Копию из каталога копий берёт служба хоста по своему имени каталога: два имени — одно место."""
    from awgbot.core.update import _res
    assert backups_build.COPIES == _res.BACKUPS


def test_settings_watch_the_parts_dir_and_tell_the_scheduler(tmp_path, monkeypatch):
    """Наблюдатель правок руками смотрит каталог частей; принятая запись `settings.set` доходит до планировщика."""
    told: list[tuple[str, ...]] = []
    real = Scheduler.setting_changed

    def seen(self: Scheduler, keys: Any) -> None:
        told.append(tuple(keys))
        real(self, keys)
    monkeypatch.setattr(Scheduler, "setting_changed", seen)
    rig = assemble(tmp_path, monkeypatch, role="server")
    assert rig.calls["settings"]["root"] == rig.site.conf_dir, "наблюдатель правок руками смотрит не каталог частей"
    assert rig.calls["settings"]["changed"] is rig.site.setting_changed, "о принятых ключах не говорится планировщику"
    checked = {k for m in rig.assembled.modules for k in m.setting_checks}
    decl = next(d for d in settings_model.collect(tuple(d.model for d in rig.defs))
                if d.settable and isinstance(d.default, bool) and d.key not in checked)
    (rig.site.conf_dir / decl.file).parent.mkdir(parents=True, exist_ok=True)   # каталог части ставит установщик
    rig.assembled.of("settings").api.set(decl.key, _sample(decl))
    assert any(decl.key in keys for keys in told), "принятая запись настройки не дошла до планировщика"


def test_the_installer_marks_are_read_from_the_data_dir(rig):
    """Метку отката сторожем установщик кладёт в каталог данных — модуль обновлений видит её там."""
    (rig.site.data_dir / ROLLED).write_text(json.dumps({"version": "5.0.1", "prev": "5.0.0", "minutes": 10}))
    assert rig.assembled.of("updates").api.rolled_take() is not None, "метка установщика не видна модулю обновлений"
    assert not (rig.site.data_dir / ROLLED).exists()


def test_the_ui_of_a_restored_copy_waits_for_the_bot_in_the_channel_dir(rig):
    """Следы интерфейса восстановленной копии шаг старта `backups` переносит модулю канала — часть ждёт бота в
    каталоге ожидания под каталогом данных, а файл восстановления убран."""
    data = rig.site.data_dir
    assert rig.calls["backups"]["data"] == data, "маркеры восстановления читаются не из каталога данных"
    assert rig.calls["channels.telegram"]["ui_dir"] == data / telegram_build.UI_WAIT
    (data / backups_starts.DONE).write_text("{}")
    (data / backups_starts.UI).write_bytes(b'{"ui": 1}')
    step = next(s for s in rig.assembled.of("backups").starts if s.name == "backups.restore_done")
    step.run()
    waiting = rig.assembled.of("channels.telegram").api.ui_pending()
    assert waiting is not None, "следы интерфейса восстановленной копии бота не ждут"
    assert (data / telegram_build.UI_WAIT / waiting.print).is_file()
    assert not (data / backups_starts.UI).exists(), "файл следов интерфейса остался — его отдадут на каждом старте"


def test_slots_and_updates_name_their_outward_net(rig):
    from awgbot.agent.slots import _net as slots_net
    from awgbot.agent.slots.channel.transport import Tcp
    from awgbot.agent.updates._net import GitHub
    assert isinstance(rig.calls["slots"]["names"], slots_net.Dns)
    assert isinstance(rig.calls["slots"]["transport"], Tcp)
    assert isinstance(rig.calls["updates"]["net"], GitHub)


@pytest.mark.parametrize("missing", ["data_dir", "conf_dir"])
def test_without_a_named_dir_the_server_is_not_assembled(rig, missing):
    rig.calls.clear()
    with pytest.raises(AssemblyError) as got:
        server_role.server(rig.base, down_host(), replace(rig.site, **{missing: None}))
    assert rig.calls == {}, "сборка начала создавать модули до отказа"
    named = {"data_dir": "данных", "conf_dir": "частей"}           # отказ называет тот каталог, которого нет
    other = "conf_dir" if missing == "data_dir" else "data_dir"
    assert named[missing] in str(got.value) and named[other] not in str(got.value), str(got.value)


def test_the_assembled_role_is_the_server(rig):
    assert rig.assembled.role == "server"


# ── владельцы настроек ──────────────────────────────────────────────────────
def test_owner_keys_are_declared_by_their_own_module_and_named_once(rig):
    by_name = {d.name: {s.key for s in settings_model.collect((d.model,))} for d in rig.defs}
    foreign, twice = [], []
    seen: dict[tuple[str, str], str] = {}
    for m in rig.assembled.modules:
        for kind, keys in (("check", m.setting_checks), ("react", m.setting_reacts)):
            for key in keys:
                if key not in by_name[m.name]:
                    foreign.append(f"{m.name}: {kind} {key}")
                if (kind, key) in seen:
                    twice.append(f"{kind} {key}: {seen[kind, key]} и {m.name}")
                seen[kind, key] = m.name
    assert not foreign, "владелец называет ключ чужой модели: " + ", ".join(foreign)
    assert not twice, "ключ назван двумя модулями — `Owners.of` молча возьмёт последний: " + ", ".join(twice)
    assert seen, "у роли сервера нет ни одной настройки с владельцем — проверять нечего"


def test_a_setting_of_every_module_with_an_owner_reaches_that_owner(tmp_path, monkeypatch):
    """Ключ с экраном — записью `settings.set`; ключ без экрана (пишется только руками) — сверкой файла шагом старта
    `settings.load` (проверка) и путём правки руками (реакция): у сервера каталог частей назван, правку подхватывает
    наблюдатель долгой задачи `settings.watch` и зовёт `edit` — сам наблюдатель тест не поднимает, зовёт то же `edit`."""
    reached = watch_owners(monkeypatch)
    rig = assemble(tmp_path, monkeypatch, role="server")
    decls = {d.key: d for d in settings_model.collect(tuple(d.model for d in rig.defs))}
    settings = rig.assembled.of("settings")
    load = [s for s in settings.starts if s.name == "settings.load"]
    watch = [t for t in settings.tasks if t.name == "settings.watch"]
    assert len(load) == len(watch) == 1, "у настроек нет шага сверки или наблюдения — ключ без экрана не дойдёт"
    edit = watch[0].run.__self__.edit
    owned = [(m.name, kind, key) for m in rig.assembled.modules
             for kind, keys in (("check", m.setting_checks), ("react", m.setting_reacts)) for key in keys]
    assert len({name for name, _, _ in owned}) >= 3, "владельцев настроек у сервера почти нет — сборка их не видит"
    missed = []
    for name, kind, key in owned:
        decl = decls[key]
        before = len(reached)
        if decl.settable:
            try:
                settings.api.set(key, _sample(decl))
            except ApiError:
                pass                                            # отказ владельца — тоже «дошло»
        else:
            (rig.site.conf_dir / decl.file).parent.mkdir(parents=True, exist_ok=True)
            if kind == "check":
                rig.conf.put(decl, _sample(decl))               # правка файла руками, сверка на старте
                load[0].run()
            else:
                rig.conf.put(decl, _edited(decl))               # правка руками на ходу — её подхватывает наблюдатель
                edit()
        if (kind, key) not in reached[before:]:
            missed.append(f"{name}: {kind} {key}")
    assert not missed, "запись настройки не дошла до владельца: " + ", ".join(missed)


# ── такты и задачи ───────────────────────────────────────────────────────────
def test_ticks_register_with_the_scheduler(rig):
    _register(rig)
    assert _server_jobs(rig), "у роли сервера нет ни одного такта"


def test_tick_and_task_names_are_unique_and_belong_to_their_module(rig):
    jobs = [(m.name, j.name) for m in rig.assembled.modules for j in m.jobs]
    tasks = [(m.name, t.name) for m in rig.assembled.modules for t in m.tasks]
    for kind, items in (("такт", jobs), ("задача", tasks)):
        names = [n for _, n in items]
        assert len(names) == len(set(names)), f"{kind}: имя дважды — {sorted(n for n in names if names.count(n) > 1)}"
        stray = [n for owner, n in items if module_of(n) != owner]
        assert not stray, f"{kind} не своего модуля: {stray}"


def test_wake_names_only_lower_modules_of_the_role(rig):
    rank = rank_of(rig)
    wrong = [f"{j.name} → {w}" for m in rig.assembled.modules for j in m.jobs for w in j.wake
             if w not in rank or rank[w] >= rank[m.name]]
    assert not wrong, "такт будится модулем не ниже себя или не из роли: " + ", ".join(wrong)


# ── старт и такты при лежащей службе хоста ───────────────────────────────────
def test_start_steps_go_in_layer_order_and_belong_to_their_module(rig):
    rank = rank_of(rig)
    for group in (False, True):
        steps = [(m.name, s.name) for m in rig.assembled.modules for s in m.starts if s.after_listen is group]
        assert not [n for owner, n in steps if module_of(n) != owner], "шаг старта не своего модуля"
        ranks = [rank[owner] for owner, _ in steps]
        assert ranks == sorted(ranks), "шаги старта идут не в порядке слоёв"


def test_start_steps_on_a_down_host_only_say_unknown(rig):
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
                    if not isinstance(e, (HostRefused, ApiError)):
                        broken.append(f"{s.name}{' (fatal)' if s.fatal else ''}: {type(e).__name__}: {e}")
    assert not broken, "шаг старта на лежащей службе хоста падает не отказом «не узнать»:\n  " + "\n  ".join(broken)


def test_the_start_sequence_does_not_stop_the_process_on_a_down_host(rig):
    try:
        _started(rig)
    except Exception as e:                                       # noqa: BLE001 — какой шаг остановил процесс
        pytest.fail(f"процесс остановлен на лежащей службе хоста ({type(e).__name__}: {e})")
    starts.remarks(rig.assembled.modules, rig.base.events)
    assert not rig.queue.refused, "событие не по каталогу: " + "; ".join(rig.queue.refused)
    assert not rig.queue.foreign(rig.names()), "событие чужого владельца: " + "; ".join(rig.queue.foreign(rig.names()))


def test_one_pass_of_every_tick_on_a_down_host(rig, network):
    """Такт переводит отказ службы хоста в «не узнать» и не отдаёт наружу; в сеть ходят только сетевые такты;
    события прохода — по каталогу и своих владельцев."""
    _started(rig)
    network.clear()
    odd, refused, outward = [], [], []
    for j in _server_jobs(rig):
        try:
            j.run()
        except Exception as e:                                   # noqa: BLE001 — разбор вида отказа
            (refused if isinstance(e, HostRefused) else odd).append(f"{j.name}: {type(e).__name__}: {e}")
        if network and not j.network:
            outward.append(f"{j.name}: {network[0]}")
        network.clear()
    assert not odd, "такт на лежащей службе хоста падает не отказом службы хоста:\n  " + "\n  ".join(odd)
    assert not refused, "такт отдаёт отказ службы хоста наружу:\n  " + "\n  ".join(refused)
    assert not outward, "такт без пометки network ходил в сеть: " + "; ".join(outward)
    assert not rig.queue.refused, "событие не по каталогу: " + "; ".join(rig.queue.refused)
    assert not rig.queue.foreign(rig.names()), "событие чужого владельца: " + "; ".join(rig.queue.foreign(rig.names()))


def test_every_task_runs_on_a_down_host_stops_on_the_event_and_does_not_fail(rig, network):
    _started(rig)
    tasks = [t for m in rig.assembled.modules for t in m.tasks if not t.roles or "server" in t.roles]
    assert tasks, "у роли сервера нет ни одной долгой задачи"
    bad = []
    for task in tasks:
        errors, looked, ended = _run_task(task)
        if errors:
            bad.append(f"{task.name}: упала — {errors[0]}")
        elif not looked:
            bad.append(f"{task.name}: кончилась сама, не дойдя до ожидания сигнала остановки")
        elif not ended:
            bad.append(f"{task.name}: не остановилась по сигналу")
    network.clear()
    assert not bad, "долгая задача на лежащей службе хоста:\n  " + "\n  ".join(bad)
