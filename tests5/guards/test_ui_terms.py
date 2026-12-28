"""Термины в текстах для человека — по литералам `awgbot/render/**` (экраны, уведомления, атомы
текста), `awgbot/agent/**` (отказы и детали проверок, которые человек читает на экране) и
инструментов `tools/`; докстринги и комментарии не в счёт.

Правила: «локальная сеть», а не «дом/домашняя/квартира»; VPN, а не «ВПН». Цена
ошибки — разнобой терминов в одном боте: человек не понимает, одно это или
разное, и спрашивает. «Трафик» и «Потребление» допустимы оба.

Исключений нет: ложное срабатывание лечится уточнением правила (образца термина) с
подложенными случаями в обе стороны, а не строкой-пропуском.
"""
from __future__ import annotations

import ast
import functools
import pathlib
import re

import pytest

from tests5.guards.test_ui_terms_users import _is_sql, _strip_sql_comments
from tests5.kit.arch import ROOT, parsed

pytestmark = pytest.mark.unit

REPO = ROOT
SCRIPTS = [REPO / "awg-bot.sh"] + sorted((REPO / "install").glob("*.sh"))
_SAY = re.compile(r"^\s*(?:say|log|warn|die|ok|step|echo|printf|info|err)\b")
# строки, которые видит человек: экраны и уведомления — в render, отказы и детали проверок — у агента
FILES = (sorted((REPO / "awgbot" / "render").rglob("*.py")) + sorted((REPO / "awgbot" / "agent").rglob("*.py"))
         + sorted((REPO / "tools").glob("*.py")))

TERMS = {
    "дом": re.compile(r"(?<![а-яё])дом(?![а-яё])", re.I),
    "домашн": re.compile(r"домашн", re.I),
    "квартир": re.compile(r"квартир", re.I),
    "ВПН": re.compile(r"впн", re.I),
    "малина": re.compile(r"малин", re.I),          # железо шлюза — любое; термин — «шлюз»
}

# Слова интерфейса: судится только `render` — у агента эти слова стоят в строках журнала, человеку их не показывают.
# Вид подписки — «ежемесячная»; лимит — «лимит трафика», без «месячный»
RENDER_TERMS = {"месячный": re.compile(r"(?<!еже)месячн", re.I)}

# Прежние имена функций и разделов в текстах, которые видит человек:
# «VPN за шлюзом» вместо «За шлюзом — без VPN» / «Локальная сеть без VPN» / «VPN-транзит»,
# «Связь подсетей» вместо «Доступ между подсетями», «🛡 SSH-доступ» вместо
# «Доступ по SSH», «🚑 Восстановить» вместо «Мастер восстановления», «🩺
# Здоровье» вместо «Монитор здоровья»; «Обслуживания» нет ни у одной роли.
# Обе роли переименованы целиком.
OLD_NAMES = {
    "без VPN": re.compile(r"без VPN", re.I),
    "VPN-транзит": re.compile(r"VPN-транзит", re.I),
    "За шлюзом": re.compile(r"(?<!VPN )за шлюзом", re.I),
    "между подсетями": re.compile(r"между подсетями", re.I),
    "Доступ по SSH": re.compile(r"доступ по ssh", re.I),
    "Мастер восстановления": re.compile(r"мастер восстановления", re.I),
    "Монитор здоровья": re.compile(r"монитор здоровья", re.I),
    "Обслуживание": re.compile(r"обслуживани", re.I),
    # прежние имена, упразднённые 03.11.2026
    "бот основы на резерве": re.compile(r"бот[а-я]* основы на резерве", re.I),
    "переехавший инстанс": re.compile(r"переехавш[а-я]* инстанс", re.I),
}


def _rel(path: pathlib.Path) -> str:
    return path.relative_to(REPO).as_posix()


@functools.cache
def _literals(path: pathlib.Path) -> tuple[tuple[str, int], ...]:
    """(строка, номер) всех строковых литералов файла, кроме докстрингов;
    части f-строк — тоже литералы. Обходов скана четыре, файл читается один раз на процесс."""
    tree = parsed(path.read_text(encoding="utf-8"))
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                docs.add(id(body[0].value))
    # SQL-комментарии в DDL хранилищ — комментарии кода, не текст для человека
    return tuple((_strip_sql_comments(node.value) if _is_sql(path) else node.value, node.lineno) for node in ast.walk(tree)
                 if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs)


