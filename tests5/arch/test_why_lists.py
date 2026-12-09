"""Сторож перечней причин отказов — в обе стороны.

Провод, ядро агента и клиент соединения бота: каждая причина-слово, которую поднимают `awgbot/proto/**`,
`awgbot/agent/kernel/**` и `awgbot/bot/agent.py`
(`ApiError`/`RemoteError(вид, {…why…})`, пара исхода `(вид, {…why…})`, `invalid(путь, слово)`), — из таблицы
`proto/errors.WIRE_WHY` своего вида (вид не литералом — из таблицы хоть какого вида); каждое слово таблицы
кто-то поднимает. Читатели, решающие по слову (повтор, «исход не узнан», реакция бота), сравнивают его
только со словами таблицы или перечней службы хоста.

Бот как исполнитель порта интерфейса: каждая причина, которую поднимает `awgbot/bot/**`, — слово провода или
таблицы `bot/api.WHY` своего вида; каждое слово `bot/api.WHY` кто-то поднимает.

Служба хоста: каждое слово перечней отказов `core/model.py` названо хотя бы одной операцией договора
(`core/*/api.py`, докстрока метода) формой `` `вид{why: слово}` `` и поднимается в коде службы хоста — местом
подъёма своего вида (`whylists.host_raised`: данные отказа, шаг `exit_failed` и подобные, коды проверки
подписи); слово в argv программы или ключ словаря подъёмом не считаются. Каждое названное слово — из перечня
своего вида или слово провода того же вида. Что операция назвала все свои коды, статически не доказывается:
это проверяет по факту стенд вызова (`tests5/kit/core/client.py`) на каждом отказе, до которого дошли тесты.

Цена ошибки: опечатка или переименование слова у производителя молча меняют поведение читателя (повтор
вместо «исход не узнан»), а мёртвое слово перечня обещает клиенту отказ, которого не бывает.
"""
from __future__ import annotations

from pathlib import Path
from typing import get_args

import pytest

from awgbot.agent.kernel.host import errors as host_errors
from awgbot.bot import api as bot_api
from awgbot.core import model as core_model
from awgbot.core import verify
from awgbot.proto.errors import WIRE_WHY
from tests5.kit.arch import PKG, ROOT
from tests5.kit.arch import whylists as W

HOST_LISTS = {
    "busy": core_model.BusyWhy, "unavailable": core_model.UnavailableWhy, "failed": core_model.FailedWhy,
    "invalid": core_model.InvalidWhy, "denied": core_model.DeniedWhy, "limit": core_model.LimitWhy,
    "timeout": core_model.TimeoutWhy,
}
# читатели, решающие по слову причины отказа соседа
READERS = ("proto/transport/patient.py", "agent/kernel/host/errors.py", "bot/errors.py", "bot/events/loop.py")


def _files(*bases: str) -> list[Path]:
    return [p for b in bases for p in (sorted((PKG / b).rglob("*.py")) if (PKG / b).is_dir() else [PKG / b])
            if "__pycache__" not in p.parts]


def _found(*bases: str) -> list[tuple[str | None, str, str]]:
    return [(k, w, f"{p.relative_to(ROOT).as_posix()}:{n}") for p in _files(*bases)
            for k, w, n in W.raised(p.read_text(encoding="utf-8"))]


def _wire_found() -> list[tuple[str | None, str, str]]:
    return _found("proto", "agent/kernel", "bot/agent.py")


def _lists() -> dict[str, frozenset[str]]:
    return {k: frozenset(get_args(v)) for k, v in HOST_LISTS.items()}


def _allowed() -> dict[str, frozenset[str]]:
    """Допустимые слова по виду в докстроках: перечень службы хоста, слова провода и исход исполнения."""
    lists = _lists()
    out = {k: lists.get(k, frozenset()) | WIRE_WHY.get(k, frozenset()) for k in {*lists, *WIRE_WHY}}
    out["refused"] = frozenset(get_args(core_model.Why))
    return out


def _said() -> list[tuple[str, str, str]]:
    return [x for p in sorted((PKG / "core").glob("*/api.py")) for x in W.named(p.read_text(encoding="utf-8"))]


def _core_raised() -> set[tuple[str | None, str]]:
    """Места подъёма службы хоста; коды проверки подписи `_denied(e.why)` пересылает переменной — их перечень
    `core/verify.RefusedWhy`."""
    up = {x for p in _files("core") if p.name not in ("api.py", "model.py")
          for x in W.host_raised(p.read_text(encoding="utf-8"))}
    return up | {("denied", w) for w in get_args(verify.RefusedWhy)}


