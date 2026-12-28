"""Роль шлюза связана целиком: настройки доходят до владельцев всех модулей, долгие задачи идут и останавливаются на
лежащей службе хоста, побудки тактов называют модули роли.

Цена ошибки: порт владельцев настроек собран не по всем модулям — администратор меняет период монитора или порог
температуры, запись принята, а монитор живёт по-старому до перезапуска (или принимает значение, которое его проверка
отвергла бы); долгая задача падает на перезапуске службы хоста — сессия канала стоит до
перезапуска агента; опечатка в имени побудки — такт, который не будится никогда, и шлюз молча не наблюдает то, что
должен.
"""
from __future__ import annotations

import pytest

from awgbot.agent import roles
from awgbot.agent.gw.mon.model import MONITOR_MINUTES
from awgbot.agent.health.model import FRESH_TICKS, Resources, Taken
from awgbot.agent.kernel import starts
from awgbot.agent.settings import model as settings_model
from awgbot.agent.settings.model import FED
from awgbot.agent.wire.gwchan import doc
from awgbot.proto.errors import ApiError

from ._make import LIMIT_S, Rig, assemble, register as _register, run_task as _run_task, sample as _sample
from ._make import watch_owners


# ── (а) владельцы настроек ───────────────────────────────────────────────────
def test_a_setting_of_every_module_with_an_owner_reaches_that_owner(tmp_path, monkeypatch):
    """Ключ с экраном — записью `settings.set`; ключ без экрана (пишется только руками) — сверкой файла шагом старта
    `settings.load`. Проверка владельца должна быть позвана (прошла или отказала — всё равно), реакция — тоже."""
    reached = watch_owners(monkeypatch)
    rig = assemble(tmp_path, monkeypatch)
    decls = {d.key: d for d in settings_model.collect(tuple(d.model for d in rig.defs))}
    settings = rig.assembled.of("settings")
    load = [s for s in settings.starts if s.name == "settings.load"]
    assert len(load) == 1, "у настроек нет шага сверки файлов — ключ без экрана владельцу не дойдёт"
    owned = [(m.name, kind, key) for m in rig.assembled.modules
             for kind, keys in (("check", m.setting_checks), ("react", m.setting_reacts)) for key in keys]
    assert owned, "у роли шлюза нет ни одной настройки с владельцем — проверять нечего"
    assert {name for name, _, _ in owned} >= {"gw.host"}, \
        f"владельцы настроек модулей шлюза не названы сборкой: {sorted({n for n, _, _ in owned})}"
    missed = []
    for name, kind, key in owned:
        decl = decls[key]
        before = len(reached)
        if decl.settable and key not in doc.WATCH_KEYS:
            try:
                settings.api.set(key, _sample(decl))
            except ApiError:
                pass                                            # отказ владельца — тоже «дошло»
        else:
            (tmp_path / "etc" / decl.file).parent.mkdir(parents=True, exist_ok=True)
            rig.conf.put(decl, _sample(decl))                   # правка файла руками
            load[0].run()
        if (kind, key) not in reached[before:]:
            missed.append(f"{name}: {kind} {key}")
    assert not missed, "запись настройки не дошла до владельца: " + ", ".join(missed)


def test_the_watch_keys_are_set_by_the_server_only_on_the_assembled_gateway(tmp_path, monkeypatch):
    """Ключи наблюдения на шлюзе операцией настроек не пишутся (их задаёт сервер документом) — и тот, что объявлен
    доступным для правки (порог температуры: на сервере его правят), тоже."""
    rig = assemble(tmp_path, monkeypatch)
    settings = rig.assembled.of("settings")
    decls = {d.key: d for d in settings_model.collect(tuple(d.model for d in rig.defs))}
    assert set(doc.WATCH_KEYS) <= set(decls), "ключ наблюдения не объявлен ролью шлюза"
    for key in doc.WATCH_KEYS:
        with pytest.raises(ApiError) as e:
            settings.api.set(key, _sample(decls[key]))
        assert e.value.data.get("why") == FED, (key, e.value.data)
    assert not any(r.writable for r in settings.api.rules(list(doc.WATCH_KEYS)))


# ── (б) долгие задачи ────────────────────────────────────────────────────────
def test_every_task_runs_on_a_down_host_stops_on_the_event_and_does_not_fail(rig, network):
    _register(rig)
    starts.run(rig.assembled.modules, after_listen=False)
    starts.run(rig.assembled.modules, after_listen=True)
    tasks = [(m.name, t) for m in rig.assembled.modules for t in m.tasks if not t.roles or "gateway" in t.roles]
    assert tasks, "у роли шлюза нет ни одной долгой задачи"
    bad = []
    for owner, task in tasks:
        errors, looked, ended = _run_task(task)
        if errors:
            bad.append(f"{task.name}: упала — {errors[0]}")
        elif not looked:
            bad.append(f"{task.name}: кончилась сама, не дойдя до ожидания сигнала остановки")
        elif not ended:
            bad.append(f"{task.name}: не остановилась по сигналу за {LIMIT_S:.0f} с")
    assert not bad, "долгая задача на лежащей службе хоста:\n  " + "\n  ".join(bad)


