"""Сторож размера: файл пакета awgbot не длиннее 500 строк.

Порог — сигнал, что у файла больше одной ответственности и его пора делить на
модули пакета. Исключение — только выведенные генератором файлы (`GENERATED`).

Цена ошибки: без порога код снова копит файлы на тысячи строк, где ресурс одного
модуля пишут три соседа и никакой сторож владения этого уже не различит.
"""
from __future__ import annotations

from tests5.kit.arch import PKG, ROOT

LIMIT = 500
# Выведенные генератором файлы: длина — по каталогу, из которого они выведены, делить их на модули
# руками нельзя, а равенство файла выводу генератора сверяет свой сторож (он назван рядом с путём).
# Перечень закрыт: написанный руками файл сюда не вписывается.
GENERATED: dict[str, str] = {
    "awgbot/proto/events.py": "tests5/kit/test_eventsgen.py — вывод tests5/kit/eventsgen.py из events.toml",
}


def _lines(text: str) -> int:
    return len(text.splitlines())


def _sizes() -> dict[str, int]:
    return {p.relative_to(ROOT).as_posix(): _lines(p.read_text(encoding="utf-8"))
            for p in sorted(PKG.rglob("*.py")) if "__pycache__" not in p.parts}


def overgrown(sizes: dict[str, int], listed: dict[str, int]) -> list[str]:
    """Нарушения: длинный файл вне перечня и файл, выросший сверх записанного."""
    out = []
    for path, n in sorted(sizes.items()):
        if n <= LIMIT or path in GENERATED:
            continue
        if path not in listed:
            out.append(f"{path}: {n} строк > {LIMIT} — подели на модули пакета")
        elif n > listed[path]:
            out.append(f"{path}: {n} строк, записано {listed[path]} — файл из перечня не растёт, "
                       "новое — в отдельный модуль")
    return out


def test_no_file_is_longer_than_the_limit():
    bad = overgrown(_sizes(), {})
    assert not bad, "файлы длиннее порога:\n" + "\n".join(bad)


def test_the_walk_sees_the_whole_package():
    """Сторож не зелёный по пустоте: обход видит пакет целиком."""
    sizes = _sizes()
    assert len(sizes) >= 800, f"обход видит {len(sizes)} файлов"


def test_the_guard_sees_long_files():
    """Сторож сторожа на подставных размерах."""
    sizes = {"a.py": 601, "b.py": 501, "c.py": 500, "split.py": 120}
    assert [s.split(":")[0] for s in overgrown(sizes, {})] == ["a.py", "b.py"], "ровно порог — не длинный"
    assert _lines("a\nb\n") == 2 and _lines("a\nb") == 2, "последняя строка без перевода — тоже строка"


def test_a_generated_file_is_exempt_only_while_its_guard_checks_it():
    """Выведенный модуль порог не держит, пока его сверяет сторож генератора: без сторожа запись —
    разрешение писать длинный файл руками."""
    for path, guard in GENERATED.items():
        assert (ROOT / path).is_file(), f"{path}: файла нет — убери строку"
        test_file = ROOT / guard.split(" — ", 1)[0]
        assert test_file.is_file() and "eventsgen" in test_file.read_text(encoding="utf-8"), (path, guard)
    assert overgrown({"awgbot/proto/events.py": LIMIT + 300, "awgbot/proto/other.py": LIMIT + 1}, {}) == [
        f"awgbot/proto/other.py: {LIMIT + 1} строк > {LIMIT} — подели на модули пакета"]