def _hits():
    out = []
    for path in FILES:
        rel = _rel(path)
        for value, line in _literals(path):
            for term, rx in TERMS.items():
                if rx.search(value):
                    out.append((rel, term, value, line))
    return out


def test_ui_literals_use_the_agreed_terms():
    bad = [f"{rel}:{line} «{term}»: {value[:90]!r}" for rel, term, value, line in _hits()]
    assert not bad, "термины не по канону:\n" + "\n".join(bad)


def test_the_screens_say_monthly_the_agreed_way():
    bad = [f"{_rel(p)}:{line} «{term}»: {value[:90]!r}" for p in FILES if _rel(p).startswith("awgbot/render/")
           for value, line in _literals(p) for term, rx in RENDER_TERMS.items() if rx.search(value)]
    assert not bad, "термины не по канону:\n" + "\n".join(bad)


@pytest.mark.parametrize("text, hit", [("Пауза месячным", True), ("Месячный лимит", True), ("ежемесячная", False),
                                       ("Ежемесячным", False), ("за месяц", False)])
def test_the_word_monthly_is_told_from_the_agreed_one(text, hit):
    assert bool(RENDER_TERMS["месячный"].search(text)) is hit


def test_the_scan_actually_sees_literals(tmp_path):
    """Сторож самого теста: сканер видит f-строки и обычные литералы, а
    докстринги пропускает — иначе зелёный прогон ничего не значит."""
    src = ('"""квартира в докстринге"""\n'
           'def f(x):\n    """домашняя сеть"""\n    return f"ВПН {x}"\n'
           'Y = "Трафик"\n')
    tmp = tmp_path / "probe.py"
    tmp.write_text(src, encoding="utf-8")
    values = [v for v, _ in _literals(tmp)]
    assert "Трафик" in values and any("ВПН" in v for v in values)
    assert not any("квартира" in v or "домашняя" in v for v in values), "докстринги попали в скан"


def test_the_scan_walks_the_text_sources():
    """Сторож не зелёный по пустоте: render, агент и инструменты в скане, и в них сотни файлов."""
    rels = [_rel(p) for p in FILES]
    assert sum(r.startswith("awgbot/render/") for r in rels) >= 40, "render выпал из скана"
    assert sum(r.startswith("awgbot/agent/") for r in rels) >= 500, "агент выпал из скана"
    assert any(r.startswith("tools/") for r in rels), "tools/ выпал из скана"
    assert sum(1 for p in FILES for _ in _literals(p)) >= 10000, "литералов в скане подозрительно мало"


@pytest.mark.parametrize("word, hit", [("дом 8", True), ("Дом", True), ("домен", False),
                                       ("домашняя", False), ("по дому", False)])
def test_the_word_dom_is_matched_as_a_word(word, hit):
    """«дом» — словом: «домен» в текстах про DNS — не нарушение."""
    assert bool(TERMS["дом"].search(word)) is hit


def _old_name_hits():
    out = []
    for path in FILES:
        rel = _rel(path)
        for value, line in _literals(path):
            for term, rx in OLD_NAMES.items():
                if rx.search(value):
                    out.append((rel, term, value, line))
    return out


def test_texts_call_the_gateway_functions_by_their_new_names():
    """«VPN за шлюзом» и «Связь подсетей» — везде, где их видит администратор: в
    карточке, диалогах, всплывашках и отказах. Одна строка со старым именем —
    и человек ищет в интерфейсе функцию, которой там больше нет."""
    bad = [f"{rel}:{line} «{term}»: {value[:90]!r}" for rel, term, value, line in _old_name_hits()]
    assert not bad, "старые имена функций:\n" + "\n".join(bad)


@pytest.mark.parametrize("text, hit", [("🔀 VPN за шлюзом", False), ("VPN за шлюзом включён", False),
                                       ("За шлюзом — без VPN", True), ("сеть за шлюзом", True)])
def test_the_gateway_function_name_is_not_its_old_name(text, hit):
    """«VPN за шлюзом» — нынешнее имя функции, «за шлюзом» без него — прежнее."""
    assert bool(OLD_NAMES["За шлюзом"].search(text)) is hit


