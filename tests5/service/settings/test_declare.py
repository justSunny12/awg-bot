"""Объявления настроек и как их собирает роль: таблица `collect`, порт `Owners`, правила операций, чтение
чужого значения только через договор владельца.

Цена ошибки: ключ, объявленный двумя модулями, молча берёт умолчание того, кто собран последним;
проверка владельца не зовётся при записи с экрана (аварии на e-mail включаются без ящика); отказ
реакции владельца отменяет уже сделанную запись; экран настроек открыт с терминала или чужой
роли; модуль читает чужую настройку ключом и расходится с владельцем, когда тот меняет смысл.
"""
from __future__ import annotations

import ast
import types
from pathlib import Path

import pytest

import awgbot.agent as agent_pkg
from awgbot.agent.access.model import CHAT, rule_of
from awgbot.agent.kernel.wiring import AssemblyError, Built
from awgbot.agent.settings import api as settings_api
from awgbot.agent.settings import model as settings_model
from awgbot.agent.settings.model import Limits, Setting
from awgbot.proto.errors import ApiError

from . import _make


def _model(name: str, *decls: Setting[object]) -> types.ModuleType:
    mod = types.ModuleType(name)
    mod.SETTINGS = decls                                  # type: ignore[attr-defined]
    return mod


# ── collect ──────────────────────────────────────────────────────────────────

def test_collect_gathers_the_declarations_of_the_role_and_the_kernel_ones():
    a = Setting("app.health.step", 60, Limits("int", 1), "agent/health.yaml")
    b = Setting("app.routing.enabled", False, Limits("bool"), "agent/routing.yaml")
    got = settings_model.collect([_model("health", a), _model("routing", b)])
    keys = [d.key for d in got]
    assert a.key in keys and b.key in keys, "объявление модуля роли не попало в таблицу"
    for decl in settings_model.KERNEL_SETTINGS:
        assert decl.key in keys, f"настройка ядра {decl.key} не в таблице роли"
    assert len(keys) == len(set(keys))


def test_a_key_declared_twice_stops_the_assembly():
    a = Setting("app.health.step", 60, Limits("int", 1), "agent/health.yaml")
    b = Setting("app.health.step", 30, Limits("int", 1), "agent/health.yaml")
    with pytest.raises(AssemblyError):
        settings_model.collect([_model("health", a), _model("gw.mon", b)])


def test_a_module_cannot_redeclare_a_kernel_setting():
    again = Setting(settings_model.MONITOR_MINUTES.key, 5, Limits("int", 1), "agent/schedule.yaml")
    with pytest.raises(AssemblyError):
        settings_model.collect([_model("health", again)])


# ── правила операций ─────────────────────────────────────────────────────────

def test_set_is_open_to_the_administrator_only_from_the_chat():
    r = rule_of(settings_api.Api.set)
    assert r is not None and r.roles == frozenset({"admin"}) and r.via == CHAT and not r.unclaimed, \
        "запись настроек открыта не только администратору из чата"


def test_kept_and_kept_put_are_not_seen_from_the_wire():
    for op in (settings_api.Api.kept, settings_api.Api.kept_put):
        r = rule_of(op)
        assert r is not None and r.roles == frozenset() and not r.anyone, f"{op.__name__} виден с провода"


def test_every_role_serves_all_settings_operations():
    """Выгрузку файлов настроек (`files`, `broken`) для частей пакета второму серверу исполняет только сервер."""
    for role in ("gateway", "guest"):
        assert settings_api.SERVED[role] == {"get", "rules", "zone", "set", "kept", "kept_put"}
    assert settings_api.SERVED["server"] == {"get", "rules", "zone", "set", "kept", "kept_put", "files", "broken"}


def test_the_package_reads_are_not_seen_from_the_wire():
    for op in (settings_api.Api.files, settings_api.Api.broken):
        r = rule_of(op)
        assert r is not None and r.roles == frozenset() and not r.anyone, f"{op.__name__} виден с провода"


# ── порт Owners над Built модулей ────────────────────────────────────────────

def _built(name: str, checks=None, reacts=None) -> Built[object]:
    return Built(name=name, contract=object, api=object(), setting_checks=checks or {},
                 setting_reacts=reacts or {})


def test_owners_runs_the_check_of_the_module_that_declared_it():
    def no_box(text: str) -> object:
        raise ApiError("failed", {"why": "no_mailbox"})

    owners = _make.owners_of([_built("notify.mail", checks={"notifications.email_fallback": no_box}),
                              _built("updates", checks={"updates.poll_schedule": lambda t: "month"})])
    assert owners.checked("updates.poll_schedule", "never") == "month"
    with pytest.raises(ApiError) as e:
        owners.checked("notifications.email_fallback", "true")
    assert e.value.data.get("why") == "no_mailbox", "отказ владельца подменён портом"
    assert owners.checked("app.health.step", "30") is None, "у ключа без проверки — не «по объявлению»"


def test_owners_runs_the_reaction_and_its_failure_does_not_undo_anything():
    ran: list[str] = []

    def bad() -> None:
        raise RuntimeError("DUMMY")

    owners = _make.owners_of([_built("routing", reacts={"app.routing.enabled": lambda: ran.append("routing")}),
                              _built("health", reacts={"app.health.step": bad})])
    owners.changed("app.routing.enabled")
    assert ran == ["routing"]
    owners.changed("app.health.step")                   # отказ реакции — строка журнала, не исключение
    owners.changed("app.health.nosuch")                 # реакции нет — ничего


