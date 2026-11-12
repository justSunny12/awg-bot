"""Unit: чистые помощники пары и кворума в `common` и ключи каналов резерва в ядре агента.

Правила кворума, доли Шамира, блок зондов, машина живости линка, разброс сроков,
приглашение в пару и словарь каналов пары и гостевого канала нужны обеим ролям
и модулям агента, которым прежний слой недоступен: они живут в `common` (только
стандартная библиотека), а главный ключ переезда с ящиками и ключи подписи
каналов (PyNaCl) — в ядре агента. Сторожа:

- новые модули не тянут прежний слой ни прямым импортом, ни через соседа
  (импортом в чистом процессе); модули `common` не тянут и PyNaCl;
- прежний путь отдаёт ТЕ ЖЕ объекты, что новый, — по каждому имени нового
  модуля (кроме названной обёртки с прежней подписью);
- то, что тесты подменяют на прежнем модуле, работает, как прежде: нарезка
  частей читает потолки прежнего модуля, разброс сроков зовёт тот же модуль
  `random`, порт и разброс кворума на прежнем модуле — его собственные имена;
- срок паузы кворума считает по часам вызывающего, а вызывающие передают
  прежние часы.

Цена ошибки: модуль `common`, потянувший `util`, затащит прежний слой в процесс
бота и в модули агента; копия вместо реэкспорта даёт две истины словаря канала
пары, расходящиеся с первой правкой; подмена потолка или разброса, молча
переставшая доходить до кода, оставляет тест зелёным без проверки.
"""
from __future__ import annotations

import ast
import importlib
import json
import random
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from tests.archkit import PKG, ROOT, imports, module_name

pytestmark = pytest.mark.unit

COMMON_FILES = sorted((PKG / "common" / "quorum").glob("*.py")) + [
    PKG / "common" / f"{n}.py" for n in ("backoff", "shamir", "probenet", "livestep", "pairtoken", "pairproto")]
KERNEL_FILES = [PKG / "agent" / "kernel" / f"{n}.py" for n in ("rsvkeys", "chankeys")]
NEW_FILES = COMMON_FILES + KERNEL_FILES
LEGACY = ("awgbot.util", "awgbot.infra", "awgbot.domain", "awgbot.runtime", "awgbot.bot")

# прежний путь → новый: прежний отдаёт каждое имя нового модуля
PAIRS = {
    "awgbot.util.backoff": "awgbot.common.backoff",
    "awgbot.util.shamir": "awgbot.common.shamir",
    "awgbot.util.probenet": "awgbot.common.probenet",
    "awgbot.util.livestep": "awgbot.common.livestep",
    "awgbot.util.pairtoken": "awgbot.common.pairtoken",
    "awgbot.util.pairproto": "awgbot.common.pairproto",
    "awgbot.util.quorum": "awgbot.common.quorum",
    "awgbot.util.quorum.candidate": "awgbot.common.quorum.candidate",
    "awgbot.util.quorum.leader": "awgbot.common.quorum.leader",
    "awgbot.util.quorum.members": "awgbot.common.quorum.members",
    "awgbot.util.quorum.probe": "awgbot.common.quorum.probe",
    "awgbot.util.quorum.timing": "awgbot.common.quorum.timing",
    "awgbot.util.quorum.voter": "awgbot.common.quorum.voter",
    "awgbot.util.rsvkeys": "awgbot.agent.kernel.rsvkeys",
}
# ключи каналов собраны в одном модуле ядра из двух прежних: пары — поимённо
NAMED = {
    ("awgbot.util.bundlecrypt", "awgbot.agent.kernel.chankeys"): ("derive_key", "_PERSON"),
    ("awgbot.util.pairproto", "awgbot.agent.kernel.chankeys"): ("pair_key", "guest_key", "_PAIR_TAG", "_GUEST_TAG"),
    ("awgbot.util.gwlink", "awgbot.common.gwlink"): ("ProtocolError",),
}
# прежняя подпись — обёрткой на прежнем месте (часы в common — параметром)
WRAPPED = {("awgbot.util.quorum.voter", "pause_seconds")}


def _file_of(mod: str) -> Path:
    base = ROOT.joinpath(*mod.split("."))
    return base / "__init__.py" if base.is_dir() else base.with_suffix(".py")


def _defined(mod: str) -> list[str]:
    """Имена, которые модуль определяет сам: функции, классы, присваивания верхнего уровня."""
    tree = ast.parse(_file_of(mod).read_text(encoding="utf-8"))
    out: list[str] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.append(node.name)
        elif isinstance(node, ast.Assign):
            out += [t.id for t in node.targets if isinstance(t, ast.Name) and t.id != "__all__"]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            out.append(node.target.id)
    return out


