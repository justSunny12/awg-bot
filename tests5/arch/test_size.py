"""Сторож размера: файл пакета awgbot не длиннее 500 строк.

Порог — сигнал, что у файла больше одной ответственности и его пора делить на
модули пакета. Что длиннее сегодня, записано в `size.txt` рядом («путь число_строк»);
перечень только убывает: записанный файл не растёт больше своего числа, а поделённый
(≤ 500) или исчезнувший — уходит из перечня. Длина перечня — потолок `CEILING`, ровно.

Цена ошибки: без порога код снова копит файлы на тысячи строк, где ресурс одного
модуля пишут три соседа и никакой сторож владения этого уже не различит; запись в
перечне без проверки роста превращается в разрешение.
"""
from __future__ import annotations

from pathlib import Path

from tests5.kit.arch import PKG, ROOT

LIMIT = 500
LIST = ROOT / "tests5" / "arch" / "size.txt"
# Строк в перечне ровно столько. Число только уменьшается: поделил файл — убери строку и уменьши потолок.
CEILING = 4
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


def _listed(path: Path = LIST) -> dict[str, int]:
    out: dict[str, int] = {}
    for ln in path.read_text(encoding="utf-8").splitlines():
        if not ln.strip() or ln.startswith("#"):
            continue
        name, _, n = ln.rpartition(" ")
        assert name and n.isdigit(), f"строка перечня размера не по форме «путь число»: {ln!r}"
        assert name not in out, f"повтор в перечне размера: {name}"
        out[name] = int(n)
    return out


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


def stale(sizes: dict[str, int], listed: dict[str, int]) -> list[str]:
    """Строки перечня, которым больше нечего прикрывать."""
    return [f"{path}: {'нет файла' if path not in sizes else f'{sizes[path]} строк'} — убери строку"
            for path in sorted(listed) if sizes.get(path, 0) <= LIMIT]


def ceiling_problem(count: int, ceiling: int) -> str | None:
    if count > ceiling:
        return f"в перечне размера {count} строк при потолке {ceiling}: новый длинный файл делится, а не записывается"
    if count < ceiling:
        return f"в перечне размера {count} строк — уменьши потолок до {count}"
    return None


def test_no_file_is_longer_than_the_limit_outside_the_list():
    bad = overgrown(_sizes(), _listed())
    assert not bad, "файлы длиннее порога:\n" + "\n".join(bad)


def test_every_line_of_the_list_still_covers_a_long_file():
    """Поделённый или исчезнувший файл уходит из перечня — иначе запись позволит
    ему же снова вырасти до прежнего числа незаметно."""
    bad = stale(_sizes(), _listed())
    assert not bad, "в tests5/arch/size.txt лишние строки:\n" + "\n".join(bad)


def test_the_list_is_sorted_and_exactly_at_its_ceiling():
    paths = list(_listed())
    assert paths == sorted(paths), "перечень размера не отсортирован по пути — отсортируй (sort)"
    problem = ceiling_problem(len(paths), CEILING)
    assert problem is None, problem


def test_the_walk_sees_the_whole_package():
    """Сторож не зелёный по пустоте: обход видит пакет целиком, а записанные файлы в нём есть."""
    sizes = _sizes()
    assert len(sizes) >= 1000, f"обход видит {len(sizes)} файлов"
    assert set(_listed()) <= set(sizes)


def test_the_guard_sees_growth_new_long_files_and_stale_lines():
    """Сторож сторожа на подставных размерах."""
    listed = {"a.py": 600, "gone.py": 700, "split.py": 550}
    sizes = {"a.py": 601, "b.py": 501, "c.py": 500, "split.py": 120}
    assert [s.split(":")[0] for s in overgrown(sizes, listed)] == ["a.py", "b.py"]
    assert overgrown({"a.py": 600}, listed) == [], "ровно записанное число — не рост"
    assert overgrown({"a.py": 580}, listed) == [], "файл из перечня вправе укорачиваться"
    assert [s.split(":")[0] for s in stale(sizes, listed)] == ["gone.py", "split.py"]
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


def test_the_ceiling_check_catches_padding():
    assert ceiling_problem(2, 1) is not None
    assert "уменьши потолок до 0" in (ceiling_problem(0, 1) or "")
    assert ceiling_problem(1, 1) is None
