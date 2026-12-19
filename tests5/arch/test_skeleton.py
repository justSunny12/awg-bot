"""Сторож каркаса частей: пакеты на месте, реестр владения читается, точка входа
не запускает то, чего нет.

Что проверяется:
- пакеты core, agent, render, proto, common существуют и описаны в `__init__.py`;
- `owners.toml` загружается, владелец каждой записи — существующий модуль своей
  части (`agent.backups` → awgbot/agent/backups);
- `python -m awgbot <часть>`: core, агент и бот стартуют своим процессом (без
  окружения юнита агент отказывает кодом 2 одной строкой, бот без токена — тоже,
  до хранилища и до aiogram); отказ ничего не создаёт; ни одна часть не читает
  при этом конфигурацию установки и не грузит aiogram.

Цена ошибки: юнит части, запущенный раньше срока, поднял бы полупустой процесс
от root; запись реестра на несуществующий модуль даёт сторожу владения пустое
место, которому «разрешено» всё.
"""
from __future__ import annotations

import ast
import os
import subprocess
import sys

import pytest

from tests5.kit.arch import PKG, ROOT

PARTS_PKGS = ("core", "agent", "render", "proto", "common", "upgrade42")
# слово, которым отказ называет часть: человек в журнале должен понять, что не запустилось
PART_WORD = {"agent": "awg-agent", "bot": "бот"}


# ── пакеты ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", PARTS_PKGS)
def test_each_part_package_exists_and_says_what_it_is(name):
    init = PKG / name / "__init__.py"
    assert init.is_file(), f"нет пакета awgbot/{name}"
    doc = ast.get_docstring(ast.parse(init.read_text(encoding="utf-8")))
    assert doc and len(doc) >= 40, (
        f"awgbot/{name}/__init__.py без описания: что часть делает и что ей можно импортировать")


# ── реестр владения ─────────────────────────────────────────────────────────

def missing_owners(registry, pkg=PKG) -> list[str]:
    """Записи реестра, чей владелец — модуль части пакета, а его пакета или файла нет."""
    out = []
    for rec in registry.records:
        if rec.owner.split(".")[0] not in PARTS_PKGS:
            continue                                     # не модуль пакета: установщик, инструмент, внешний, бот
        path = pkg.joinpath(*rec.owner.split("."))
        if not (path.with_suffix(".py").is_file() or (path / "__init__.py").is_file()):
            out.append(f'[{rec.kind}."{rec.name}"]: владелец {rec.owner} — нет awgbot/{rec.owner.replace(".", "/")}')
    return out


def test_the_owners_registry_loads_and_every_owner_exists():
    from awgbot.proto import owners
    owners.load.cache_clear()
    registry = owners.load()
    assert len(registry.records) >= 10, "реестр пуст — сторожу нечего сверять"
    bad = missing_owners(registry)
    assert not bad, "в owners.toml владелец указывает в пустоту — поправь запись:\n" + "\n".join(bad)


def test_the_owner_check_sees_a_dead_owner():
    """Сторож сторожа: запись на несуществующий модуль ловится, на существующий — нет."""
    from awgbot.proto import owners
    reg = owners.parse('[db."clients"]\nowner = "agent.users"\n'
                       '[db."users"]\nowner = "agent.nosuchmodule"\n'
                       '[tool."join"]\npart = "agent"\n'
                       '[sock."x"]\nowner = "core.compat"\n')
    bad = missing_owners(reg)
    assert len(bad) == 1 and "agent.nosuchmodule" in bad[0], bad


# ── точка входа ─────────────────────────────────────────────────────────────

def test_part_name_is_read_from_the_first_argument():
    from awgbot.__main__ import _part
    assert _part(["x"]) is None, "без аргумента — не часть"
    assert _part(["x", "core"]) == "core"
    assert _part(["x", "agent"]) == "agent" and _part(["x", "bot"]) == "bot"
    assert _part(["x", "что-то"]) is None