def _pairs_by_name() -> list[tuple[str, str, str]]:
    out = [(old, new, name) for old, new in PAIRS.items() for name in _defined(new) if (old, name) not in WRAPPED]
    out += [(old, new, name) for (old, new), names in NAMED.items() for name in names]
    return out


# ── направление ─────────────────────────────────────────────────────────────

def test_the_new_modules_are_where_the_guard_looks():
    """Сторож сторожа: перечень файлов полон, все пары указывают на файлы."""
    assert len(COMMON_FILES) == 13 and all(p.is_file() for p in NEW_FILES), NEW_FILES
    assert all(_file_of(new).is_file() and _file_of(old).is_file()
               for old, new in [*PAIRS.items(), *NAMED])


@pytest.mark.parametrize("path", NEW_FILES, ids=lambda p: p.relative_to(PKG).as_posix())
def test_a_new_module_imports_nothing_of_the_legacy_layer(path):
    bad = [f"{path.relative_to(ROOT)}:{imp.line} → {imp.target}" for imp in imports(path)
           if imp.target == "awgbot" or imp.target in LEGACY or imp.target.startswith(tuple(p + "." for p in LEGACY))]
    assert not bad, "помощник пары или кворума тянет прежний слой:\n" + "\n".join(bad)


def _loaded_after_import(mods: list[str]) -> list[str]:
    code = ("import json, sys\n" + "".join(f"import {m}\n" for m in mods)
            + "print(json.dumps(sorted(sys.modules)))\n")
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout)


def _legacy(loaded: list[str]) -> list[str]:
    return [m for m in loaded if m in LEGACY or m.startswith(tuple(p + "." for p in LEGACY))]


def test_importing_the_common_helpers_loads_no_legacy_layer_and_no_crypto_library():
    mods = [module_name(p) for p in COMMON_FILES]
    loaded = _loaded_after_import(mods)
    assert not _legacy(loaded), f"импорт помощников в common затянул прежний слой: {_legacy(loaded)}"
    third = [m for m in loaded if m.split(".")[0] in ("nacl", "aiogram", "yaml", "ruamel")]
    assert not third, f"импорт помощников в common затянул сторонний пакет: {third}"
    assert set(mods) <= set(loaded)


def test_importing_the_reserve_keys_from_the_agent_kernel_loads_no_legacy_layer():
    loaded = _loaded_after_import([module_name(p) for p in KERNEL_FILES])
    assert not _legacy(loaded), f"ключи резерва в ядре агента затянули прежний слой: {_legacy(loaded)}"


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
    assert set(by_new) == set(PAIRS.values()) | {new for _old, new in NAMED} and min(by_new.values()) >= 1, by_new


def test_the_old_modules_are_modules_of_their_own_not_aliases():
    """Подмена на прежнем модуле ложится на его имя, а не на новый модуль: прежние пути —
    отдельные модули, а не тот же объект под вторым именем."""
    for old, new in PAIRS.items():
        assert importlib.import_module(old) is not importlib.import_module(new), old


def test_the_unknown_kind_is_still_a_protocol_error_of_the_envelope():
    """Незнакомый вид — подвид отказа конверта: обработчики канала ловят `gwlink.ProtocolError`."""
    from awgbot.common import pairproto
    from awgbot.util import gwlink
    assert issubclass(pairproto.UnknownKind, gwlink.ProtocolError)
    assert pairproto.ProtocolError is gwlink.ProtocolError
    with pytest.raises(gwlink.ProtocolError):
        pairproto.check(pairproto.PAIR_PROTO, "ping", {}, pairproto.INVITER)


# ── подменяемое — на прежнем модуле ─────────────────────────────────────────

def test_the_chunking_lives_on_the_old_module_and_reads_its_ceilings():
    """Тесты подменяют `MAX_BLOB`/`MAX_CHUNKS` на `util.pairproto`: нарезка определена там и
    читает их из глобалов прежнего модуля, в common её нет."""
    from awgbot.common import pairproto as new
    from awgbot.util import pairproto as old
    assert "chunks" in _defined("awgbot.util.pairproto") and "chunks" not in vars(new)
    assert old.chunks.__globals__ is vars(old)
    assert {"MAX_BLOB", "MAX_CHUNKS"} <= set(old.chunks.__code__.co_names)


def test_no_function_of_the_common_dictionary_reads_the_ceilings_at_call_time():
    """Потолки частей в common читает только словарь при импорте; функция, читающая их при
    вызове, разошлась бы с подменой на прежнем модуле."""
    from awgbot.common import pairproto as new
    readers = [n for n, f in vars(new).items()
               if callable(f) and getattr(f, "__module__", "") == new.__name__ and hasattr(f, "__code__")
               and {"MAX_BLOB", "MAX_CHUNKS"} & set(f.__code__.co_names)]
    assert not readers, readers


