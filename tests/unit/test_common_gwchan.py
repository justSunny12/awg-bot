"""Unit: общие форматы канала (`common/gwchan`) и помощники канала в `common` и ядре агента.

Форматы канала читают обе стороны и бот, поэтому они живут там, куда новым
частям можно: `common` (только `common` и стандартная библиотека) и ядро
агента (`joinsas` — PyNaCl). Сторожа:

- новые модули не тянут прежний слой (`util`, `infra`, `domain`, `runtime`,
  `bot`) ни прямым импортом, ни через соседа: импортом в чистом процессе
  смотрим, что оказалось в `sys.modules`; модули `common` не тянут и PyNaCl;
- прежний путь отдаёт ТЕ ЖЕ объекты, что новый, — по каждому имени нового
  модуля: вызывающие прежнего процесса и тесты, импортирующие прежнее имя,
  получают ровно перенесённый код;
- то, что тесты подменяют на прежнем модуле, на нём и определено, а в новом
  модуле его нет: иначе подмена на прежнем пути не дошла бы до кода, который
  читает имя из глобалов нового модуля, и тест молча перестал бы проверять своё.

Цена ошибки: модуль `common`, потянувший `util` или `infra`, затащит прежний
слой в процесс бота и в договоры агента; копия вместо реэкспорта даёт две
истины формы канала, расходящиеся с первой правкой.
"""
from __future__ import annotations

import ast
import importlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests.archkit import PKG, ROOT, imports, module_name

pytestmark = pytest.mark.unit

GWCHAN = PKG / "common" / "gwchan"
HELPERS = [PKG / "common" / f"{n}.py" for n in ("gwlink", "nets", "tokenwire", "listlink")]
KERNEL = [PKG / "agent" / "kernel" / "joinsas.py"]
COMMON_FILES = sorted(GWCHAN.rglob("*.py")) + HELPERS
NEW_FILES = COMMON_FILES + KERNEL
LEGACY = ("awgbot.util", "awgbot.infra", "awgbot.domain", "awgbot.runtime", "awgbot.bot")

# прежний путь → новый
PAIRS = {
    "awgbot.domain.gwcfg": "awgbot.common.gwchan.gwcfg",
    "awgbot.domain.gwcfg.doc": "awgbot.common.gwchan.gwcfg.doc",
    "awgbot.domain.gwcfg.check": "awgbot.common.gwchan.gwcfg.check",
    "awgbot.domain.gwcfg.prints": "awgbot.common.gwchan.gwcfg.prints",
    "awgbot.domain.gwsnapshot": "awgbot.common.gwchan.gwsnapshot",
    "awgbot.domain.gwkeep": "awgbot.common.gwchan.gwkeep",
    "awgbot.domain.gwownlists": "awgbot.common.gwchan.gwownlists",
    "awgbot.domain.gwservices": "awgbot.common.gwchan.gwservices",
    "awgbot.domain.gwchecks": "awgbot.common.gwchan.gwchecks",
    "awgbot.domain.channelstate": "awgbot.common.gwchan.channelstate",
    "awgbot.util.gwlink": "awgbot.common.gwlink",
    "awgbot.util.nets": "awgbot.common.nets",
    "awgbot.util.tokenwire": "awgbot.common.tokenwire",
    "awgbot.util.listlink": "awgbot.common.listlink",
    "awgbot.util.joinsas": "awgbot.agent.kernel.joinsas",
}

# Имена, которые тесты подменяют на прежнем модуле, и код, который их читает:
# всё это определено на прежнем модуле и в новом отсутствует.
STAY = {
    "awgbot.domain.gwsnapshot": ("boot_id", "collect", "link_contract"),
    "awgbot.domain.gwservices": ("render_dnsmasq",),
    "awgbot.util.gwlink": ("pack", "unpack", "new_nonce", "CHUNK", "time", "channel_key", "channel_port"),
    "awgbot.util.nets": ("getaddrinfo_timed", "resolve4", "_resolve_pool", "RESOLVE_TIMEOUT"),
}


def _file_of(mod: str) -> Path:
    base = ROOT.joinpath(*mod.split("."))
    return base / "__init__.py" if base.is_dir() else base.with_suffix(".py")


def _defined(mod: str) -> list[str]:
    """Имена, которые модуль определяет сам: функции, классы, присваивания верхнего
    уровня; у пакета — его `__all__` (он только собирает имена частей)."""
    tree = ast.parse(_file_of(mod).read_text(encoding="utf-8"))
    out: list[str] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.append(node.name)
        elif isinstance(node, ast.Assign):
            out += [t.id for t in node.targets if isinstance(t, ast.Name) and t.id != "__all__"]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            out.append(node.target.id)
    if not out:
        out = list(importlib.import_module(mod).__all__)
    return out


def _pairs_by_name() -> list[tuple[str, str, str]]:
    return [(old, new, name) for old, new in PAIRS.items() for name in _defined(new)]


# ── направление ─────────────────────────────────────────────────────────────

