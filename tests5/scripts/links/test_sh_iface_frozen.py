"""Интерфейс скриптов поставки под службой хоста заморожен.

Скрипты обвязки (генераторы таблиц, линки, зона резерва, резолверы, зонды) исполняют
служба хоста, юниты при загрузке без Python, установщик и человек из терминала. Все они
договорились о режимах, переменных окружения, кодах выхода и итоговых строках вывода
молча — текстом в двух языках. Переименованный режим, пропавшая переменная или новый код
выхода не роняют ни одного прогона на Mac: ломается загрузка хоста, подъём линка или
откат, и узнают об этом на живом хосте.

Данные — `tests5/fixtures/sh_iface.toml`; разбор — `tests/shiface.py`. Каждая сверка идёт
в обе стороны: записанное есть в коде, имеющееся в коде записано.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests5.kit import shiface as S

DATA = S.load()
SCRIPTS: dict = DATA["scripts"]
CORE: dict = DATA["core"]
SHELL: dict = DATA["shell"]
BASES = {name: name for name in SCRIPTS}          # имя файла скрипта → ключ данных (совпадают)
STYLES = {name: spec["style"] for name, spec in SCRIPTS.items()}


def _views(name: str) -> S.Views:
    return S.lex(S.script_text(SCRIPTS[name]))


def _modes(name: str) -> set[str]:
    return set(SCRIPTS[name]["modes"])


def _callable(name: str) -> set[str]:
    """Что вызывающий вправе передать: режимы и запуск без аргумента, если он описан."""
    return _modes(name) | ({""} if "no_arg" in SCRIPTS[name] else set())


def _env(name: str) -> set[str]:
    return set(SCRIPTS[name]["env"]) | set(SCRIPTS[name].get("env_indirect", {}))


def _as_modes(name: str, values: set[str]) -> set[str]:
    """Значения перечня договора → режимы скрипта (`stage` → `--stage` у скриптов с `--`)."""
    return {"--" + v for v in values} if STYLES[name] == "dash" else set(values)


def _diff(what: str, code: set[str], data: set[str]) -> str:
    return (f"{what}: в коде, но не в данных — {sorted(code - data)}; "
            f"в данных, но не в коде — {sorted(data - code)}")


# ── перечень скриптов ────────────────────────────────────────────────────────

def _core_files() -> list[Path]:
    return sorted((S.ROOT / "awgbot" / "core").rglob("*.py"))


def _shell_files() -> list[str]:
    files = [*S.ROOT.glob("*.sh"), *(S.ROOT / "install").rglob("*.sh"), *(S.ROOT / "tools").rglob("*.sh")]
    return sorted(str(p.relative_to(S.ROOT)) for p in files)


def test_the_described_scripts_are_exactly_those_the_host_service_and_units_run():
    """Скрипт, который служба хоста начала звать (имя файла константой в её модуле) или
    который сам пишет себе юнит загрузки, — интерфейс, который ждут без Python. Не
    записан — его режимы и окружение никто не сторожит; записан лишний — сторож
    стережёт то, чего больше не зовут."""
    run = set()
    for path in _core_files():
        for value in S.module_constants(path).values():
            if value.endswith(".sh"):
                run.add(value.rsplit("/", 1)[-1])
    for path in sorted((S.ROOT / "install").glob("*.sh")):
        if S.unit_modes(path.read_text(encoding="utf-8")):
            run.add(path.name)
    assert run == set(SCRIPTS), _diff("скрипты под службой хоста и юнитами", run, set(SCRIPTS))


# ── что скрипт принимает и чем отвечает ──────────────────────────────────────

@pytest.mark.parametrize("name", sorted(SCRIPTS))
def test_modes_are_exactly_the_branches_of_the_argument_dispatch(name):
    """Режим — ветвь разбора аргумента. Новая ветвь без записи — режим, о котором не
    знает ни один вызывающий; пропавшая — вызов юнита или службы хоста, который упадёт
    в «неизвестный аргумент» на хосте."""
    got = S.dispatch_modes(_views(name).code, SCRIPTS[name]["dispatch"])
    assert got == _modes(name), _diff(f"{name}: режимы", got, _modes(name))


@pytest.mark.parametrize("name", sorted(SCRIPTS))
def test_environment_is_exactly_what_the_script_reads(name):
    """Переменная, которую скрипт читает, — вход: её дают служба хоста, юнит или
    человек. Новая без записи — вход, которого никто не задаёт (скрипт молча возьмёт
    умолчание); снятая — служба хоста передаёт значение в пустоту."""
    spec = SCRIPTS[name]
    views = _views(name)
    got = S.env_reads(views)
    assert got == set(spec["env"]), _diff(f"{name}: окружение", got, set(spec["env"]))
    for key in spec.get("env_indirect", {}):
        assert key not in spec["env"], f"{name}: {key} записан дважды — и прямым чтением, и по имени"
        assert re.search(r"\b" + re.escape(key) + r"\b", views.code), \
            f"{name}: {key} записан чтением по имени, но в тексте скрипта его нет"


@pytest.mark.parametrize("name", sorted(SCRIPTS))
def test_exit_codes_are_exactly_the_literal_exits(name):
    """Код выхода — то, по чему вызывающий отличает «занято» (75) от «отказ» (1) и «не
    тот вызов» (2). Новый код без записи — исход, который вызывающий примет за отказ;
    пропавший — ветвь вызывающего, которая больше не случится."""
    spec = SCRIPTS[name]
    codes, via = S.exits(_views(name))
    assert codes | {"0"} == set(spec["exits"]), _diff(f"{name}: коды выхода", codes | {"0"}, set(spec["exits"]))
    assert via == set(spec.get("exit_vars", [])), _diff(f"{name}: выход с кодом из переменной", via,
                                                         set(spec.get("exit_vars", [])))


@pytest.mark.parametrize("name", sorted(SCRIPTS))
def test_result_lines_are_exactly_the_printed_outcome_words(name):
    """Последняя строка `слово: значение` — итог, по которому служба хоста и агент судят
    об исходе («link: syncconf», «rekey: staged»). Переименованное слово агент примет
    за пустой итог."""
    got = S.results(_views(name))
    want = {k: set(v) for k, v in SCRIPTS[name]["results"].items()}
    assert got == want, _diff(f"{name}: итоговые строки",
                              {f"{k}: {v}" for k, vs in got.items() for v in vs},
                              {f"{k}: {v}" for k, vs in want.items() for v in vs})


@pytest.mark.parametrize("name", sorted(SCRIPTS))
def test_units_written_by_the_script_call_only_its_own_modes(name):
    """Юнит, который скрипт пишет сам, исполняется при загрузке без Python: его режим —
    часть интерфейса наравне с вызовами службы хоста."""
    text = S.script_text(SCRIPTS[name])
    got = S.unit_modes(text)
    want = set(SCRIPTS[name]["units"])
    assert got == want, _diff(f"{name}: режимы юнитов", got, want)
    assert want <= _modes(name), f"{name}: юнит зовёт режимы вне разбора — {sorted(want - _modes(name))}"
    selfs = S.self_calls(_views(name))
    assert selfs == set(SCRIPTS[name]["self"]), _diff(f"{name}: вызовы себя", selfs, set(SCRIPTS[name]["self"]))
    assert selfs <= _modes(name), f"{name}: зовёт себя режимом вне разбора — {sorted(selfs - _modes(name))}"


# ── служба хоста ─────────────────────────────────────────────────────────────

def _core_rel(path: Path) -> str:
    return str(path.relative_to(S.ROOT))


def test_every_host_service_module_naming_a_script_is_described():
    """Модуль службы хоста, в котором появилось имя скрипта или вызов помощника скрипта
    (новая операция, новый вызывающий), обязан быть в данных: иначе его режимы и
    окружение никто не сверяет со скриптом."""
    got = set()
    for path in _core_files():
        if S.script_names_in(path, BASES) or S.mentions(path, BASES) or S.helper_scripts(path, BASES, STYLES):
            got.add(_core_rel(path))
    assert got == set(CORE), _diff("модули службы хоста со скриптами", got, set(CORE))


@pytest.mark.parametrize("module", sorted(CORE))
def test_host_service_passes_exactly_the_described_modes_and_environment(module):
    """Что модуль передаёт скрипту — режимы аргументом и ключи окружения — ровно как
    записано; у режима перечнем договора (`f"--{mode}"`) запись называет перечень."""
    spec = CORE[module]
    calls = spec.get("calls", {})
    if "registry" in spec:
        assert not calls, f"{module}: перечень путей не зовёт скрипты сам"
    uses = S.core_uses(S.ROOT / module, BASES, STYLES, spec.get("default"), set(spec.get("foreign_env", [])))
    text = (S.ROOT / module).read_text(encoding="utf-8")
    for key in spec.get("foreign_env", []):
        assert f'"{key}"' in text, f"{module}: чужого окружения {key} в модуле больше нет — снять из данных"
    assert set(uses) == set(calls), _diff(f"{module}: скрипты", set(uses), set(calls))
    for script, call in calls.items():
        use = uses[script]
        assert use.modes == set(call["modes"]), _diff(f"{module} → {script}: режимы", use.modes, set(call["modes"]))
        assert use.env == set(call["env"]), _diff(f"{module} → {script}: окружение", use.env, set(call["env"]))
        if use.unresolved:
            assert "modes_from" in call, \
                f"{module}:{use.unresolved} → {script}: режим — переменная, перечня в данных нет (modes_from)"


@pytest.mark.parametrize("module", sorted(m for m in CORE if CORE[m].get("calls")))
def test_host_service_calls_only_modes_and_variables_the_script_has(module):
    """Режим, которого нет в разборе скрипта, падает у хоста «неизвестным аргументом»;
    ключ, которого скрипт не читает, — мёртвый вход в окружение root (прежде это
    стерёг тест линка и пары на перечнях `FORMS`)."""
    for script, call in CORE[module]["calls"].items():
        modes = set(call["modes"])
        if "modes_from" in call:
            vals = S.literal_of(call["modes_from"])
            assert vals == set(call["literal"]), _diff(f"{module} → {script}: перечень {call['modes_from']}", vals,
                                                       set(call["literal"]))
            modes |= _as_modes(script, vals)
        assert modes <= _callable(script), f"{module} → {script}: режимов нет в скрипте — {sorted(modes - _callable(script))}"
        env = set(call["env"])
        for ref, names in call.get("env_from", {}).items():
            assert S.names_of(ref) == set(names), _diff(f"{module} → {script}: перечень {ref}", S.names_of(ref), set(names))
            env |= set(names)
        assert env <= _env(script), f"{module} → {script}: скрипт не читает — {sorted(env - _env(script))}"
        if "how_from" in call:
            words = S.how_words(call["how_from"])
            assert words <= set(SCRIPTS[script]["results"]), \
                f"{module} → {script}: итоговых слов нет в выводе скрипта — {sorted(words - set(SCRIPTS[script]['results']))}"


# ── скрипты поставки ─────────────────────────────────────────────────────────

def _shell_calls() -> dict[str, dict[str, list[S.ShellCall]]]:
    out: dict[str, dict[str, list[S.ShellCall]]] = {}
    for rel in _shell_files():
        got = S.shell_calls(rel, BASES)
        if got:
            out[rel] = got
    return out


SHELL_CALLS = _shell_calls()


def test_every_delivery_script_calling_a_script_is_described():
    """Новый вызов в установщике, обновлении, восстановлении или командах терминала —
    новый вызывающий: его режим обязан быть режимом скрипта."""
    got = {(f, s) for f, by in SHELL_CALLS.items() for s in by}
    want = {(f, s) for f, by in SHELL.items() for s in by}
    assert got == want, _diff("вызовы в скриптах поставки", {" → ".join(x) for x in got}, {" → ".join(x) for x in want})


@pytest.mark.parametrize("site", sorted(f"{f} → {s}" for f, by in SHELL.items() for s in by))
def test_delivery_scripts_call_exactly_the_described_modes(site):
    """Режим и переменные перед вызовом — как записано, и все они есть у скрипта:
    снятие установки, зовущее пропавший режим, оставит обвязку на хосте."""
    rel, script = site.split(" → ")
    call = SHELL[rel][script]
    found = SHELL_CALLS.get(rel, {}).get(script, [])
    literal = {c.mode for c in found if not c.mode.startswith(('"$', "$"))}
    dynamic = {c.mode for c in found if c.mode.startswith(('"$', "$"))}
    env = {k for c in found for k in c.env}
    assert literal == set(call["modes"]), _diff(f"{site}: режимы", literal, set(call["modes"]))
    assert dynamic == set(call["dynamic"]), _diff(f"{site}: режимы из переменных", dynamic, set(call["dynamic"]))
    assert env == set(call["env"]), _diff(f"{site}: окружение", env, set(call["env"]))
    assert literal <= _callable(script), f"{site}: режимов нет в скрипте — {sorted(literal - _callable(script))}"
    assert env <= _env(script), f"{site}: скрипт не читает — {sorted(env - _env(script))}"


# ── у каждого режима есть вызывающий ─────────────────────────────────────────

@pytest.mark.parametrize("name", sorted(SCRIPTS))
def test_every_mode_has_a_caller_or_a_named_way_to_reach_it(name):
    """Режим без вызова в коде поставки — либо ручной (справка, показ плана, команда
    терминала с режимом из аргумента человека), либо мёртвый. Обе судьбы записаны
    словами; режим, получивший вызов, из «доходит руками» снимается."""
    spec = SCRIPTS[name]
    called = set(spec["units"]) | set(spec["self"])
    for call in (c for m in CORE.values() for s, c in m.get("calls", {}).items() if s == name):
        called |= set(call["modes"])
        called |= _as_modes(name, set(call.get("literal", [])))
    for by in SHELL.values():
        called |= set(by.get(name, {}).get("modes", []))
    called &= _modes(name)
    by_hand = set(spec["reached_by"])
    assert not called & by_hand, f"{name}: режимы с вызовом в коде записаны «руками» — {sorted(called & by_hand)}"
    assert called | by_hand == _modes(name), _diff(f"{name}: режимы без вызывающего", _modes(name) - called, by_hand)
