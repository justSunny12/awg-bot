"""Сторож-потолки: знание о Telegram в агенте не растёт и не прячется за отстающим потолком.

Агент — логика и база; Telegram — адаптер бота. В агенте о Telegram свободно знают только
адаптер канала (`agent/channels/telegram/`) и идентичность (`agent/identity/`, привязки
аккаунтов). Во всех прочих каталогах агента тела, перенесённые из прежнего слоя как есть, ещё
знают о Telegram — имя бота, токен, вебхук, число чата, кому слать уведомление; новое такое
место — шаг назад. Считаются три вещи, по каталогу первого уровня `awgbot/agent/` (файл в самом
`agent/` — сам себе каталог):

- строки со словом «telegram» или «webhook» в любом регистре, подстрокой (код, комментарий,
  описание — всё знание); `channels/telegram/` и `identity/` не считаются;
- строки с идентификатором `tg_id` (словом: `holder_tg_id` — другое имя);
- строки с идентификатором `admin_id` в любом регистре (словом: `ADMIN_ID` и `config.ADMIN_ID`
  — да, `peer_admin_id`, `admin_id_copy` — нет).

Потолок по каталогу идёт только вниз и стоит ровно на нынешнем числе: выше — нарушение, ниже —
тоже падение с просьбой опустить потолок, иначе освободившийся запас молча съест следующее
место. Каталог без строки таблицы — ноль. Пересчитать таблицы на вершине:
`python -m tests.unit.test_arch_telegram_words`.

Цена ошибки: модуль, снова завязанный на Telegram, ломает шлюз без бота (агент ждёт токен,
которого нет) и тянет адаптер туда, где должен быть описатель идентичности; администратор числом
`tg_id`/`admin_id` — второй аккаунт администратора и смена аккаунта невозможны.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.archkit import PKG

pytestmark = pytest.mark.unit

AGENT = PKG / "agent"
# где агенту знать о Telegram можно (только для слов; числа считаются везде)
FREE = ("channels/telegram/", "identity/")

WORDS = re.compile(r"telegram|webhook", re.I)
TG_ID = re.compile(r"\btg_id\b", re.I)
ADMIN_ID = re.compile(r"\badmin_id\b", re.I)

# каталог первого уровня агента → потолок строк; только вниз, ровно по нынешнему числу.
# gw: новая форма канала назвала на шлюзе раздел бота и привязки администратора, сторона резерва на
# шлюзе переехала телом как есть (уведомления шлюза и голос о сервере называют канал).
# reserve: тела пары, гостя и пульта перенесены как есть — вебхук и право отвечать в Telegram там
# и живут, пока пара не говорит с адаптером через событие.
# reserve 166 → 173: места переезда, решавшие «чей канал» сами, теперь зовут модуль канала — строки его
# подключения и пояснения у вызовов называют канал; уйдут вместе с прежними телами переезда.
# reserve 173 → 185 (и tg_id 91 → 97, admin_id 99 → 101): хранилище пары и операторы журнала пары переехали
# в agent/reserve из прежнего слоя (infra/db, util) как есть — привязка Telegram администратора второго
# сервера и правила общих строк в описаниях; знание то же, сменилось место.
# reserve 185 → 182: у рычага возврата сняты прежние имена порогов вебхука — их читает модуль канала.
# reserve 182 → 183: перечень полей эпизода основы (move/outbound_episode) называет поле отметки «слово канала —
# остаток» (`webhook_rem_ts`) с причиной; знание то же, имя поля.
# reserve 180 → 181: рычаг «вернуть без резерва» стал действием модуля резерва — вторую проверку рычага
# (тело `reserve_force_webhook_check`, прежним именем) зовёт операция, а не обработчик бота; знание то же,
# сменилось место.
# devices 2 → 3, users 1 → 5 (и tg_id: devices 0 → 6, users 0 → 14): выборки прежнего слоя базы с
# аккаунтом основной привязки участника (профиль одной строкой, держатель и владелец устройства, адресаты
# объявлений, условие «профиль администратора» номером аккаунта) переехали в хранилища модулей тем же
# текстом; знание то же, сменилось место.
# serve.py 0 → 1: класс вызывающего `bot` у диспетчера агента — правило, какого актора он вправе назвать
# (`telegram:` — привязка аккаунта чата); одна строка правила, прочее о классе — без слова.
# access 12 → 13: политика открыла боту чтения входа (ограждение, пульт) и запись имени аккаунта только
# через поставщика чата — одна строка набора поставщиков, записи политики ссылаются на неё.
# server.py 0 → 1: модули людей (подписки, блокировки, трафик, профили, устройства) говорят людям сами, и
# правило прежних мест выпуска «у кого аккаунта в чате нет, тому и прежде не писали» переехало к ним
# вместе с выпуском; привязку поставщика чата у участника профиля спрашивает один порт сборки — одна строка.
WORD_CEILINGS = {
    "access": 13, "backups": 21, "devices": 3, "firewall": 4, "gw": 38, "kernel": 23, "migration": 3,
    "models.py": 1, "notify": 4, "reserve": 181, "routing": 2, "serve.py": 1, "server.py": 1, "slots": 13,
    "updates": 6, "users": 5,
}
# reserve 90 → 91: новое уведомление администратору — привязки администратора второго сервера оказались
# здесь у разных людей (пара называет администратора описателем идентичности); уйдёт событием каталога.
# reserve 97 → 98 (и admin_id 100 → 101): гость, остановленный `back` основы дома, не перенёс хвост из
# открытия, а сводки отметки С9 нет — строка о неприменённых правках отдельным уведомлением администратору
# (evt_reserveJournal_tail_replaced, c9); уйдёт событием каталога вместе с прочими сводками хвоста.
# reserve 98 → 99 (и admin_id 101 → 102): просьба сменить запись «вручную» после возврата без резерва —
# отдельным уведомлением администратору со звуком (evt_reserveSwitch_dns_record_manual_needed, forced).
TG_ID_CEILINGS = {
    "access_cache.py": 1, "backups": 1, "devices": 6, "kernel": 9, "migration": 1, "models.py": 1,
    "reserve": 15, "routing": 1, "users": 14,
}
ADMIN_ID_CEILINGS = {
    "backups": 13, "gw": 7, "kernel": 12, "reserve": 29, "routing": 1, "slots": 4,
}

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
