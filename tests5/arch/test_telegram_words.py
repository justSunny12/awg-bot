"""Сторож-потолки: знание о Telegram в агенте не растёт и не прячется за отстающим потолком.

Агент — логика и база; Telegram — адаптер канала. В агенте о Telegram свободно знают только
адаптер канала (`agent/channels/telegram/`) и идентичность (`agent/identity/`, привязки
аккаунтов). В прочих каталогах агента остаётся словарь — названия, без которых модуль не скажет,
о каком канале речь: имя входа и привязки `telegram:<номер>`, чтение адаптера канала
(`adapter()`), канал доставки копии `telegram | email`, поставщик в проводе. Механики Bot API
(как устроен сам Telegram) вне модуля канала нет, кроме предела файла из чата: он один — в
проводе передачи копии (`wire/gwchan/relay.py`, `MAX_BYTES`). Словарь стоит на потолках: новое
такое место — шаг назад или правка потолка с доводом. Считаются строки со словом «telegram» или
«webhook» в любом регистре, подстрокой (код, комментарий, описание — всё знание), по каталогу первого
уровня `awgbot/agent/` (файл в самом `agent/` — сам себе каталог); `channels/telegram/` и `identity/`
не считаются.

Администратора числом Telegram в агенте нет нигде, в том числе в адаптере канала и в идентичности:
ни одной строки с идентификатором `tg_id` (словом: `holder_tg_id` — другое имя) и с идентификатором
`admin_id` в любом регистре (словом: `ADMIN_ID` и `config.ADMIN_ID` — да, `peer_admin_id`,
`admin_id_copy` — нет).

Сборка ролей (пакет `agent/roles/`) — место, где адаптер канала получает исполнителей: назвать модуль
канала по пути и передать его договор потребителю — её работа, а не знание о Telegram. Поэтому у
файлов сборки (и только у них) слова не считаются в импорте модуля канала
(`awgbot.agent.channels.telegram…`), в именах, которые этот импорт привязал, в именах аргументов
сборки модуля (`<модуль>_build.build(telegram=…)` — имя выбрал модуль-потребитель, то же слово уже
считается в его `build.py`) и в локальных именах, равных им (`telegram = telegram_build.build(…)`,
`telegram.api`); прочие слова той же строки — считаются: имя строкой, другое имя, аргумент вызова, который
не сборка модуля.

Провод агента (`agent/serve.py`) ставит исполнение порта модуля канала, когда бот подключился, и зовёт у модуля
канала «бот на связи»: импорт договора модуля канала и привязанные им имена у него тоже не в счёт — это его работа.
Имена аргументов сборок у провода в счёт: сборок он не зовёт. Прочие слова — как везде.

Потолок по каталогу идёт только вниз и стоит ровно на нынешнем числе: выше — нарушение, ниже —
тоже падение с просьбой опустить потолок, иначе освободившийся запас молча съест следующее
место. Каталог без строки таблицы — ноль. Пересчитать таблицу на вершине:
`python -m tests5.arch.test_telegram_words`.

Цена ошибки: модуль, снова завязанный на Telegram, ломает шлюз, чей бот не работает (агент ждёт
Telegram, который не отвечает) и тянет адаптер туда, где должен быть описатель идентичности; администратор числом
`tg_id`/`admin_id` — второй аккаунт администратора и смена аккаунта невозможны.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from tests5.kit.arch import PKG


AGENT = PKG / "agent"
# где агенту знать о Telegram можно (только для слов; числа считаются везде)
FREE = ("channels/telegram/", "identity/")

WORDS = re.compile(r"telegram|webhook", re.I)
TG_ID = re.compile(r"\btg_id\b", re.I)
ADMIN_ID = re.compile(r"\badmin_id\b", re.I)

# каталог первого уровня агента → потолок строк; только вниз, ровно по нынешнему числу.
# У сборки ролей (`roles/`) импорт модуля канала, привязанные им имена, имена аргументов сборок модулей и равные
# им локальные имена не в счёт; остальное — имя модуля строкой (`"channels.telegram"`), имя адаптера и слово в описании.
# У провода (`serve.py`) не в счёт импорт договора модуля канала и привязанные им имена.
# `gw` +1: вызов агента шлюза через сервер сверяет актора по привязке участника и называет её поставщика одной
# постоянной (`gw/calls/model.py::PERSON`) — словарь, без механики Bot API.
WORD_CEILINGS = {
    "access": 7, "backups": 26, "devices": 2, "gw": 41, "kernel": 4, "migration": 1,
    "notify": 19, "people": 1, "roles": 4, "routing": 1, "serve.py": 5, "slots": 18,
    "updates": 19, "users": 1, "wire": 2,
}


ASSEMBLY_DIR = "roles/"                        # сборка ролей: пакет, путь от `awgbot/agent/`
WIRE_FILE = "serve.py"                        # провод агента: ставит исполнение порта модуля канала
CHANNEL = "awgbot.agent.channels.telegram"


def _builds(tree: ast.AST) -> set[str]:
    """Имена, которые импорт привязал к сборке модуля агента (`from awgbot.agent.<модуль> import build as …`,
    `import awgbot.agent.<модуль>.build as …`)."""
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and (node.module or "").startswith("awgbot.agent."):
            out |= {a.asname or a.name for a in node.names if a.name == "build"}
        elif isinstance(node, ast.Import):
            out |= {a.asname for a in node.names
                    if a.asname and a.name.startswith("awgbot.agent.") and a.name.endswith(".build")}
    return out


def _passed(tree: ast.AST) -> tuple[set[str], list[tuple[int, int, int]]]:
    """Имена аргументов сборок модулей (`<модуль>_build.build(имя=…)`, где `<модуль>_build` привязан импортом сборки
    модуля агента; `.build` у любого другого объекта — не сборка) и места (строка, начало, конец в байтах UTF-8 — так
    `ast` считает столбцы) этих аргументов и равных им имён (`ast.Name`) по всему файлу."""
    builds = _builds(tree)
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr == "build" and isinstance(n.func.value, ast.Name) and n.func.value.id in builds]
    passed = {k.arg for c in calls for k in c.keywords if k.arg}
    spans = [(k.lineno, k.col_offset, k.col_offset + len(k.arg.encode())) for c in calls for k in c.keywords
             if k.arg]
    spans += [(n.lineno, n.col_offset, n.end_col_offset or n.col_offset) for n in ast.walk(tree)
              if isinstance(n, ast.Name) and n.id in passed]
    return passed, spans


def assembly_lines(src: str) -> list[str]:
    """Строки файла сборки без того, что называет модуль канала: строки его импорта — пустые,
    привязанные импортом имена, имена аргументов сборок модулей и равные им локальные имена вырезаны
    из остальных строк."""
    tree = ast.parse(src)
    lines = src.splitlines()
    _, spans = _passed(tree)
    raw = [ln.encode() for ln in lines]
    for lineno, start, end in sorted(spans, key=lambda s: (s[0], -s[1])):  # с конца строки — места не съезжают
        b = raw[lineno - 1]
        raw[lineno - 1] = b[:start] + b" " * (end - start) + b[end:]
    return _without_channel_import(tree, [b.decode() for b in raw])


def wire_lines(src: str) -> list[str]:
    """Строки провода агента без импорта модуля канала и привязанных им имён; имена аргументов — как есть."""
    return _without_channel_import(ast.parse(src), src.splitlines())


def _without_channel_import(tree: ast.AST, lines: list[str]) -> list[str]:
    """Строки импорта модуля канала — пустые, привязанные им имена вырезаны из остальных строк."""
    bound: set[str] = set()
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.ImportFrom) and node.level == 0 and (node.module or "").startswith(CHANNEL):
            names = [a.asname or a.name for a in node.names]
        elif isinstance(node, ast.Import):
            names = [a.asname or a.name.partition(".")[0] for a in node.names if a.name.startswith(CHANNEL)]
        if names:
            bound |= set(names)
            for k in range(node.lineno - 1, node.end_lineno or node.lineno):
                lines[k] = ""
    if bound:
        rx = re.compile(r"\b(?:" + "|".join(map(re.escape, sorted(bound, key=len, reverse=True))) + r")\b")
        lines = [rx.sub("", ln) for ln in lines]
    return lines


def counts(root: Path, rx: re.Pattern[str], free: tuple[str, ...] = ()) -> dict[str, int]:
    """Каталог первого уровня под root → число строк `*.py`, где rx нашёлся; файлы под `free` — мимо;
    у файлов сборки — без называния модуля канала (`assembly_lines`), у провода — без импорта его договора
    (`wire_lines`)."""
    out: dict[str, int] = {}
    for path in sorted(root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(root)
        if rel.as_posix().startswith(free):
            continue
        src = path.read_text(encoding="utf-8")
        if rel.as_posix().startswith(ASSEMBLY_DIR):
            lines = assembly_lines(src)
        elif rel.as_posix() == WIRE_FILE:
            lines = wire_lines(src)
        else:
            lines = src.splitlines()
        n = sum(bool(rx.search(line)) for line in lines)
        if n:
            out[rel.parts[0]] = out.get(rel.parts[0], 0) + n
    return out


def ceiling_problems(found: dict[str, int], ceilings: dict[str, int]) -> list[str]:
    """Расхождения счёта с потолками: выше — нарушение, ниже — потолок отстал."""
    out = []
    for unit in sorted(set(found) | set(ceilings)):
        n, top = found.get(unit, 0), ceilings.get(unit, 0)
        if n > top:
            out.append(f"agent/{unit}: {n} при потолке {top} — только вниз")
        elif n < top:
            out.append(f"agent/{unit}: {n} при потолке {top} — опусти потолок до {n}"
                       + (" (убери строку таблицы)" if n == 0 else ""))
    return out


def test_telegram_words_in_the_agent_stay_at_their_ceilings():
    bad = ceiling_problems(counts(AGENT, WORDS, FREE), WORD_CEILINGS)
    assert not bad, ("строки «telegram/webhook» в агенте расходятся с потолками; Telegram — адаптер бота, модулю "
                     "нужен описатель идентичности или событие:\n" + "\n".join(bad))


@pytest.mark.parametrize("rx", [TG_ID, ADMIN_ID], ids=["tg_id", "admin_id"])
def test_the_agent_holds_no_telegram_number_of_the_administrator(rx):
    found = counts(AGENT, rx)
    assert found == {}, (f"строки «{rx.pattern}» в агенте — администратор числом Telegram; модулю нужен описатель "
                         f"идентичности или событие: {found}")


def test_the_walk_sees_the_files_of_the_agent():
    """Сторож не зелёный по пустоте: файлов агента — сотни, строки со словами находятся."""
    assert sum(1 for p in AGENT.rglob("*.py") if "__pycache__" not in p.parts) >= 500
    assert sum(counts(AGENT, WORDS, FREE).values()) >= 100


# ── самопроверка на подложенном агенте ──────────────────────────────────────

def _plant(root: Path) -> None:
    (root / "channels" / "telegram").mkdir(parents=True)
    (root / "identity").mkdir()
    (root / "slots" / "sub").mkdir(parents=True)
    (root / "channels" / "__init__.py").write_text("# Telegram-адаптер — ниже\n", encoding="utf-8")
    (root / "channels" / "telegram" / "bot.py").write_text(
        "TELEGRAM = 1\nwebhook = 2\nchat = tg_id\n", encoding="utf-8")
    (root / "identity" / "links.py").write_text("# telegram-аккаунт\nx = config.ADMIN_ID\n", encoding="utf-8")
    (root / "slots" / "a.py").write_text(
        "# Telegram и telegram в одной строке\n"
        "setWebhook = 1\n"
        "x = holder_tg_id\n"
        "y = tg_id + friend_tg_id\n"
        "z = peer_admin_id\n"
        "w = admin_id_copy\n"
        "if uid == config.ADMIN_ID or uid == admin_id: pass\n", encoding="utf-8")
    (root / "slots" / "sub" / "b.py").write_text(
        "from aiogram.exceptions import TelegramUnauthorizedError\nTG_ID = _admin_id\n", encoding="utf-8")
    (root / "slots" / "notes.txt").write_text("telegram tg_id admin_id\n", encoding="utf-8")
    (root / "models.py").write_text("ADMIN_ID = 0\n", encoding="utf-8")


def test_the_counts_see_planted_lines_once_and_skip_the_free_zones(tmp_path):
    _plant(tmp_path)
    assert counts(tmp_path, WORDS, FREE) == {"channels": 1, "slots": 3}, \
        "слова: строка — один раз в любом регистре, свободные зоны и не-python мимо"
    assert counts(tmp_path, TG_ID) == {"channels": 1, "slots": 2}, \
        "tg_id: словом и без учёта регистра; holder_tg_id и friend_tg_id — другие имена"
    assert counts(tmp_path, ADMIN_ID) == {"identity": 1, "models.py": 1, "slots": 1}, \
        "admin_id: ADMIN_ID и config.ADMIN_ID — да, peer_admin_id, admin_id_copy, _admin_id — нет"


def test_a_planted_overflow_and_a_lagging_ceiling_both_fail(tmp_path):
    _plant(tmp_path)
    found = counts(tmp_path, WORDS, FREE)                        # {"channels": 1, "slots": 3}
    assert ceiling_problems(found, {"channels": 1, "slots": 3}) == []
    over = ceiling_problems(found, {"channels": 1, "slots": 2})
    assert over == ["agent/slots: 3 при потолке 2 — только вниз"], over
    lag = ceiling_problems(found, {"channels": 1, "slots": 5, "gone": 2})
    assert lag == ["agent/gone: 0 при потолке 2 — опусти потолок до 0 (убери строку таблицы)",
                   "agent/slots: 3 при потолке 5 — опусти потолок до 3"], lag
    unlisted = ceiling_problems(found, {"slots": 3})
    assert unlisted == ["agent/channels: 1 при потолке 0 — только вниз"], "каталог без строки таблицы — ноль"


_ASSEMBLY = ("from awgbot.agent.channels.telegram import api as telegram_api,\\\n"
             "    build as telegram_build\n"
             "x = telegram_build.build(api=telegram_api)\n"
             "y = 'telegram'\n"
             "telegram = 1\n")


def test_the_channel_import_in_the_assembly_does_not_count(tmp_path):
    """Сборка называет модуль канала по пути — не в счёт; слово в строке или в другом имени — в счёт."""
    (tmp_path / "roles").mkdir()
    for name in ("__init__.py", "gateway.py"):
        (tmp_path / "roles" / name).write_text(_ASSEMBLY, encoding="utf-8")
    assert counts(tmp_path, WORDS) == {"roles": 4}, "в счёт только строка со словом и имя вне импорта"


_PASSING = ("from awgbot.agent.channels.telegram import build as telegram_build\n"
            "from awgbot.agent.updates import build as updates_build\n"
            "telegram = telegram_build.build(base)                   # канал по имени аргумента\n"
            "updates = updates_build.build(base, telegram=telegram.api)\n"
            "send(telegram=telegram.api)\n"
            "bot_telegram = updates.api\n"
            "z = updates_build.build(base, slots='telegram')\n")


def test_build_argument_names_in_the_assembly_do_not_count_and_the_rest_does(tmp_path):
    """Имя аргумента сборки модуля и равное ему локальное имя — не в счёт; тот же аргумент не у сборки модуля,
    другое имя и слово строкой — в счёт."""
    (tmp_path / "roles").mkdir()
    (tmp_path / "roles" / "server.py").write_text(_PASSING, encoding="utf-8")
    lines = assembly_lines(_PASSING)
    assert [bool(WORDS.search(ln)) for ln in lines] == [False, False, False, False, True, True, True], lines
    assert counts(tmp_path, WORDS) == {"roles": 3}


def test_a_build_call_on_an_object_that_is_not_a_module_build_counts(tmp_path):
    """`.build(…)` у объекта, который импорт не привязал к сборке модуля агента, — не сборка: имя его аргумента и
    равное ему локальное имя — в счёт."""
    src = ("from awgbot.agent.updates import build as updates_build\n"
           "factory.build(telegram=1)\n"
           "x = telegram\n"
           "updates_build.build(base, slots=1)\n")
    assert [bool(WORDS.search(ln)) for ln in assembly_lines(src)] == [False, True, True, False]


def test_build_argument_names_outside_the_assembly_count(tmp_path):
    (tmp_path / "slots").mkdir()
    (tmp_path / "slots" / "a.py").write_text(_PASSING, encoding="utf-8")
    assert counts(tmp_path, WORDS) == {"slots": 6}, "вне сборки имя аргумента канала — знание о Telegram"


def test_a_local_name_without_a_build_argument_of_that_name_counts(tmp_path):
    """Локальное имя не в счёт только тогда, когда сборка модуля принимает аргумент с тем же именем."""
    (tmp_path / "roles").mkdir()
    (tmp_path / "roles" / "server.py").write_text("telegram = 1\nx = make(telegram=telegram)\n", encoding="utf-8")
    assert counts(tmp_path, WORDS) == {"roles": 2}


_WIRE = ("from awgbot.agent.channels.telegram import api as telegram_api\n"
         "ui: Plug[telegram_api.Ui] = Plug(None)\n"
         "x = built.of('channels.telegram')\n"
         "ACTORS = ('telegram:',)\n"
         "telegram = 1\n"
         "send(telegram=telegram_api)\n")


def test_the_channel_import_in_the_wire_does_not_count_and_the_rest_does(tmp_path):
    """Провод: импорт договора модуля канала и привязанное им имя — не в счёт; имя модуля строкой, актор,
    локальное имя и имя аргумента — в счёт (сборок провод не зовёт)."""
    (tmp_path / "serve.py").write_text(_WIRE, encoding="utf-8")
    assert [bool(WORDS.search(ln)) for ln in wire_lines(_WIRE)] == [False, False, True, True, True, True]
    assert counts(tmp_path, WORDS) == {"serve.py": 4}


def test_the_wire_rule_is_only_for_the_wire_file(tmp_path):
    """Тот же текст в другом файле самого `agent/` — всё в счёт."""
    (tmp_path / "acks.py").write_text(_WIRE, encoding="utf-8")
    assert counts(tmp_path, WORDS) == {"acks.py": 6}


def test_the_same_import_in_a_plain_module_counts(tmp_path):
    (tmp_path / "slots").mkdir()
    (tmp_path / "slots" / "a.py").write_text(_ASSEMBLY, encoding="utf-8")
    assert counts(tmp_path, WORDS) == {"slots": 5}, "вне сборки импорт модуля канала — знание о Telegram"


if __name__ == "__main__":                                      # пересчёт таблицы на вершине
    print("telegram/webhook", dict(sorted(counts(AGENT, WORDS, FREE).items())))
