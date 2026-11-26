"""Сторож-потолки: знание о Telegram в агенте не растёт и не прячется за отстающим потолком.

Агент — логика и база; Telegram — адаптер канала. В агенте о Telegram свободно знают только
адаптер канала (`agent/channels/telegram/`) и идентичность (`agent/identity/`, привязки
аккаунтов). Прочие каталоги агента, где о Telegram ещё знают (имя бота, токен, вебхук, число
чата, кому слать уведомление), стоят на потолках; новое такое место — шаг назад. Считаются три вещи, по каталогу первого уровня `awgbot/agent/` (файл в самом
`agent/` — сам себе каталог):

- строки со словом «telegram» или «webhook» в любом регистре, подстрокой (код, комментарий,
  описание — всё знание); `channels/telegram/` и `identity/` не считаются;
- строки с идентификатором `tg_id` (словом: `holder_tg_id` — другое имя);
- строки с идентификатором `admin_id` в любом регистре (словом: `ADMIN_ID` и `config.ADMIN_ID`
  — да, `peer_admin_id`, `admin_id_copy` — нет).

Потолок по каталогу идёт только вниз и стоит ровно на нынешнем числе: выше — нарушение, ниже —
тоже падение с просьбой опустить потолок, иначе освободившийся запас молча съест следующее
место. Каталог без строки таблицы — ноль. Пересчитать таблицы на вершине:
`python -m tests5.arch.test_telegram_words`.

Цена ошибки: модуль, снова завязанный на Telegram, ломает шлюз без бота (агент ждёт токен,
которого нет) и тянет адаптер туда, где должен быть описатель идентичности; администратор числом
`tg_id`/`admin_id` — второй аккаунт администратора и смена аккаунта невозможны.
"""
from __future__ import annotations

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
# Строки слов считают и ссылки на модуль канала по имени (`channels.telegram`, `telegram_api`): у сборки
# ролей (`roles.py`) это большая часть счёта; знание о самом Telegram — остальное.
WORD_CEILINGS = {
    "access": 8, "backups": 31, "devices": 2, "firewall": 5, "gw": 103, "kernel": 4, "migration": 1,
    "notify": 21, "people": 1, "reserve": 415, "roles.py": 24, "routing": 1, "serve.py": 8, "slots": 25,
    "updates": 20, "users": 1, "wire": 15,
}
TG_ID_CEILINGS = {"reserve": 9}
ADMIN_ID_CEILINGS = {"reserve": 21}

KINDS = {
    "telegram/webhook": (WORDS, FREE, WORD_CEILINGS),
    "tg_id": (TG_ID, (), TG_ID_CEILINGS),
    "admin_id": (ADMIN_ID, (), ADMIN_ID_CEILINGS),
}


def counts(root: Path, rx: re.Pattern[str], free: tuple[str, ...] = ()) -> dict[str, int]:
    """Каталог первого уровня под root → число строк `*.py`, где rx нашёлся; файлы под `free` — мимо."""
    out: dict[str, int] = {}
    for path in sorted(root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(root)
        if rel.as_posix().startswith(free):
            continue
        n = sum(bool(rx.search(line)) for line in path.read_text(encoding="utf-8").splitlines())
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


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_telegram_knowledge_in_the_agent_stays_at_its_ceilings(kind):
    rx, free, ceilings = KINDS[kind]
    bad = ceiling_problems(counts(AGENT, rx, free), ceilings)
    assert not bad, (f"строки «{kind}» в агенте расходятся с потолками; Telegram — адаптер бота, модулю нужен "
                     "описатель идентичности или событие:\n" + "\n".join(bad))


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


if __name__ == "__main__":                                      # пересчёт таблиц на вершине
    for kind, (rx, free, _) in KINDS.items():
        print(kind, dict(sorted(counts(AGENT, rx, free).items())))
