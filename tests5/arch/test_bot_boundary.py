"""Сторож границы «агент ↔ бот»: договоры агента не говорят словами показа, агент не знает бота.

Бот — клиент API агента: экраны, меню, кнопки и сообщения чата — его предмет, агент о них не знает.
Поэтому в договорах агента (`awgbot/agent/**/api.py`, `model.py`) нет слов показа — `screen`, `menu`,
`button`, `keyboard`, `message_id`, `chat_id`, `markup` — подстрокой в любом регистре: в именах операций,
параметров, полей, классов, атрибутов и аргументов по ключу, в именах импорта, в строках и докстроках.
Ни один модуль `awgbot/agent/**` не импортирует `awgbot.bot` — прямо, лениво или строкой.

Нынешние попадания — закрытый перечень `bot_boundary.txt` («файл слово число»): место — узел дерева
разбора, где слово встречается; число мест по файлу и слову только убывает, перечень закрыт в обе
стороны (новое место — нарушение; мест стало меньше — опусти число; попаданий нет — сними строку).
Пересчитать на вершине: `python -m tests5.arch.test_bot_boundary`.

Цена ошибки: договор агента, заговоривший экранами и сообщениями чата, привязывает данные к одному
интерфейсу — второй клиент API (терминал, другой бот) получает чужие слова, а правка показа становится
правкой договора агента; агент, импортирующий бота, тянет aiogram в процесс с базой.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

import tests5.kit.arch as arch
from tests5.kit.arch import PKG, ROOT, Place, counted_list_problems, imports, module_name, parsed

LIST = ROOT / "tests5" / "arch" / "bot_boundary.txt"
WORDS = ("screen", "menu", "button", "keyboard", "message_id", "chat_id", "markup")


def _contracts() -> list[Path]:
    return [p for name in ("api.py", "model.py") for p in sorted((PKG / "agent").rglob(name))
            if "__pycache__" not in p.parts]


def _texts(tree: ast.AST) -> list[tuple[int, str]]:
    """(строка, текст) каждого имени и строки в дереве: определения, параметры, аргументы по ключу,
    имена и атрибуты, имена импорта, строковые литералы (докстроки — тоже литералы)."""
    out: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.append((line, node.name))
        elif isinstance(node, ast.arg):
            out.append((line, node.arg))
        elif isinstance(node, ast.keyword) and node.arg:
            out.append((line, node.arg))
        elif isinstance(node, ast.Name):
            out.append((line, node.id))
        elif isinstance(node, ast.Attribute):
            out.append((line, node.attr))
        elif isinstance(node, ast.alias):
            out += [(line, n) for n in (node.name, node.asname) if n]
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            out.append((line, node.value))
    return out


def show_words(src: str) -> list[tuple[int, str]]:
    """(строка, слово) каждого места со словом показа; место с двумя словами — два места."""
    return [(line, w) for line, text in _texts(parsed(src)) for w in WORDS if w in text.lower()]


def places(files: list[Path] | None = None, root: Path = ROOT) -> list[Place]:
    """Места слов показа в договорах агента; «файл слово» — ключ строки перечня."""
    out = []
    for p in _contracts() if files is None else files:
        rel = p.relative_to(root).as_posix()
        out += [Place(f"{rel} {w}", line, w) for line, w in show_words(p.read_text(encoding="utf-8"))]
    return out


def bot_imports(path: Path, src: str | None = None) -> list[str]:
    """«строка: цель» каждого импорта `awgbot.bot` в модуле."""
    return [f"{i.line}: {i.target}" for i in imports(path, src)
            if i.target == "awgbot.bot" or i.target.startswith("awgbot.bot.")]


def test_agent_contracts_speak_no_show_words_beyond_the_list():
    grown, _ = counted_list_problems(places(), LIST)
    assert not grown, ("слово показа в договоре агента — назови ресурс, а не экран, меню или сообщение чата:\n"
                       + grown)


def test_the_show_words_list_only_shrinks():
    _, slack = counted_list_problems(places(), LIST)
    assert not slack, slack


def test_no_agent_module_imports_the_bot():
    files = [p for p in sorted((PKG / "agent").rglob("*.py")) if "__pycache__" not in p.parts]
    found = [f"{p.relative_to(ROOT).as_posix()}:{hit}" for p in files for hit in bot_imports(p)]
    assert not found, "агент импортирует бота — агент не знает своих клиентов:\n  " + "\n  ".join(found)


def test_the_walk_sees_the_agent_contracts(tmp_path):
    """Сторож не зелёный по пустоте: договоров много, и обход файлов находит попадания — в настоящих договорах их
    больше нет (перечень пуст), поэтому чтение файла проверяется на подложенном договоре."""
    assert len(_contracts()) >= 40, f"договоров агента {len(_contracts())}"
    planted = tmp_path / "awgbot" / "agent" / "zz" / "model.py"
    planted.parent.mkdir(parents=True)
    planted.write_text(_PLANTED, encoding="utf-8")
    assert places([planted], root=tmp_path), "ни одного места в подложенном договоре — сторож смотрит не туда"


_PLANTED = '''\
"""Привязка аккаунта к экрану (screen) — подложенный договор."""
from dataclasses import dataclass
from awgbot.zz import Keyboard


@dataclass(frozen=True)
class ZzMenuRow:
    chat_id: int
    label: str = "inline markup"


def make(row: ZzMenuRow, button_text: str) -> None:
    send(row, Message_Id=1)
'''

_CLEAN = '''\
"""Привязка аккаунта к адаптеру — подложенный договор."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Binding:
    subject: str
    label: str = "name"