def test_the_old_name_scan_sees_fstrings_and_details(tmp_path):
    """Сторож: всплывашки и детали проверок живут f-строками — сканер обязан их
    видеть, иначе зелёный прогон ничего не значит."""
    tmp = tmp_path / "probe.py"
    tmp.write_text('async def h(cb, on):\n    await cb.answer(f"Доступ между подсетями {on}")\n'
                   'X = "реассерт не прошёл (🔧 Мастер восстановления)"\n', encoding="utf-8")
    values = [v for v, _ in _literals(tmp)]
    assert any(OLD_NAMES["между подсетями"].search(v) for v in values)
    assert any(OLD_NAMES["Мастер восстановления"].search(v) for v in values)
    store = tmp_path / "store"
    store.mkdir()
    (store / "schema.py").write_text('DDL = "CREATE TABLE t (x TEXT -- за шлюзом\\n)"\nX = "без VPN"\n',
                                     encoding="utf-8")
    found = [v for v, _ in _literals(store / "schema.py") if OLD_NAMES["За шлюзом"].search(v)
             or OLD_NAMES["без VPN"].search(v)]
    assert found == ["без VPN"], "SQL-комментарий хранилища попал в скан или строка схемы выпала"


def test_terminal_strings_of_scripts_follow_the_terms():
    """Те же термины — в строках скриптов поставки, которые печатаются человеку
    (say/log/warn/die/echo/printf); комментарии не в счёт."""
    assert all(p.is_file() for p in SCRIPTS) and len(SCRIPTS) >= 5, SCRIPTS
    found = []
    for path in SCRIPTS:
        for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith("#") or not _SAY.match(line):
                continue
            for name, rx in {**TERMS, "VPN-транзит": OLD_NAMES["VPN-транзит"]}.items():
                if rx.search(line):
                    found.append((path.name, i, name, line.strip()[:80]))
    assert found == [], found


def _hardware_files() -> list[pathlib.Path]:
    repo = REPO
    files = [p for p in (repo / "docs").glob("*.md") if p.name != "CHANGELOG.md"]
    files += [repo / "README.md"] + sorted((repo / "conf").rglob("*.yaml"))
    files += sorted((repo / "awgbot").rglob("*.py")) + sorted((repo / "tools").glob("*.py"))
    files += sorted((repo / "install").glob("*.sh")) + [repo / "awg-bot.sh"]
    files += [p for p in sorted((repo / "tests5").rglob("*.py")) if p.resolve() != pathlib.Path(__file__).resolve()]
    return files


# прежние имена ищутся по всему тексту: перенос строки (и решётка
# комментария) между словами сторожа не обманывает
_BANNED = re.compile(r"малин|квартир|домашн|бот[а-я]*[\s#]+основы[\s#]+на[\s#]+резерве|переехавш[а-я]*[\s#]+инстанс",
                     re.I)


def _banned_in(text: str) -> list[int]:
    return [text.count(chr(10), 0, m.start()) + 1 for m in _BANNED.finditer(text)]


def test_hardware_and_household_words_are_absent_from_living_docs_and_code():
    """«Малина» — железо конкретной установки, а не термин проекта: шлюзом может
    быть любая машина; «квартира» и «домашний» — та же история про локальную
    сеть (термины: «локальная сеть», «локальные подсети», «канал шлюза»). В живой
    документации (включая README и комментарии conf), в коде и в скриптах их
    нет (комментарии тоже); в тестах — тоже (данные тестов рисуются на экранах);
    журнал изменений — история, его не правим; README называет запрещённые слова
    в описании этого сторожа, а сам этот файл — в своих шаблонах. Туда же —
    прежние имена: «бот основы на резерве» и «переехавший инстанс»
    (слово «инстанс» само по себе живёт у записей mDNS)."""
    files = _hardware_files()
    assert len(files) >= 1460, "обход видит подозрительно мало файлов"
    found = [f"{p.relative_to(REPO)}:{n}" for p in files for n in _banned_in(p.read_text(encoding="utf-8"))]
    assert found == [], found


def test_the_hardware_scan_sees_words_across_a_line_break():
    """Сторож сторожа: слово в комментарии и прежнее имя, разорванное переносом и решёткой, — находки."""
    assert _banned_in("x = 1\n# Малина у окна\n") == [2]
    assert _banned_in("# бот\n# основы на\n# резерве\n") == [1]
    assert _banned_in("# шлюз в локальной сети\n# mDNS-инстанс\n") == []