@pytest.mark.parametrize("part", ["agent", "bot"])             # core — уже процесс: его старт проверяют тесты core
def test_running_a_part_refuses_with_code_2_and_touches_nothing(tmp_path, part):
    cwd, home = tmp_path / "cwd", tmp_path / "home"
    cwd.mkdir()
    home.mkdir()
    env = {**_without_agent_env(), "PYTHONPATH": str(ROOT), "HOME": str(home), "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, "-m", "awgbot", part], cwd=cwd, env=env,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 2, f"python -m awgbot {part}: код {r.returncode}, ждали 2\n{r.stderr[-2000:]}"
    assert PART_WORD[part] in r.stderr, "отказ называет часть — человек в журнале должен понять, что не запустилось"
    assert len(r.stderr.strip().splitlines()) == 1 and "Traceback" not in r.stderr, r.stderr[-2000:]
    left = sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*") if p.is_file())
    assert left == [], f"отказ части оставил файлы: {left}"


def _without_agent_env() -> dict[str, str]:
    """Окружение теста без переменных юнитов агента и бота: без роли агент, без токена бот отказывают кодом 2."""
    return {k: v for k, v in os.environ.items() if not k.startswith("AWG_AGENT_") and k != "BOT_TOKEN"}


@pytest.mark.parametrize("part,code", [("core", 1), ("agent", 2), ("bot", 2)])
def test_running_a_part_loads_no_install_config(tmp_path, part, code):
    """Поведенчески: после запуска части в процессе нет конфигурации установки и aiogram.
    Агент и бот (без токена) отказывают (код 2); core стартует по-настоящему и здесь не поднимается —
    каталога его сокета нет (код 1), — но к этому моменту он уже загрузил всё своё."""
    script = ("import runpy, sys\n"
              f"sys.argv = ['awgbot', {part!r}]\n"
              "try:\n    runpy.run_module('awgbot', run_name='__main__')\n"
              "except SystemExit as e:\n    code = e.code\n"
              "print(code, sorted(m for m in sys.modules if m.startswith(('awgbot.common.config', "
              "'awgbot.common.settings', 'aiogram'))))\n")
    r = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, timeout=60,
                       env={**_without_agent_env(), "PYTHONDONTWRITEBYTECODE": "1",
                            "AWG_CORE_STATE": str(tmp_path / "state"), "AWG_CORE_ROLE": "server",
                            "AWG_CORE_SOCK": str(tmp_path / "нет-такого" / "core.sock")})
    assert r.stdout.strip() == f"{code} []", f"python -m awgbot {part}: {r.stdout.strip()!r}\n{r.stderr[-2000:]}"


@pytest.mark.parametrize("part", ["core", "agent", "bot"])
def test_a_part_refuses_cleanly_even_with_a_broken_environment(tmp_path, part):
    """Негодный ADMIN_ID и несуществующий каталог конфигурации запуск части не читает —
    код 2 и одна строка, без трассы."""
    env = {**_without_agent_env(), "PYTHONPATH": str(ROOT), "HOME": str(tmp_path), "PYTHONDONTWRITEBYTECODE": "1",
           "ADMIN_ID": "x", "AWG_BOT_CONF_DIR": str(tmp_path / "нет-такого"),
           "AWG_CORE_AGENT_UID": "x"}                        # core читает только своё окружение: негодное — тоже код 2
    r = subprocess.run([sys.executable, "-m", "awgbot", part], cwd=tmp_path, env=env,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 2, f"код {r.returncode}, ждали 2\n{r.stderr[-2000:]}"
    assert "Traceback" not in r.stderr, f"отказ части с трассой:\n{r.stderr[-2000:]}"
    assert PART_WORD.get(part, part) in r.stderr
    assert not (tmp_path / "нет-такого").exists(), "запуск части создал каталог конфигурации"
