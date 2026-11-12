"""Unit: термины в текстах интерфейса — по литералам texts/*, keyboards/*,
sections/*, guides.py, ui.py и roles.py, а также тексты уведомлений домена
(domain/notices/*) и атомы текста (util/textfmt/*) — строки, которые видит
человек; докстринги и комментарии не в счёт.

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

pytestmark = pytest.mark.unit

ROOT = pathlib.Path(__file__).resolve().parents[2] / "awgbot" / "bot"
REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = [REPO / "awg-bot.sh"] + sorted((REPO / "install").glob("*.sh"))
_SAY = re.compile(r"^\s*(?:say|log|warn|die|ok|step|echo|printf|info|err)\b")
# тексты уведомлений домена, общие тексты render и атомы текста — те же строки, что на экранах бота
SHARED = (sorted((ROOT.parent / "domain" / "notices").glob("*.py"))
          + sorted((ROOT.parent / "util" / "textfmt").glob("*.py"))
          + sorted((ROOT.parent / "render").rglob("*.py")))
FILES = (sorted((ROOT / "texts").rglob("*.py")) + sorted((ROOT / "keyboards").glob("*.py"))
         + sorted((ROOT / "sections").glob("*.py")) + [ROOT / "guides.py", ROOT / "ui.py", ROOT / "roles.py"]
         + SHARED)

TERMS = {
    "дом": re.compile(r"(?<![а-яё])дом(?![а-яё])", re.I),
    "домашн": re.compile(r"домашн", re.I),
    "квартир": re.compile(r"квартир", re.I),
    "ВПН": re.compile(r"впн", re.I),
    "потребление": re.compile(r"потреблени", re.I),
    "малина": re.compile(r"малин", re.I),          # железо шлюза — любое; термин — «шлюз»
}

# (файл, термин, кусок строки) → почему пока можно
ALLOWED: dict = {}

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
# детали проверок здоровья агента собираются в домене — человек читает их на
# экране «🩺 Здоровье» так же, как тексты бота
MAIN_FILES = (sorted((ROOT / "texts").rglob("*.py")) + sorted((ROOT / "keyboards").glob("*.py"))
              + sorted((ROOT / "sections").glob("*.py")) + [ROOT / "ui.py", ROOT / "roles.py"]
              + sorted((ROOT / "handlers").rglob("*.py"))
              + [ROOT.parent / "domain" / n for n in ("gwssh.py", "privatedns.py")]
              # имена проверок агента шлюза — в общих форматах канала (на прежнем пути — реэкспорт без строк)
              + [ROOT.parent / "common" / "gwchan" / "gwchecks.py"]
              + sorted((ROOT.parent / "domain" / "gateway").glob("*.py"))
              # сервисы: ServiceError — всплывашки, Notification — уведомления
              + sorted((ROOT.parent / "domain" / "services").rglob("*.py")) + SHARED)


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
            yield node.value, node.lineno


def _hits():
    out = []
    for path in FILES:
        rel = (path.relative_to(ROOT) if path.is_relative_to(ROOT) else path.relative_to(ROOT.parent)).as_posix()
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


@pytest.mark.parametrize("word, hit", [("дом 8", True), ("Дом", True), ("домен", False),
                                       ("домашняя", False), ("по дому", False)])
def test_the_word_dom_is_matched_as_a_word(word, hit):
    """«дом» — словом: «домен» в текстах про DNS — не нарушение."""
    assert bool(TERMS["дом"].search(word)) is hit


def _old_name_hits():
    out = []
    for path in MAIN_FILES:
        rel = path.relative_to(ROOT.parent).as_posix()
        for value, line in _literals(path):
            for term, rx in OLD_NAMES.items():
                if rx.search(value):
                    out.append((rel, term, value, line))
    return out


def test_main_bot_texts_call_the_gateway_functions_by_their_new_names():
    """«VPN-транзит» и «Связь подсетей» — везде, где их видит админ: в
    карточке, диалогах, всплывашках и отказах. Одна строка со старым именем —
    и человек ищет в интерфейсе функцию, которой там больше нет."""
    bad = [f"{rel}:{line} «{term}»: {value[:90]!r}" for rel, term, value, line in _old_name_hits()
           if not any(rel == f and term == t and part in value for (f, t, part) in OLD_NAMES_ALLOWED)]
    assert not bad, "старые имена функций:\n" + "\n".join(bad)


def test_the_old_name_scan_reaches_the_agent_domain_strings(tmp_path):
    """Сторож: домен агента в скане — там детали проверок здоровья вида
    «(🚑 Восстановить)», которые человек читает на экране."""
    assert any(p.name == "gwssh.py" and p.parent.name == "domain" for p in MAIN_FILES)
    assert any(p.name == "gwchecks.py" and p.parent.name == "gwchan" for p in MAIN_FILES)
    assert all(p.is_file() for p in MAIN_FILES), [p for p in MAIN_FILES if not p.is_file()]
    tmp = tmp_path / "probe.py"
    tmp.write_text('X = "реассерт не прошёл (🔧 Мастер восстановления)"\n', encoding="utf-8")
    assert any(OLD_NAMES["Мастер восстановления"].search(v) for v, _ in _literals(tmp))


def test_the_sshd_config_head_points_at_the_real_buttons():
    """Шапка, которую бот пишет в sshd_config хоста, говорит человеку, где
    менять порт: «раздел → кнопка». Указывает на старые названия — человек
    на хосте ищет в боте раздел и кнопку, которых нет."""
    from awgbot.bot import keyboards as kb, sections
    from awgbot.bot.roles import GATEWAY
    from awgbot.infra import sshd
    labels = {b.text for row in sections.root.keyboard(GATEWAY).inline_keyboard for b in row}
    labels |= {b.text for row in kb.gateway_ssh_kb({"new_plumbing": True}).inline_keyboard for b in row}
    head = sshd.OUR_HEAD.splitlines()[0]
    assert "«🛡 SSH-доступ»" in head and "«🅿️ Порт»" in head, head
    assert {"🛡 SSH-доступ", "🅿️ Порт"} <= labels, labels


def test_every_old_name_exception_still_points_at_a_real_string():
    hits = _old_name_hits()
    stale = [key for key in OLD_NAMES_ALLOWED
             if not any(rel == key[0] and term == key[1] and key[2] in value for rel, term, value, _ in hits)]
    assert not stale, f"исключения без строк: {stale}"


def test_the_old_name_scan_sees_handlers_and_fstrings(tmp_path):
    """Сторож: всплывашки живут в обработчиках f-строками — сканер обязан их
    видеть, иначе зелёный прогон ничего не значит."""
    tmp = tmp_path / "probe.py"
    tmp.write_text('async def h(cb, on):\n    await cb.answer(f"Доступ между подсетями {on}")\n',
                   encoding="utf-8")
    assert any(OLD_NAMES["между подсетями"].search(v) for v, _ in _literals(tmp))
    assert any(p.name == "sections.py" and p.parent.name == "settings" for p in MAIN_FILES)
    assert any(p.name == "slots.py" and p.parent.name == "routing" for p in FILES)
    # тексты уведомлений домена и атомы текста переехали из бота — скан идёт за ними
    for files in (FILES, MAIN_FILES):
        assert any(p.name == "routing.py" and p.parent.name == "notices" for p in files)
        assert any(p.name == "atoms.py" and p.parent.name == "textfmt" for p in files)


def test_terminal_strings_of_scripts_follow_the_terms():
    """Те же термины — в строках скриптов поставки, которые печатаются человеку
    (say/log/warn/die/echo/printf); комментарии не в счёт."""
    found = []
    for path in SCRIPTS:
        for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith("#") or not _SAY.match(line):
                continue
            for name, rx in TERMS.items():
                if rx.search(line):
                    found.append((path.name, i, name, line.strip()[:80]))
    assert found == [], found


def test_hardware_and_household_words_are_absent_from_living_docs_and_code():
    """«Малина» — железо конкретной установки, а не термин проекта: шлюзом может
    быть любая машина; «квартира» и «домашний» — та же история про локальную
    сеть (термины: «локальная сеть», «локальные подсети», «канал шлюза»). В живой
    документации (включая README и комментарии conf), в коде и в скриптах их
    нет (комментарии тоже); в тестах и эталонах экранов — тоже (данные
    фикстур рисуются на экранах); журнал изменений — история, его не правим;
    README называет запрещённые слова в описании этого сторожа, а сам этот
    файл — в своих шаблонах. Туда же — прежние имена гостя (§6g): «бот основы
    на резерве» и «переехавший инстанс» (слово «инстанс» само по себе живёт
    у записей mDNS)."""
    repo = REPO
    files = [p for p in (repo / "docs").glob("*.md") if p.name != "CHANGELOG.md"]
    files += [repo / "README.md"] + sorted((repo / "conf").glob("*.yaml"))
    files += sorted((repo / "awgbot").rglob("*.py")) + sorted((repo / "tools").glob("*.py"))
    files += sorted((repo / "install").glob("*.sh")) + [repo / "awg-bot.sh"]
    files += [p for p in sorted((repo / "tests").rglob("*.py")) if p.resolve() != pathlib.Path(__file__).resolve()]
    files += sorted((repo / "tests" / "screens").glob("*.txt"))
    # прежние имена гостя ищутся по всему тексту: перенос строки (и решётка
    # комментария) между словами сторожа не обманывает
    banned = re.compile(r"малин|квартир|домашн|бот[а-я]*[\s#]+основы[\s#]+на[\s#]+резерве|переехавш[а-я]*[\s#]+инстанс", re.I)
    found = []
    for p in files:
        text = p.read_text(encoding="utf-8")
        found += [f"{p.relative_to(repo)}:{text.count(chr(10), 0, m.start()) + 1}" for m in banned.finditer(text)]
    assert found == [], found


def test_screen_fixtures_do_not_use_the_word_dom():
    """Данные снимков рисуются на экранах и уходят на вычитку: подписи шлюзов
    вида «дом 1» в эталонах читаются как термин. Подписи в фикстурах —
    нейтральные («дача», «офис»); исключение — адрес-образец в подсказке
    роутера и сообщение самого прогонщика о запрете."""
    allowed = ("проспект Абая, 8", "локальная сеть — не «дом»")
    rx = TERMS["дом"]
    files = sorted((REPO / "tests" / "screens").glob("*.py")) + sorted((REPO / "tests" / "screens").glob("*.txt"))
    found = [f"{p.name}:{i}" for p in files
             for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
             if rx.search(line) and not any(a in line for a in allowed)]
    assert found == [], found
