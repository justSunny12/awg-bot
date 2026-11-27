"""Сторож «тексты резерва — в `render/reserve/`».

Слова резерва и шаблоны его событий живут в `awgbot/render/reserve/`. Вне его, в прочем
`awgbot/render/**`, строковой литерал (части f-строк тоже; докстринги — нет) не содержит
термина словаря `WORDS`, и атрибут не называет событие, которое выпускает срез резерва
(владелец события в каталоге — под корнем описи `tests5/kit/plugin.py`).

Словарь нарочно не берёт «резервную копию», «резервный шлюз», «в резерве» и «резерва нет»
(слоты шлюзов), «переезд» и латиницу: это общие тексты, а не резерв серверов.

Закрытый перечень «файл → слово «метка»» и «файл → событие имя» — `plugin_render.txt` рядом;
он только убывает, потолок — `CEILING`.

Цена ошибки: без резерва в поставке его тексты остаются в общих экранах и шаблонах.
"""
from __future__ import annotations

import ast
import re
from typing import Final, Mapping

from tests5.kit import plugin
from tests5.kit.arch import ROOT, closed_list_problems, planted, product_trees
from tests5.kit.events import Catalog, shipped

LIST = ROOT / "tests5" / "arch" / "plugin_render.txt"
CEILING = 11                                            # строк перечня
RENDER = "awgbot/render/"
OWN = "awgbot/render/reserve/"

WORDS: Final[Mapping[str, str]] = {
    "🛟": r"🛟",
    "кворум": r"кворум",
    "пара серверов": r"\bпар[аеуы]\s+серверов\b",
    "второй сервер": r"\bвтор(?:ой|ого|ому|ым|ом)\s+сервер",
    "гостевой экземпляр": r"\bгостев\w*\s+(?:экземпляр|зон)",
    "резервный экземпляр": r"\bрезервн\w*\s+экземпляр",
    "резерв": r"\bрезерв\b",
    "к резерву": r"\bк\s+резерву\b",
    "с резерва": r"\bс\s+резерва\b",
    "на резерв": r"\bна\s+резерв[еа]?\b",
    "запасной РФ-доступ": r"\bзапасн\w*\s+рф-доступ",
}
_RX = {label: re.compile(rx, re.I) for label, rx in WORDS.items()}


def slice_events(catalog: Catalog) -> frozenset[str]:
    """События, которые выпускает срез: владелец в каталоге — под корнем описи."""
    return frozenset(n for n in catalog.names()
                     if catalog.owner(n) and plugin.root_of("awgbot." + catalog.owner(n)) is not None)


def _docstrings(tree: ast.Module) -> set[int]:
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.body:
            b = n.body[0]
            if isinstance(b, ast.Expr) and isinstance(b.value, ast.Constant) and isinstance(b.value.value, str):
                out.add(id(b.value))
    return out


def file_lines(rel: str, tree: ast.Module, events: frozenset[str]) -> set[str]:
    skip = _docstrings(tree)
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in skip:
            out |= {f"{rel} → слово «{label}»" for label, rx in _RX.items() if rx.search(n.value)}
        elif isinstance(n, ast.Attribute) and n.attr in events:
            out.add(f"{rel} → событие {n.attr}")
    return out


def render_lines(trees: Mapping[str, ast.Module], events: frozenset[str]) -> set[str]:
    return {ln for rel, tree in trees.items() if rel.startswith(RENDER) and not rel.startswith(OWN)
            for ln in file_lines(rel, tree, events)}


def test_nothing_new_beyond_the_closed_list():
    grown, _ = closed_list_problems(render_lines(product_trees(), slice_events(shipped())), LIST, CEILING)
    assert not grown, "текст резерва вне render/reserve:\n" + grown


def test_the_list_is_within_its_ceiling_and_holds_no_removed_texts():
    _, gone = closed_list_problems(render_lines(product_trees(), slice_events(shipped())), LIST, CEILING)
    assert not gone, gone
    head = LIST.read_text(encoding="utf-8").splitlines()[:3]
    assert all(ln.startswith("#") for ln in head), "у перечня нет шапки о правиле"


_PHRASES = {
    "🛟": "🛟 Сервер", "кворум": "Нет кворума", "пара серверов": "Пара серверов готова",
    "второй сервер": "Нет связи со второго сервера", "гостевой экземпляр": "Гостевой экземпляр запущен",
    "резервный экземпляр": "Резервный экземпляр готов", "резерв": "Резерв: выключен",
    "к резерву": "Подключение к резерву", "с резерва": "Вернуть с резерва", "на резерв": "Работает на резерве",
    "запасной РФ-доступ": "Запасной РФ-доступ",
}
_CATALOG = Catalog.parse('[evt_pair_x]\nowner = "agent.gw.reserve"\n[evt_users_y]\nowner = "agent.users"\n')


def test_every_word_of_the_dictionary_is_caught_on_its_own():
    assert set(_PHRASES) == set(WORDS)
    for n, (label, phrase) in enumerate(_PHRASES.items()):
        trees = planted(**{f"awgbot__render__w{n}": f"TEXT = {phrase!r}\n"})
        assert render_lines(trees, frozenset()) == {f"awgbot/render/w{n}.py → слово «{label}»"}, label


def test_words_in_f_strings_and_slice_events_are_caught():
    trees = planted(
        awgbot__render__a="def f(x):\n    return f'{x} кворум'\n",
        awgbot__render__gateway__b="@template(ev.evt_pair_x)\ndef f(e): ...\n@template(ev.evt_users_y)\ndef g(e): ...\n")
    assert sorted(render_lines(trees, slice_events(_CATALOG))) == [
        "awgbot/render/a.py → слово «кворум»", "awgbot/render/gateway/b.py → событие evt_pair_x"]


def test_shared_texts_docstrings_and_the_own_folder_are_left_alone():
    trees = planted(
        awgbot__render__a='"""Резерв и кворум — в докстринге."""\n'
                          "def f():\n    \"\"\"Резерв.\"\"\"\n    # резерв в комментарии\n"
                          "    return ['Резервная копия', 'Резервный шлюз', 'Шлюз остаётся в резерве', "
                          "'Переезд профилей', 'guest']\n",
        awgbot__render__reserve__b="TEXT = 'Нет кворума'\n@template(ev.evt_pair_x)\ndef f(e): ...\n",
        awgbot__agent__c="TEXT = 'Нет кворума'\n")
    assert render_lines(trees, slice_events(_CATALOG)) == set()


def test_the_guard_is_not_green_by_emptiness():
    """Словарь находит слова в большей части файлов `render/reserve/`, и у среза есть события."""
    trees = product_trees()
    own = [rel for rel in trees if rel.startswith(OWN)]
    worded = [rel for rel in own if any(" → слово " in ln for ln in file_lines(rel, trees[rel], frozenset()))]
    assert own and len(worded) * 2 >= len(own), f"слова найдены в {len(worded)} из {len(own)} файлов render/reserve"
    assert slice_events(shipped()), "в каталоге нет событий среза"
