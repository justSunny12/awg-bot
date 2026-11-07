"""Сторож гостевого режима для всего пакета infra/awg: гость к core хоста не ходит.

Гостевой экземпляр (резерв: бот второй стороны в зоне) работает от того же
пользователя, что и бот хоста, и core принял бы его за него. Поэтому каждая
функция пакета, перенесённая на core, выбирает путь по `config.GUEST` раньше,
чем обратится к `coreclient`. Перечень функций сторож находит сам по
исходникам `infra/awg/*.py`: следующий перенесённый модуль без ветки гостя
роняет его, даже если о стороже никто не вспомнил.

Цена ошибки: команда гостя, дошедшая до core хоста, ложится в состояние самого
хоста — пиры резерва в конфиг основного интерфейса, блокировки гостя в список
блокировок хоста, сверка гостя снимает блокировки хоста. Клиент core гостю
отказывает (`denied`), но фасад превращает отказ в `AwgError`: гость молча
теряет функцию, которая у него работала прежним путём.
"""
from __future__ import annotations

import ast
import inspect
import subprocess
import types
from pathlib import Path

import pytest

from awgbot.common import config
from awgbot.infra import awg, coreclient

pytestmark = pytest.mark.unit

PKG = Path(awg.__file__).parent
KEY = "A" * 43 + "="
# значения по имени параметра — для вызова каждой найденной функции
EXAMPLES = {"ip": "10.8.0.9", "public_key": KEY, "psk": "B" * 43 + "=", "iface": None, "force": True,
            "cidr": "169.254.88.1/26"}


def _sources():
    return {p.stem: p.read_text(encoding="utf-8") for p in sorted(PKG.glob("*.py"))}


def _uses_core(node):
    """Строка первого обращения к `coreclient` в теле функции (или None)."""
    lines = [n.lineno for n in ast.walk(node)
             if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "coreclient"]
    return min(lines) if lines else None


def _guest_branch(fn):
    """Строка ветки гостя на верхнем уровне тела функции (или None)."""
    for st in fn.body:
        if isinstance(st, ast.If) and any(isinstance(n, ast.Attribute) and n.attr == "GUEST"
                                          and isinstance(n.value, ast.Name) and n.value.id == "config"
                                          for n in ast.walk(st.test)):
            return st.lineno
    return None


def _calls(fn):
    """Вызовы в теле: (`name`|`pkg`, имя, строка) — `f(...)` и `pkg.f(...)`."""
    out = []
    for n in ast.walk(fn):
        if isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Name):
                out.append(("name", f.id, n.lineno))
            elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == "pkg":
                out.append(("pkg", f.attr, n.lineno))
    return out


def _owners(fns):
    """Чьё имя видно через пакет (`pkg.f`): у настоящего пакета — модуль, откуда
    его взял `__init__`; у прочих исходников — первый модуль с таким именем."""
    out = {}
    for mod, name in fns:
        target = getattr(awg, name, None)
        real = getattr(target, "__module__", "").rsplit(".", 1)[-1]
        if (real, name) in fns:
            out[name] = real
        else:
            out.setdefault(name, mod)
    return out


def survey(sources):
    """Функции пакета, доходящие до core (сами или через другие функции пакета),
    и нарушения: обращение к core без ветки гостя раньше него. Функции — по
    модулю и имени: у прежнего пути гостя (`*_zone.py`) те же имена."""
    fns = {(mod, node.name): node for mod, text in sources.items()
           for node in ast.parse(text).body if isinstance(node, ast.FunctionDef)}
    owners = _owners(fns)

    def resolve(mod, how, name):
        key = (mod, name) if how == "name" else (owners.get(name), name)
        return key if key in fns else None

    calls = {k: [(resolve(k[0], how, name), line) for how, name, line in _calls(node)] for k, node in fns.items()}
    direct = {k: _uses_core(node) for k, node in fns.items()}
    reach = {k for k, line in direct.items() if line}
    while True:                                          # кто зовёт доходящую до core — сам до неё доходит
        more = {k for k in fns if k not in reach and any(c in reach for c, _l in calls[k])}
        if not more:
            break
        reach |= more
    # в гостевом режиме до core доходит функция, у которой обращение к core
    # (своё или через функцию, которая сама дойдёт) стоит раньше ветки гостя
    guard = {k: _guest_branch(node) for k, node in fns.items()}

    def open_line(k, exposed):
        points = [ln for ln in [direct[k]] if ln] + [ln for c, ln in calls[k] if c in exposed]
        early = [ln for ln in points if guard[k] is None or ln < guard[k]]
        return min(early) if early else None
    exposed: set = set()
    while True:
        more = {k for k in reach if k not in exposed and open_line(k, exposed) is not None}
        if not more:
            break
        exposed |= more
    bad = []
    for k in sorted(exposed):
        called_by = [c for c in fns if any(x == k for x, _l in calls[c])]
        if k[1].startswith("_") and called_by:
            continue                                     # закрытая: её ветку держат вызывающие (проверяются сами)
        bad.append(f"{k[0]}.{k[1]}: обращение к core (строка {open_line(k, exposed)}) без ветки config.GUEST раньше")
    return sorted(name for _m, name in reach), bad


