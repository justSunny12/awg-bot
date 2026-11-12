"""Сторож размера: файл пакета awgbot не длиннее 500 строк.

Порог — сигнал, что у файла больше одной ответственности и его пора делить на
модули пакета. Что длиннее сегодня, записано в tests/fixtures/arch_size_legacy.txt
(«путь число_строк»); список только убывает: записанный файл не растёт больше
своего числа, а поделённый (≤ 500) или исчезнувший — уходит из списка. Длина
списка — потолок `CEILING`, ровно; в список попадает только файл, который был
на начало переезда (tests/fixtures/arch_modules_at_start.txt): новые части и
любой новый модуль прежних — никогда.

Цена ошибки: без порога переезд по модулям снова копит файлы на тысячи строк,
где ресурс одного модуля пишут три соседа и никакой сторож владения этого уже
не различит; запись в списке без проверки роста превращается в разрешение.
"""
from __future__ import annotations

import pytest

from tests.archkit import PKG, ROOT, module_name, pin_problem, start_modules

pytestmark = pytest.mark.unit

LIMIT = 500
LEGACY = ROOT / "tests" / "fixtures" / "arch_size_legacy.txt"
# Строк в списке размера ровно столько. Число только уменьшается: поделил файл —
# убери строку и уменьши потолок.
CEILING = 1
# Снимок списка на начало ветки: путь — только из него, число — не больше записанного там.
START = ROOT / "tests" / "fixtures" / "arch_size_legacy_start.txt"
START_PIN = ("78f0469aa56b7abbb281f613dc56ab7666dcc2dfb3feae81919ec0587b86d3e3", 1)
# Файл списка, переехавший телом как есть: новый путь → (путь из снимка, строк по приезде — прежние плюс
# заглушки имён соседей). Перечень закрыт: новый длинный файл сюда не вписывается, число — только вниз.
MOVED_AS_IS: dict[str, tuple[str, int]] = {
    "awgbot/agent/reserve/quorum/candidate.py": ("awgbot/domain/services/reserve/quorum/candidate.py", 542),
}
# Модуль, который целиком выведен из файла данных: порог к нему не относится — ответственность у него одна
# по построению, а равенство файла выводу генератора сверяет свой сторож (он назван рядом с путём). Перечень
# закрыт: написанный руками файл сюда не вписывается.
GENERATED: dict[str, str] = {
    "awgbot/proto/events.py": "tests/unit/test_events_catalog.py — вывод tests/eventsgen.py из events.toml",
}
# пути от корня репозитория: каталог — всё внутри, файл — он сам
NEW = ("awgbot/proto/", "awgbot/render/", "awgbot/core/", "awgbot/agent/__init__.py",
       "awgbot/common/log.py", "awgbot/common/timeouts.py")


def _lines(text: str) -> int:
    return len(text.splitlines())


def _sizes() -> dict[str, int]:
    return {str(p.relative_to(ROOT)): _lines(p.read_text(encoding="utf-8"))
            for p in sorted(PKG.rglob("*.py")) if "__pycache__" not in p.parts}


def _legacy(path=LEGACY) -> dict[str, int]:
    out: dict[str, int] = {}
    for ln in path.read_text(encoding="utf-8").splitlines():
        if not ln.strip() or ln.startswith("#"):
            continue
        path, _, n = ln.rpartition(" ")
        assert path and n.isdigit(), f"строка списка размера не по форме «путь число»: {ln!r}"
        assert path not in out, f"повтор в списке размера: {path}"
        out[path] = int(n)
    return out


def _is_new(path: str) -> bool:
    return any(path.startswith(n) if n.endswith("/") else path == n for n in NEW)


def overgrown(sizes: dict[str, int], legacy: dict[str, int]) -> list[str]:
    """Нарушения: длинный файл вне списка и файл, выросший сверх записанного."""
    out = []
    for path, n in sorted(sizes.items()):
        if n <= LIMIT or path in GENERATED:
            continue
        if path not in legacy:
            out.append(f"{path}: {n} строк > {LIMIT} — подели на модули пакета")
        elif n > legacy[path]:
            out.append(f"{path}: {n} строк, записано {legacy[path]} — файл из списка не растёт, "
                       "новое — в отдельный модуль")
    return out


def stale(sizes: dict[str, int], legacy: dict[str, int]) -> list[str]:
    """Строки списка, которым больше нечего прикрывать."""
    return [f"{path}: {'нет файла' if path not in sizes else f'{sizes[path]} строк'} — убери строку"
            for path in sorted(legacy) if sizes.get(path, 0) <= LIMIT]


def test_no_file_is_longer_than_the_limit_outside_the_list():
    bad = overgrown(_sizes(), _legacy())
    assert not bad, "файлы длиннее порога:\n" + "\n".join(bad)


def test_every_size_legacy_line_still_covers_a_long_file():
    """Поделённый или исчезнувший файл уходит из списка — иначе запись позволит
    ему же снова вырасти до прежнего числа незаметно."""
    bad = stale(_sizes(), _legacy())
    assert not bad, "в tests/fixtures/arch_size_legacy.txt лишние строки:\n" + "\n".join(bad)


def test_the_size_list_is_sorted():
    paths = list(_legacy())
    assert paths == sorted(paths), "список размера не отсортирован по пути — отсортируй (sort)"