'''


def test_the_scan_sees_each_kind_of_name_and_string():
    """Сторож сторожа: слово в докстроке, имени импорта, классе, поле, строке, параметре, аргументе по
    ключу в любом регистре — находится; договор без слов показа — чист."""
    found = show_words(_PLANTED)
    words = {w for _, w in found}
    assert words == set(WORDS), sorted(words)
    assert (2, "screen") in found or (1, "screen") in found, found
    assert any(w == "menu" for _, w in found) and sum(1 for _, w in found if w == "menu") >= 2, \
        "класс и его упоминания в подписи — отдельные места"
    assert show_words(_CLEAN) == []


def test_the_list_is_closed_both_ways(tmp_path, monkeypatch):
    """Сторож сторожа на подставном перечне: столько же мест — чисто; больше — выросло; меньше —
    опусти число; строка без попадания — сними."""
    monkeypatch.setattr(arch, "ROOT", tmp_path)
    lst = tmp_path / "bot_boundary.txt"
    lst.write_text("# шапка\nawgbot/agent/zz/model.py screen 2\n", encoding="utf-8")

    def at(*lines: int, word: str = "screen") -> list[Place]:
        return [Place(f"awgbot/agent/zz/model.py {word}", n, word) for n in lines]

    assert counted_list_problems(at(3, 9), lst) == ("", "")
    grown, _ = counted_list_problems(at(3, 9, 11), lst)
    assert "model.py screen" in grown
    grown, _ = counted_list_problems(at(3, 9) + at(5, word="menu"), lst)
    assert "model.py menu" in grown, "новое слово того же файла — новое место"
    _, slack = counted_list_problems(at(3), lst)
    assert "опусти" in slack
    _, slack = counted_list_problems([], lst)
    assert "сними" in slack


def test_the_scan_sees_the_agent_importing_the_bot():
    """Сторож сторожа: прямой, ленивый и строковый импорт `awgbot.bot` из модуля агента ловится;
    пакет с похожим именем и слово в докстроке — нет."""
    probe = PKG / "agent" / "zzusr" / "probe.py"
    src = ('"""Раньше показывал awgbot.bot.show."""\n'
           "from awgbot import bot\n"
           "def f():\n    from awgbot.bot.zzshow import edit\n    return edit\n"
           "def g():\n    import importlib\n    return importlib.import_module('awgbot.bot.zzstore')\n"
           "from awgbot.botany import leaf\n")
    hits = [h.split(": ", 1)[1] for h in bot_imports(probe, src)]
    assert hits == ["awgbot.bot", "awgbot.bot.zzshow.edit", "awgbot.bot.zzstore"], hits
    assert module_name(probe).startswith("awgbot.agent.")


def _table() -> str:
    counts: dict[str, int] = {}
    for p in places():
        counts[p.file] = counts.get(p.file, 0) + 1
    return "\n".join(f"{k} {n}" for k, n in sorted(counts.items()))


if __name__ == "__main__":
    print(_table())