def test_the_new_modules_are_where_the_guard_looks():
    """Сторож сторожа: перечень файлов не пуст и все пары указывают на файлы."""
    assert len(COMMON_FILES) >= 13 and all(p.is_file() for p in NEW_FILES), NEW_FILES
    assert all(_file_of(new).is_file() and _file_of(old).is_file() for old, new in PAIRS.items())


@pytest.mark.parametrize("path", NEW_FILES, ids=lambda p: p.relative_to(PKG).as_posix())
def test_a_new_module_imports_nothing_of_the_legacy_layer(path):
    bad = [f"{path.relative_to(ROOT)}:{imp.line} → {imp.target}" for imp in imports(path)
           if imp.target == "awgbot" or imp.target.startswith(tuple(p + "." for p in LEGACY))
           or imp.target in LEGACY]
    assert not bad, "общий формат канала тянет прежний слой:\n" + "\n".join(bad)


def _loaded_after_import(mods: list[str]) -> list[str]:
    code = ("import json, sys\n"
            + "".join(f"import {m}\n" for m in mods)
            + "print(json.dumps(sorted(sys.modules)))\n")
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout)


def test_importing_the_common_formats_loads_no_legacy_layer_and_no_crypto_library():
    mods = [module_name(p) for p in COMMON_FILES]
    loaded = _loaded_after_import(mods)
    legacy = [m for m in loaded if m in LEGACY or m.startswith(tuple(p + "." for p in LEGACY))]
    assert not legacy, f"импорт общих форматов канала затянул прежний слой: {legacy}"
    third = [m for m in loaded if m.split(".")[0] in ("nacl", "aiogram")]
    assert not third, f"импорт общих форматов канала затянул сторонний пакет: {third}"
    assert set(mods) <= set(loaded)


def test_importing_the_join_code_from_the_agent_kernel_loads_no_legacy_layer():
    loaded = _loaded_after_import(["awgbot.agent.kernel.joinsas"])
    legacy = [m for m in loaded if m in LEGACY or m.startswith(tuple(p + "." for p in LEGACY))]
    assert not legacy, f"код сопряжения в ядре агента затянул прежний слой: {legacy}"


# ── прежний путь — те же объекты ────────────────────────────────────────────

@pytest.mark.parametrize("old, new, name", _pairs_by_name(), ids=lambda v: v.rsplit(".", 1)[-1])
def test_the_old_path_gives_the_very_object_of_the_new_one(old, new, name):
    got_old = getattr(importlib.import_module(old), name, KeyError)
    got_new = getattr(importlib.import_module(new), name)
    assert got_old is got_new, f"{old}.{name} — не тот же объект, что {new}.{name}"


def test_the_pairs_cover_every_name_of_every_new_module():
    """Сторож сторожа: перечень имён снимается с самих файлов и не пуст ни у одной пары."""
    by_new: dict[str, int] = {}
    for _old, new, _name in _pairs_by_name():
        by_new[new] = by_new.get(new, 0) + 1
    assert set(by_new) == set(PAIRS.values()) and min(by_new.values()) >= 1, by_new


def test_the_old_star_export_of_nets_is_kept():
    """Прежний `util/nets` выдавал звёздочкой только `overlap` — так и осталось."""
    assert importlib.import_module("awgbot.util.nets").__all__ == ["overlap"]


# ── подменяемое — на прежнем модуле ─────────────────────────────────────────

@pytest.mark.parametrize("old, name", [(o, n) for o, names in STAY.items() for n in names],
                         ids=lambda v: v.rsplit(".", 1)[-1])
def test_what_tests_substitute_lives_on_the_old_module_only(old, name):
    """По исходникам, а не по живым объектам: подставной слой тестов (сторож сети)
    сам подменяет часть этих имён на время каждого теста."""
    imported = {(a.asname or a.name).split(".")[0]
                for n in ast.parse(_file_of(old).read_text(encoding="utf-8")).body
                if isinstance(n, ast.Import) for a in n.names}
    assert name in set(_defined(old)) | imported, f"{old}.{name} не определено на прежнем модуле"
    assert name not in vars(importlib.import_module(PAIRS[old])), (
        f"{PAIRS[old]}.{name} появилось в новом модуле: подмена на {old} до него не дойдёт")


def test_a_substituted_resolver_reaches_resolve4(monkeypatch):
    """Подмена вызова разрешения на прежнем модуле доходит до resolve4: оба на нём."""
    from awgbot.util import nets
    monkeypatch.setattr(nets, "getaddrinfo_timed",
                        lambda host, **kw: [(2, 1, 6, "", ("2001:db8::1", 0)), (2, 1, 6, "", ("192.0.2.7", 0))])
    assert nets.resolve4("gw.example.org") == "192.0.2.7"


def test_a_substituted_boot_id_reaches_the_snapshot_collector():
    """`collect` зовёт `boot_id` по глобалу прежнего модуля — подмена там видна сборщику."""
    from awgbot.domain import gwsnapshot
    assert "boot_id" in gwsnapshot.collect.__code__.co_names
    assert gwsnapshot.collect.__globals__ is vars(gwsnapshot)