# ── провод ─────────────────────────────────────────────────────────────────
def test_every_wire_word_is_in_the_table_and_every_table_word_is_raised():
    bad = W.wire_gaps(_wire_found(), WIRE_WHY)
    assert not bad, "перечень причин провода и места подъёма разошлись:\n" + "\n".join(bad)


def test_the_wire_scan_sees_the_known_producers():
    """Сторож не пуст: разбор видит и кадр, и кодек, и ядро агента."""
    found = {(k, w) for k, w, _ in _wire_found()}
    assert {("frame", "meta"), ("invalid", "not_listed"), ("busy", "db"), ("failed", "interrupted"),
            ("unavailable", "absent"), ("internal", "idem_outcome")} <= found, sorted(found)


def test_the_retry_words_of_the_host_client_are_wire_words():
    later = host_errors._LATER | host_errors._UNSURE
    assert later <= WIRE_WHY["unavailable"], sorted(later - WIRE_WHY["unavailable"])


@pytest.mark.parametrize("rel", READERS)
def test_readers_compare_the_reason_only_with_listed_words(rel):
    words = W.compared((PKG / rel).read_text(encoding="utf-8"))
    assert words, f"{rel}: читатель причины не найден — сторож смотрит не туда"
    known = frozenset().union(*WIRE_WHY.values(), *_lists().values())
    assert words <= known, f"{rel}: слова вне перечней: {sorted(words - known)}"


@pytest.mark.parametrize("src, gap", [
    ('raise ApiError("busy", {"why": "zz"})', "busy{why: zz}"),
    ('raise RemoteError("unavailable", {"op": x, "why": "zz"}, via=v)', "unavailable{why: zz}"),
    ('raise invalid(path, "zz")', "invalid{why: zz}"),
    ('ZZ = "zz"\nkept = Outcome(error=("failed", {"why": ZZ}))', "failed{why: zz}"),
    ('def f(n):\n    raise RemoteError(n, {"why": "zz"}, via=v)', "?{why: zz}"),
    ('def f():\n    d = {"why": "zz"}\n    raise ApiError("busy", d)', "?{why: zz}"),
    ('raise ApiError("limit", {"why": "meta", "max": 1})', "limit{why: meta}"),
])
def test_the_wire_guard_catches_a_word_outside_the_table(src, gap):
    """Подложенный случай: новое слово (или слово чужого вида) у производителя — красный."""
    found = [(k, w, "x") for k, w, _ in W.raised(src + "\n")]
    assert any(gap in g for g in W.wire_gaps(found, WIRE_WHY)), (src, W.wire_gaps(found, WIRE_WHY))


def test_the_wire_guard_catches_a_table_word_nobody_raises():
    table = {**WIRE_WHY, "busy": WIRE_WHY["busy"] | {"zz"}}
    assert "WIRE_WHY['busy']: zz — никто не поднимает" in W.wire_gaps(_wire_found(), table)


def test_the_wire_guard_spares_module_tables_and_listed_words():
    src = ('SAMPLES = {"x": {"why": "reason_code"}}\n'
           'raise ApiError("frame", {"why": "meta"})\nraise invalid(path, "type", "str")\n')
    found = [(k, w, "x") for k, w, _ in W.raised(src)]
    assert found == [("frame", "meta", "x"), ("invalid", "type", "x")], found
    assert [g for g in W.wire_gaps(found, WIRE_WHY) if "слова нет" in g] == []


def test_a_reader_comparison_with_an_unlisted_word_is_seen():
    src = ('LATER = frozenset({"absent", "zz"})\nif e.data.get("why") == "yy" or r.why in LATER:\n    pass\n'
           'if str(e.data.get("why", "")) in {"xx"}:\n    pass\n')
    assert W.compared(src) == {"absent", "zz", "yy", "xx"}


# ── служба хоста ───────────────────────────────────────────────────────────
def test_every_host_code_is_named_by_a_contract_and_raised_in_code_and_every_named_code_is_listed():
    lists, said = _lists(), _said()
    bad = W.host_gaps(lists, _allowed(), said, _core_raised())
    assert not bad, "перечни службы хоста и договоры разошлись:\n" + "\n".join(bad)


def test_the_contract_scan_sees_the_named_forms():
    said = {(k, w) for k, w, _ in _said()}
    assert {("failed", "read"), ("invalid", "in_use"), ("timeout", "unit"), ("denied", "older")} <= said, said