def test_every_function_reaching_core_branches_for_the_guest_first():
    reach, bad = survey(_sources())
    assert bad == [], "\n".join(bad)
    # перенесённое на сегодня — нашлось само (сторож видит пакет, а не список)
    for name in ("add_peer", "remove_peer", "read_server_params", "read_occupied_ips", "show_dump",
                 "awg_responding", "restart_server", "block_ip", "unblock_ip", "blocked_ip_counts",
                 "is_blocked", "blocked_ips"):
        assert name in reach, f"{name} не найдена среди доходящих до core: {reach}"


def test_the_survey_catches_a_moved_function_without_a_guest_branch():
    """Сторож умеет падать: функция с обращением к core без ветки гостя (или с
    веткой после обращения) и открытая функция, зовущая закрытую с core без
    своей ветки, — нарушения."""
    src = {"m": (
        "def ok(x):\n    if config.GUEST:\n        return zone.ok(x)\n    return coreclient.iface().show(x)\n"
        "def late(x):\n    y = coreclient.iface().show(x)\n    if config.GUEST:\n        return None\n    return y\n"
        "def none(x):\n    return coreclient.fw().drop_get()\n"
        "def _inner():\n    return coreclient.fw().drop_get()\n"
        "def outer():\n    return _inner()\n"
        "def through_pkg():\n    return pkg.none(1)\n")}
    reach, bad = survey(src)
    assert set(reach) == {"ok", "late", "none", "_inner", "outer", "through_pkg"}, reach
    assert [b.split(":")[0] for b in bad] == ["m.late", "m.none", "m.outer", "m.through_pkg"], bad


def _cp(stdout=b"", returncode=1):
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=b"")


def test_in_guest_mode_no_function_of_the_package_touches_core(monkeypatch, core_inproc):
    """Каждая открытая функция пакета, доходящая до core, в гостевом режиме
    вызывается — и ни одной попытки взять клиента core, ни одной операции core.
    Прежние команды гостя подменены пустым выводом: исход их разбора здесь не
    предмет, отказ прежнего пути (`AwgError`) допустим."""
    reach, _bad = survey(_sources())
    public = [n for n in reach if not n.startswith("_") and n in awg.__all__]
    assert public, "сторож не нашёл ни одной функции"
    monkeypatch.setattr(config, "GUEST", True)
    asked = []
    monkeypatch.setattr(coreclient, "iface", lambda: asked.append("iface") or pytest.fail("гость взял клиента core"))
    monkeypatch.setattr(coreclient, "fw", lambda: asked.append("fw") or pytest.fail("гость взял клиента core"))
    for prim in ("_exec", "_exec_sh", "_run"):
        monkeypatch.setattr(awg, prim, lambda *a, **k: _cp())
    monkeypatch.setattr(awg, "_exec_i", lambda *a, **k: _cp())
    monkeypatch.setattr(awg, "read_file", lambda p: "[Interface]\nPrivateKey = X\n")
    monkeypatch.setattr(awg, "write_file", lambda p, c: None)
    monkeypatch.setattr(awg, "apply_config", lambda iface=None: None)
    monkeypatch.setattr(awg, "_backup_conf", lambda iface=None: None)
    monkeypatch.setattr(awg, "pubkey_of", lambda priv: KEY)
    ran = []                                         # `ip addr …` гостя — подменой, не на машине набора
    monkeypatch.setattr(awg, "subprocess", types.SimpleNamespace(
        run=lambda args, **k: ran.append(list(args)) or types.SimpleNamespace(returncode=0),
        SubprocessError=subprocess.SubprocessError))
    awg.invalidate_server_params()
    called = []
    for name in public:
        fn = getattr(awg, name)
        params = inspect.signature(fn).parameters
        missing = [p for p in params if p not in EXAMPLES and params[p].default is inspect.Parameter.empty]
        assert not missing, f"{name}: нет примера значения для {missing} — дополни EXAMPLES"
        try:
            fn(**{p: EXAMPLES[p] for p in params if p in EXAMPLES})
        except awg.AwgError:
            pass
        called.append(name)
    awg.invalidate_server_params()
    assert asked == [] and core_inproc.calls == [], f"гость дошёл до core: {asked} {core_inproc.calls}"
    assert set(called) >= {"add_peer", "remove_peer", "read_server_params", "read_occupied_ips", "show_dump",
                           "awg_responding", "restart_server", "block_ip", "unblock_ip", "blocked_ip_counts",
                           "is_blocked", "blocked_ips", "conf_view", "iface_addrs", "ensure_second_address",
                           "drop_second_address"}, called
    assert ran and all(a[:2] == ["ip", "addr"] for a in ran), f"второй адрес гостя не своим путём: {ran}"