def test_a_substituted_ceiling_on_the_old_module_reaches_the_chunking(monkeypatch):
    from awgbot.util import gwlink, pairproto
    monkeypatch.setattr(pairproto, "MAX_BLOB", 4)
    assert pairproto.chunks("0123456789") == ["0123", "4567", "89"]
    monkeypatch.setattr(pairproto, "MAX_CHUNKS", 2)
    with pytest.raises(gwlink.ProtocolError):
        pairproto.chunks("0123456789")


def test_a_substituted_uniform_through_the_old_backoff_reaches_the_new_jitter(monkeypatch):
    """`backoff.random` прежнего модуля — сам модуль `random`: подмена его `uniform` видна
    разбросу на новом месте и кворуму (тот же `jitter`)."""
    from awgbot.common import backoff as new
    from awgbot.common.quorum import timing
    from awgbot.util import backoff as old
    assert old.random is random and new.random is random
    monkeypatch.setattr(old.random, "uniform", lambda a, b: 1.25)
    assert new.jitter(10) == 12.5 and timing.jitter(10) == 12.5 and new.backoff_delay((4, 8), 5) == 10.0


def test_the_quorum_port_and_jitter_substituted_on_the_old_module_stay_its_own(monkeypatch):
    """Порт зондов и разброс кворума подменяют на `util.quorum.timing`: имена — его
    собственные (вызывающие читают их по нему), правила в common подменой не задеваются."""
    from awgbot.common.quorum import timing as new
    from awgbot.util.quorum import timing as old
    monkeypatch.setattr(old, "DEFAULT_PORT", 8790)
    monkeypatch.setattr(old, "jitter", lambda base, frac=0.4, rnd=None: 0.0)
    from awgbot.util.quorum.timing import DEFAULT_PORT
    assert DEFAULT_PORT == 8790 and new.DEFAULT_PORT == 8789 and new.Timing().port == 8789
    assert new.jitter(10, rnd=lambda: 0.5) == 10.0


# ── срок паузы — по часам вызывающего ───────────────────────────────────────

_TZ = timezone(timedelta(hours=3))
_NOW = datetime(2026, 11, 12, 10, 0, tzinfo=_TZ)


class _Clock:
    """Часы с прежними именами; запоминают, что у них спросили и в каком порядке."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def now(self) -> datetime:
        self.asked.append("now")
        return _NOW

    def parse_iso(self, s: str) -> datetime:
        self.asked.append("parse_iso")
        return datetime.fromisoformat(s)

    def elapsed(self, since: datetime, until: datetime | None = None) -> float:
        self.asked.append("elapsed")
        return (until if until is not None else _NOW).timestamp() - since.timestamp()


def test_the_pause_with_a_duration_does_not_ask_the_clock():
    from awgbot.common.quorum.voter import pause_seconds
    c = _Clock()
    assert pause_seconds({"dur": 200, "until": "мусор"}, c) == 200.0 and c.asked == []


def test_the_pause_without_a_duration_counts_by_the_callers_clock():
    from awgbot.common.quorum.voter import pause_seconds
    c = _Clock()
    until = (_NOW + timedelta(seconds=90)).isoformat()
    assert pause_seconds({"until": until}, c) == 90.0
    assert c.asked == ["now", "parse_iso", "elapsed"], "порядок вопросов к часам — как в прежнем теле"
    assert pause_seconds({"until": (_NOW - timedelta(seconds=5)).isoformat()}, _Clock()) == 0.0
    assert pause_seconds({"until": "мусор", "dur": True}, _Clock()) == 0.0
    assert pause_seconds({}, _Clock()) == 0.0


def test_the_old_one_argument_pause_passes_the_prior_clock(monkeypatch):
    from awgbot.common.quorum import voter as new
    from awgbot.util import timeutil
    from awgbot.util.quorum import voter as old
    seen: list[object] = []
    monkeypatch.setattr(new, "pause_seconds", lambda body, clock: seen.append(clock) or 7.0)
    assert old.pause_seconds({"until": "x"}) == 7.0 and seen == [timeutil]
    assert all(callable(getattr(timeutil, n)) for n in ("now", "parse_iso", "elapsed"))


@pytest.mark.parametrize("rel", ["awgbot/domain/services/reserve/quorum/inbound.py",
                                 "awgbot/domain/gateway/reserve/quorum.py"])
def test_the_callers_pass_the_prior_clock(rel):
    """Вызывающие срока паузы (сервер и шлюз) передают часы `timeutil` — те, что тело
    звало до переезда."""
    calls = [n for n in ast.walk(ast.parse((ROOT / rel).read_text(encoding="utf-8")))
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "pause_seconds"]
    assert calls and all(len(c.args) == 2 and isinstance(c.args[1], ast.Name) and c.args[1].id == "timeutil"
                         for c in calls), rel