# ── (в) побудки тактов ───────────────────────────────────────────────────────
def test_every_wake_of_a_gateway_tick_names_a_module_of_the_role(rig):
    """Планировщик тихо пропускает имя побудки, которого нет в роли, — опечатка в `wake` модуля шлюза не видна ни
    сборке, ни планировщику."""
    order = set(roles.GATEWAY_ORDER)
    wrong = [f"{j.name} → {w}" for m in rig.assembled.modules if m.name.startswith("gw.")
             for j in m.jobs for w in j.wake if w not in order]
    assert not wrong, "такт шлюза будится модулем, которого в роли нет: " + ", ".join(wrong)


# ── (г) новая команда подключения и вопросы прежнего сервера ─────────────────
def _joining(rig: Rig, monkeypatch) -> object:
    """Линк по токену встаёт: служба хоста роли лежит, поэтому постановку линка отвечает тест (всё прочее — модули
    роли как есть)."""
    from awgbot.agent.gw.host.model import Applied
    join = rig.assembled.of("gw.join").api
    monkeypatch.setattr(join._ctx.host, "quarantine_put",                       # type: ignore[attr-defined]
                        lambda conf, channel_port: Applied(state="ok", changed=("link",), how="restarted"))
    return join


def test_a_new_command_drops_the_uplink_held_from_the_previous_server(rig, monkeypatch):
    """Порт привязан: после `gw.join.begin` присланного прежним сервером аплинка у `gw.cfg` нет."""
    from awgbot.agent.gw.cfg import held
    from tests5.gw.cfg._make import MOVED_UPLINK
    from tests5.gw.join._make import token
    cfg = rig.assembled.of("gw.cfg").api._ctx                                    # type: ignore[attr-defined]
    held.put(cfg, MOVED_UPLINK, 9, "b" * 16)
    assert held.get(cfg) is not None
    _joining(rig, monkeypatch).begin(token(rig.clock))                           # type: ignore[attr-defined]
    assert held.get(cfg) is None, "аплинк прежнего сервера пережил новую команду"


def test_a_failed_forget_keeps_the_answers_to_the_previous_server_and_writes_no_pairing(rig, monkeypatch):
    """Забыть присланное прежним, сброс очереди ответов и запись сопряжения — одна транзакция."""
    from awgbot.agent.gw.cfg import reply, serves as cfg_serves
    from tests5.gw.join._make import token
    cfg = rig.assembled.of("gw.cfg").api._ctx                                    # type: ignore[attr-defined]
    reply.queue(cfg, reply.ack(9, "b" * 16))

    def boom(self) -> None:
        raise RuntimeError("DUMMY")
    monkeypatch.setattr(cfg_serves.Past, "forget", boom)
    join = _joining(rig, monkeypatch)
    with pytest.raises(RuntimeError):
        join.begin(token(rig.clock))                                             # type: ignore[attr-defined]
    assert join.progress() is None, "запись сопряжения пережила отказ держателя прежнего сервера"       # type: ignore[attr-defined]
    assert rig.assembled.of("gw.channel").api.queue_drop() == 1, \
        "ответ прежнему серверу сброшен, хотя новая команда откатилась"            # type: ignore[attr-defined]


@pytest.fixture
def rig(tmp_path, monkeypatch) -> Rig:
    return assemble(tmp_path, monkeypatch)


# ── (г) ресурсы хоста мерит такт монитора шлюза ──────────────────────────────
def test_the_freshness_of_the_host_resources_goes_by_the_gateway_monitor_period(tmp_path, monkeypatch):
    """Период такта монитора шлюза задаёт сервер, и с периодом планировщика он расходится: по чужому периоду исправный
    замер назывался бы устаревшим между двумя тактами."""
    rig = assemble(tmp_path, monkeypatch)
    minutes = 10
    (tmp_path / "etc" / MONITOR_MINUTES.file).parent.mkdir(parents=True, exist_ok=True)
    rig.conf.put(MONITOR_MINUTES, minutes)
    assert minutes * 60 > FRESH_TICKS * rig.base.timer.monitor_s(), "периоды не разошлись — сверять нечего"
    health = rig.assembled.of("health").api
    health.observed(Taken(resources=Resources(cpu=None, ram=None, disk=None, disk_avail=None, ram_total=None,
                                              ram_available=None, disks=[], uptime=None, hostname=None,
                                              at=rig.base.clock.moment(), fresh=True),
                          warm=False, temp_mc=None, board=False, root_dev=None))
    rig.clock.shift(minutes=FRESH_TICKS * minutes)
    assert health.resources().fresh is True, "свежесть ресурсов хоста — не по периоду такта монитора"
    rig.clock.shift(seconds=1)
    assert health.resources().fresh is False