# ── прочие модули прежнего слоя, что зовут core ──────────────────────────────
# Пакеты infra/awg и infra/routing сторожатся выше и в test_routing_guest_guard;
# здесь — всякий другой модуль awgbot/, где есть обращение к `coreclient`
# (перечень находится сам: следующий такой модуль без ветки гостя роняет тест).
ROOT = PKG.parents[1]
GUARDED = {PKG, ROOT / "infra" / "routing"}


def _other_core_callers():
    out = {}
    for path in sorted(ROOT.rglob("*.py")):
        if "__pycache__" in path.parts or path.parent in GUARDED or path == ROOT / "infra" / "coreclient.py":
            continue
        text = path.read_text(encoding="utf-8")
        if "coreclient" in text:
            out[str(path.relative_to(ROOT.parent))] = text
    return out


def test_other_modules_reaching_core_branch_for_the_guest_first():
    """Каждая функция вне пакетов AWG и транзита, обращающаяся к core, раньше
    этого отводит гостя (`if config.GUEST:`). Перехват DNS пользователей —
    таблица хоста: гость, дошедший до core, ставил бы её в ядро хоста от
    имени бота хоста."""
    found = _other_core_callers()
    assert "awgbot/infra/admindns.py" in found, f"сторож не видит admindns.py: {sorted(found)}"
    reached = {}
    for rel, text in found.items():
        reach, bad = survey({Path(rel).stem: text})
        assert bad == [], f"{rel}:\n" + "\n".join(bad)
        reached[rel] = reach
    assert "intercept_refresh" in reached["awgbot/infra/admindns.py"], reached


def test_in_guest_mode_admindns_does_not_touch_core(monkeypatch, core_inproc):
    """Делом: каждая функция admindns.py, доходящая до core, в гостевом
    режиме вызывается и не берёт клиента core ни разу."""
    from awgbot.infra import admindns
    reach, _bad = survey({"admindns": Path(admindns.__file__).read_text(encoding="utf-8")})
    public = [n for n in reach if not n.startswith("_")]
    assert public, "сторож не нашёл ни одной функции"
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(coreclient, "dns", lambda: pytest.fail("гость взял клиента core"))
    import inspect
    examples = {"items": [{"n": "NAS", "h": "nas", "a": "10.240.1.10", "p": 445}], "nets": ["10.8.1.0/24"], "digest": "ab"}
    for name in public:
        fn = getattr(admindns, name)
        params = inspect.signature(fn).parameters
        missing = [p for p in params if p not in examples and params[p].default is inspect.Parameter.empty]
        assert not missing, f"{name}: нет примера значения для {missing} — дополни examples"
        try:
            fn(**{p: examples[p] for p in params if p in examples})
        except admindns.AdminDnsError:
            pass                                   # гостю эта функция отказывает словами — и это не обращение к core
    assert core_inproc.calls == [], core_inproc.calls