def test_a_dead_code_in_a_list_is_caught():
    lists = {**_lists(), "failed": _lists()["failed"] | {"link_del"}}
    bad = W.host_gaps(lists, _allowed(), _said(), _core_raised())
    assert "failed: link_del — ни одна операция договора не называет `failed{why: link_del}`" in bad
    assert "failed: link_del — в коде службы хоста не поднимается" in bad


def test_a_code_the_contract_no_longer_names_is_caught():
    said = [x for x in _said() if x[:2] != ("invalid", "in_use")]
    assert "invalid: in_use — ни одна операция договора не называет `invalid{why: in_use}`" in \
        W.host_gaps(_lists(), _allowed(), said, _core_raised())


def test_a_misspelt_named_code_is_caught():
    src = 'class Api:\n    def read(self):\n        """Не прочитан — `failed{why: raed}`."""\n'
    said = W.named(src)
    assert said == [("failed", "raed", "Api.read")], said
    assert any("`failed{why: raed}`" in g for g in W.host_gaps(_lists(), _allowed(), said, _core_raised()))


def test_the_form_parser_reads_alternatives_and_other_keys():
    src = ('class Api:\n    def put(self):\n        """`failed{why: enable | restart}`, '
           '`invalid{path: table, why: range}`, `failed{why: timeout, program: ip}`, `invalid`."""\n')
    assert [(k, w) for k, w, _ in W.named(src)] == [("failed", "enable"), ("failed", "restart"),
                                                     ("invalid", "range"), ("failed", "timeout")]


def test_host_raises_are_raise_sites_not_any_string():
    src = ('def f(done, unit):\n    """`failed{why: zz}`"""\n    run(["systemctl", "show", unit])\n'
           '    keys = {"text": 1}\n    raise exit_failed("nft", done, "load")\n'
           'def g(done):\n    raise exit_failed("ip", done)\n'
           'def h(self, unit):\n    self._systemctl("enable", unit)\n'
           'def k(sig):\n    raise _restore_denied("update", "busy")\n')
    assert W.host_raised(src) == {("failed", "load"), ("failed", "exit"), ("failed", "enable"), (None, "update")}


def test_a_listed_word_seen_only_in_argv_is_caught():
    """Слово перечня, которое в коде есть только элементом argv или ключом словаря, — не поднимается."""
    lists = {**_lists(), "failed": _lists()["failed"] | {"show"}}
    said = [*_said(), ("failed", "show", "Api.x")]
    assert "failed: show — в коде службы хоста не поднимается" in W.host_gaps(lists, _allowed(), said, _core_raised())


# ── бот ────────────────────────────────────────────────────────────────────
def _bot_gaps(found: list[tuple[str | None, str, str]], table) -> list[str]:
    allowed = {k: WIRE_WHY.get(k, frozenset()) | table.get(k, frozenset()) for k in {*WIRE_WHY, *table}}
    union = frozenset().union(*allowed.values())
    out = [f"{place}: {kind or '?'}{{why: {word}}} — слова нет ни в WIRE_WHY, ни в bot/api.WHY"
           for kind, word, place in found if word not in (union if kind is None else allowed.get(kind, ()))]
    seen = {(k, w) for k, w, _ in found}
    out += [f"bot/api.WHY[{kind!r}]: {word} — никто не поднимает" for kind, words in sorted(table.items())
            for word in sorted(words) if (kind, word) not in seen and (None, word) not in seen]
    return out


def test_every_bot_word_is_listed_and_every_listed_bot_word_is_raised():
    bad = _bot_gaps(_found("bot"), bot_api.WHY)
    assert not bad, "причины бота и перечни разошлись:\n" + "\n".join(bad)


def test_the_bot_scan_sees_its_own_words():
    found = {(k, w) for k, w, _ in _found("bot")}
    assert {("unavailable", "unnamed"), ("limit", "size"), ("unavailable", "closing")} <= found, sorted(found)


def test_a_bot_word_outside_the_lists_is_caught():
    found = [*_found("bot"), ("limit", "sz", "x")]
    assert "x: limit{why: sz} — слова нет ни в WIRE_WHY, ни в bot/api.WHY" in _bot_gaps(found, bot_api.WHY)
    table = {**bot_api.WHY, "limit": bot_api.WHY["limit"] | {"zz"}}
    assert "bot/api.WHY['limit']: zz — никто не поднимает" in _bot_gaps(_found("bot"), table)