def ceiling_problem(count: int, ceiling: int) -> str | None:
    if count > ceiling:
        return f"в списке размера {count} строк при потолке {ceiling}: новый длинный файл делится, а не записывается"
    if count < ceiling:
        return f"в списке размера {count} строк — уменьши потолок до {count}"
    return None


def newcomers(paths: list[str], start: frozenset[str]) -> list[str]:
    """Пути списка, которых не было на начало переезда."""
    return [p for p in paths if module_name(ROOT / MOVED_AS_IS.get(p, (p, 0))[0]) not in start]


def test_the_size_list_is_exactly_at_its_ceiling():
    problem = ceiling_problem(len(_legacy()), CEILING)
    assert problem is None, problem


def test_only_files_that_existed_before_the_move_are_in_the_size_list():
    hidden = newcomers(list(_legacy()), start_modules())
    assert not hidden, ("в списке размера файл, которого не было на начало переезда, — подели его:\n"
                        + "\n".join(hidden))


def test_a_generated_module_is_exempt_only_while_its_generator_guard_exists():
    """Выведенный модуль порог не держит, пока его сверяет сторож генератора: без сторожа запись —
    разрешение писать длинный файл руками."""
    for path, guard in GENERATED.items():
        assert (ROOT / path).is_file(), f"{path}: файла нет — убери строку"
        test_file = ROOT / guard.split(" — ", 1)[0]
        assert test_file.is_file() and "eventsgen" in test_file.read_text(encoding="utf-8"), (path, guard)
    assert overgrown({"awgbot/proto/events.py": LIMIT + 300, "awgbot/proto/other.py": LIMIT + 1}, {}) == [
        f"awgbot/proto/other.py: {LIMIT + 1} строк > {LIMIT} — подели на модули пакета"]


def test_the_size_list_guards_catch_padding_and_newcomers():
    """Сторож сторожа: сверх потолка, запас под потолком и новый файл — ловятся."""
    assert ceiling_problem(2, 1) is not None
    assert "уменьши потолок до 0" in (ceiling_problem(0, 1) or "")
    assert ceiling_problem(1, 1) is None
    paths = ["awgbot/domain/services/reserve/quorum/candidate.py", "awgbot/agent/devices/_store.py",
             "awgbot/bot/screens/newscreen.py", "awgbot/proto/workers.py"]
    assert newcomers(paths, start_modules()) == paths[1:]


def above_snapshot(legacy: dict[str, int], snapshot: dict[str, int]) -> list[str]:
    """Строки, которых не было в снимке, и числа больше снимка."""
    out = []
    for path, n in sorted(legacy.items()):
        was, moved = MOVED_AS_IS.get(path, (path, 0))
        if was not in snapshot:
            out.append(f"{path}: нет в снимке на начало ветки")
        elif n > (moved or snapshot[was]):
            out.append(f"{path}: {n} > {moved or snapshot[was]} из снимка — число только уменьшается")
    return out


def test_the_list_of_files_moved_as_is_is_closed():
    """Перечень — не лазейка: в нём только файл из снимка, и он один."""
    snapshot = _legacy(START)
    assert len(MOVED_AS_IS) <= 1, "перечень переехавших как есть только сокращается"
    assert all(was in snapshot and new in _legacy() for new, (was, _n) in MOVED_AS_IS.items()), MOVED_AS_IS


def test_the_size_snapshot_is_pinned():
    problem = pin_problem(START, *START_PIN)
    assert problem is None, problem


def test_the_size_list_stays_within_its_start_snapshot():
    bad = above_snapshot(_legacy(), _legacy(START))
    assert not bad, "список размера вышел за снимок на начало ветки:\n" + "\n".join(bad)


def test_the_size_snapshot_guard_catches_a_raised_number_and_a_swapped_path():
    snap = {"awgbot/domain/x.py": 537}
    assert above_snapshot({"awgbot/domain/x.py": 538}, snap) != []
    assert above_snapshot({"awgbot/domain/y.py": 510}, snap) != [], "подмена пути при той же длине списка"
    assert above_snapshot({"awgbot/domain/x.py": 520}, snap) == []


def test_new_parts_are_never_in_the_size_list():
    """Новые части начинаются с порога: исключение для них — не наследие, а долг."""
    hidden = [p for p in _legacy() if _is_new(p)]
    assert not hidden, "новые части не попадают в список размера — подели файл:\n" + "\n".join(hidden)
    present = {p for p in _sizes() if _is_new(p)}
    assert any(p.startswith("awgbot/proto/") for p in present), "проверке нечего сторожить: нет awgbot/proto"


def test_the_guard_sees_growth_new_long_files_and_stale_lines():
    """Сторож сторожа на подставных размерах."""
    legacy = {"a.py": 600, "gone.py": 700, "split.py": 550}
    sizes = {"a.py": 601, "b.py": 501, "c.py": 500, "split.py": 120}
    assert [s.split(":")[0] for s in overgrown(sizes, legacy)] == ["a.py", "b.py"]
    assert overgrown({"a.py": 600}, legacy) == [], "ровно записанное число — не рост"
    assert overgrown({"a.py": 580}, legacy) == [], "файл из списка вправе укорачиваться"
    assert [s.split(":")[0] for s in stale(sizes, legacy)] == ["gone.py", "split.py"]
    assert _lines("a\nb\n") == 2 and _lines("a\nb") == 2, "последняя строка без перевода — тоже строка"
