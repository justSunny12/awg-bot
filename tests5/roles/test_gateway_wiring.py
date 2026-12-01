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
from awgbot.agent.kernel import starts
from awgbot.agent.settings import model as settings_model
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
    assert {name for name, _, _ in owned} >= {"gw.host", "gw.mon"}, \
        f"владельцы настроек модулей шлюза не названы сборкой: {sorted({n for n, _, _ in owned})}"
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
            (tmp_path / "etc" / decl.file).parent.mkdir(parents=True, exist_ok=True)
            rig.conf.put(decl, _sample(decl))                   # правка файла руками
            load[0].run()
        if (kind, key) not in reached[before:]:
            missed.append(f"{name}: {kind} {key}")
    assert not missed, "запись настройки не дошла до владельца: " + ", ".join(missed)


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


@pytest.fixture
def rig(tmp_path, monkeypatch) -> Rig:
    return assemble(tmp_path, monkeypatch)