def test_a_failing_reaction_does_not_cancel_the_write(tmp_path):
    st = _make.stand(tmp_path)
    st.owners.raises("changed", RuntimeError("DUMMY"))
    st.act_as("telegram:100200300")
    st.api.set(_make.STEP.key, "40")
    assert st.files.get(_make.STEP) == 40, "отказ реакции владельца отменил запись"


# ── чтение чужого значения — только через договор владельца ──────────────────

def _own_model_names(tree: ast.Module, package: str) -> set[str]:
    """Имена, импортированные из `model` своего пакета (и сам модуль `model` под своим именем)."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        mod = node.module or ""
        if node.level:                                       # from .model import X / from . import model
            if mod == "model" or (mod == "" and any(a.name == "model" for a in node.names)):
                names |= {a.asname or a.name for a in node.names}
        elif mod == f"{package}.model":
            names |= {a.asname or a.name for a in node.names}
        elif mod == package:
            names |= {a.asname or a.name for a in node.names if a.name == "model"}
    return names


def _calls_of_conf(tree: ast.Module) -> list[ast.Call]:
    out: list[ast.Call] = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("get", "put") and isinstance(node.func.value, ast.Attribute)
                and node.func.value.attr == "conf" and node.args):
            out.append(node)
    return out


def _package_of(path: Path, root: Path) -> str:
    rel = path.relative_to(root.parent.parent).with_suffix("")        # от каталога над `awgbot/`
    parts = list(rel.parts)
    # пакет модуля агента: awgbot.agent.<модуль>[.<подмодуль>] — до файла
    return ".".join(parts[:-1])


def _violations(root: Path) -> list[str]:
    """Места `.conf.get/put(X)` в пакетах агента под `root`, где `X` — не из `model` своего пакета."""
    bad: list[str] = []
    for path in sorted(root.rglob("*.py")):
        if path.relative_to(root).parts[0] in ("kernel", "settings"):
            continue                                         # ядро настроек и сам модуль настроек пишут любой ключ
        tree = ast.parse(path.read_text(encoding="utf-8"))
        calls = _calls_of_conf(tree)
        if not calls:
            continue
        package = _package_of(path, root)
        while package.count(".") > 2 and not (root.parent.parent / package.replace(".", "/") / "model.py").exists():
            package = package.rpartition(".")[0]
        own = _own_model_names(tree, package)
        for call in calls:
            arg = call.args[0]
            head = arg.value.id if isinstance(arg, ast.Attribute) and isinstance(arg.value, ast.Name) else \
                arg.id if isinstance(arg, ast.Name) else ""
            if head not in own:
                bad.append(f"{path.relative_to(root.parent)}:{call.lineno}")
    return bad


def test_a_module_reads_and_writes_only_its_own_declared_settings():
    """`base.conf.get/put` получают только константу из `model` своего пакета; чужое — чтением договора.

    Модуль `settings` (пишет любой объявленный ключ по операции `set`) и ядро — вне правила."""
    bad = _violations(Path(agent_pkg.__file__).parent)
    assert not bad, "чужая настройка читается или пишется ключом мимо договора владельца: " + ", ".join(bad)


def test_the_foreign_read_guard_sees_a_foreign_constant_and_lets_the_own_one_pass(tmp_path):
    """Самопроверка сторожа выше: без неё он зелёный и тогда, когда ничего не видит."""
    agent = tmp_path / "awgbot" / "agent"
    for pkg in ("traffic", "health"):
        (agent / pkg).mkdir(parents=True)
        (agent / pkg / "model.py").write_text("ONLINE_AFTER = None\n", encoding="utf-8")
    (agent / "traffic" / "ops.py").write_text(
        "from awgbot.agent.traffic.model import ONLINE_AFTER\n"
        "from awgbot.agent.health import model as health_model\n"
        "def own(base):\n    return base.conf.get(ONLINE_AFTER)\n"
        "def foreign(base):\n    return base.conf.get(health_model.ONLINE_AFTER)\n", encoding="utf-8")
    (agent / "health" / "ops.py").write_text(
        "from . import model\n"
        "def own(self):\n    return self._base.conf.get(model.ONLINE_AFTER)\n", encoding="utf-8")
    assert _violations(agent) == ["agent/traffic/ops.py:6"], "сторож чтения чужой настройки слеп или ложно строг"


def test_the_notification_toggles_lie_in_the_agents_notifications_file():
    """Тумблеры уведомлений объявляет и читает агент: строка раскладки ведёт в его файл, а не в файл показа
    бота (иначе правка руками и запись с экрана легли бы в разные файлы)."""
    from awgbot.agent.kernel.conf import place
    from awgbot.agent.notify.mail import model as mail_model
    from awgbot.agent.traffic import model as traffic_model
    from awgbot.common import conflayout

    for decl in (mail_model.FALLBACK, traffic_model.TELL_OVER, traffic_model.TELL_BONUS):
        assert conflayout.locate(decl.key) == ("agent/notifications.yaml", decl.key), \
            f"{decl.key}: строка раскладки ведёт не в файл, где ключ объявлен"
        assert place(decl) == (decl.file, decl.key)
