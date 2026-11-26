"""Термины в текстах для человека — по литералам `awgbot/render/**` (экраны, уведомления, атомы
текста), `awgbot/agent/**` (отказы и детали проверок, которые человек читает на экране) и
инструментов `tools/`; докстринги и комментарии не в счёт.

Правила: «локальная сеть», а не «дом/домашняя/квартира»; VPN, а не «ВПН»;
у пользователя и гостя — «Трафик», а не «Потребление». Цена ошибки — разнобой
терминов в одном боте: человек не понимает, одно это или разное, и
спрашивает.

Исключения — по месту, с объяснением; исключение, которое больше не нужно,
— красное.
"""
from __future__ import annotations

import ast
import pathlib
import re

import pytest

from tests5.guards.test_ui_terms_users import _is_sql, _strip_sql_comments
from tests5.kit.arch import ROOT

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
    "потребление": re.compile(r"потреблени", re.I),
    "малина": re.compile(r"малин", re.I),          # железо шлюза — любое; термин — «шлюз»
}

# (файл, термин, кусок строки) → почему пока можно
ALLOWED: dict = {
    # найдено при переносе сторожа
    ("awgbot/agent/reserve/move/outbound_episode.py", "дом", "намеренно переживает отъезд → дом"):
        "описание ключа состояния «rec_back»: «дом» — сторона основы в переезде, не локальная сеть",
}

# Прежние имена функций и разделов в текстах, которые видит человек:
# «VPN-транзит» вместо «За шлюзом — без VPN» / «Локальная сеть без VPN»,
# «Связь подсетей» вместо «Доступ между подсетями», «🛡 SSH-доступ» вместо
# «Доступ по SSH», «🚑 Восстановить» вместо «Мастер восстановления», «🩺
# Здоровье» вместо «Монитор здоровья»; «Обслуживания» нет ни у одной роли.
# Обе роли переименованы целиком — исключений нет.
OLD_NAMES = {
    "без VPN": re.compile(r"без VPN", re.I),
    "За шлюзом": re.compile(r"за шлюзом", re.I),
    "между подсетями": re.compile(r"между подсетями", re.I),
    "Доступ по SSH": re.compile(r"доступ по ssh", re.I),
    "Мастер восстановления": re.compile(r"мастер восстановления", re.I),
    "Монитор здоровья": re.compile(r"монитор здоровья", re.I),
    "Обслуживание": re.compile(r"обслуживани", re.I),
    # резерв: основной бот основы в зоне резерва — «гость» (README-bot §6g), прежние
    # «бот основы на резерве» и «переехавший инстанс» упразднены 03.11.2026
    "бот основы на резерве": re.compile(r"бот[а-я]* основы на резерве", re.I),
    "переехавший инстанс": re.compile(r"переехавш[а-я]* инстанс", re.I),
}
OLD_NAMES_ALLOWED: dict = {}


def _rel(path: pathlib.Path) -> str:
    return path.relative_to(REPO).as_posix()


def _literals(path: pathlib.Path):
    """(строка, номер) всех строковых литералов файла, кроме докстрингов;
    части f-строк — тоже литералы."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                docs.add(id(body[0].value))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            # SQL-комментарии в DDL хранилищ — комментарии кода, не текст для человека
            yield (_strip_sql_comments(node.value) if _is_sql(path) else node.value), node.lineno


def _hits():
    out = []
    for path in FILES:
        rel = _rel(path)
        for value, line in _literals(path):
            for term, rx in TERMS.items():
                if rx.search(value):
                    out.append((rel, term, value, line))
    return out


def _allowed(rel, term, value):
    return any(rel == f and term == t and part in value for (f, t, part) in ALLOWED)


def test_ui_literals_use_the_agreed_terms():
    bad = [f"{rel}:{line} «{term}»: {value[:90]!r}"
           for rel, term, value, line in _hits() if not _allowed(rel, term, value)]
    assert not bad, "термины не по канону:\n" + "\n".join(bad)


def test_every_exception_still_points_at_a_real_string():
    """Исключение, которому больше нечего прикрывать, — мёртвый пропуск:
    завтра под него молча подпадёт новая строка. Переделали экран — убери
    строку из ALLOWED."""
    hits = _hits()
    stale = [key for key in ALLOWED
             if not any(rel == key[0] and term == key[1] and key[2] in value
                        for rel, term, value, _ in hits)]
    assert not stale, f"исключения без строк: {stale}"


def test_the_scan_actually_sees_literals(tmp_path):
    """Сторож самого теста: сканер видит f-строки и обычные литералы, а
    докстринги пропускает — иначе зелёный прогон ничего не значит."""
    src = ('"""квартира в докстринге"""\n'
           'def f(x):\n    """домашняя сеть"""\n    return f"ВПН {x}"\n'
           'Y = "Потребление"\n')
    tmp = tmp_path / "probe.py"
    tmp.write_text(src, encoding="utf-8")
    values = [v for v, _ in _literals(tmp)]
    assert "Потребление" in values and any("ВПН" in v for v in values)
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
    """«VPN-транзит» и «Связь подсетей» — везде, где их видит администратор: в
    карточке, диалогах, всплывашках и отказах. Одна строка со старым именем —
    и человек ищет в интерфейсе функцию, которой там больше нет."""
    bad = [f"{rel}:{line} «{term}»: {value[:90]!r}" for rel, term, value, line in _old_name_hits()
           if not any(rel == f and term == t and part in value for (f, t, part) in OLD_NAMES_ALLOWED)]
    assert not bad, "старые имена функций:\n" + "\n".join(bad)


def test_every_old_name_exception_still_points_at_a_real_string():
    hits = _old_name_hits()
    stale = [key for key in OLD_NAMES_ALLOWED
             if not any(rel == key[0] and term == key[1] and key[2] in value for rel, term, value, _ in hits)]
    assert not stale, f"исключения без строк: {stale}"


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
            for name, rx in TERMS.items():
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


# прежние имена гостя ищутся по всему тексту: перенос строки (и решётка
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
    прежние имена гостя (§6g): «бот основы на резерве» и «переехавший инстанс»
    (слово «инстанс» само по себе живёт у записей mDNS)."""
    files = _hardware_files()
    assert len(files) >= 1000, "обход видит подозрительно мало файлов"
    found = [f"{p.relative_to(REPO)}:{n}" for p in files for n in _banned_in(p.read_text(encoding="utf-8"))]
    assert found == [], found


def test_the_hardware_scan_sees_words_across_a_line_break():
    """Сторож сторожа: слово в комментарии и имя гостя, разорванное переносом и решёткой, — находки."""
    assert _banned_in("x = 1\n# Малина у окна\n") == [2]
    assert _banned_in("# бот\n# основы на\n# резерве\n") == [1]
    assert _banned_in("# шлюз в локальной сети\n# mDNS-инстанс\n") == []
