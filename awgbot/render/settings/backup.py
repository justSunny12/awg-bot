"""backup.py — слова «💾 Бэкапы»: автокопия, её день и час, куда она уходит и шлюзы, чьи настройки в копии не свежие.
Без ключевой фразы копий нет вовсе — экран тогда говорит только это.

Слова ключевой фразы — `phrase.py`, слова копий в событиях и подписи файла — `render/backup.py`."""
from __future__ import annotations

from typing import Final

from awgbot.render.settings import terms
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e

AUTO: Final = "💾 Автокопия"
AUTO_SAID: Final = "Автокопия"           # всплывашка тумблера: «Автокопия: вкл»
WHEN: Final = rich.NEST + "день и час"
WHERE: Final = rich.NEST + "куда"
TO_CHAT: Final = "в этот чат"
TO_MAIL: Final = "на e-mail"
MAKE_NOW: Final = "💾 Сделать сейчас"
RESTORE: Final = rich.para("Восстановить — пришли сюда файл копии (.tgz.enc)")

OUTDATED: Final = "⚠️ в копию не попадает: другая линия выпуска — обнови агент шлюза"
WAITING: Final = "🟡 настройки ещё не приходили — придут, когда шлюз выйдет на связь"

WHEN_ASK: Final = "День и час автокопии"
WHEN_HINT: Final = "Пришли день месяца (1–28) и час (0–23) через пробел, например <code>5 3</code> — 5-е число, 03:00"
# переспрос идёт простым текстом (строка отказа экранируется показом): пример — без разметки
WHEN_BAD: Final = "Нужны два числа: день 1–28 и час 0–23, например 1 12"

NOTE: Final = ("Ключевую фразу знаешь только ты: храни её вне сервера — без неё копию не открыть. Бот её не показывает.\n"
               "Смена фразы не перешифровывает старые копии: из чата открываются только копии с нынешней фразой, "
               "с прежней — в терминале сервера, <code>sudo awg-bot restore &lt;файл&gt;</code>. Не теряй прежнюю "
               "фразу, пока такие копии нужны.\n"
               "Настройки и ключи линков шлюзов — в той же копии")


def no_phrase(gateways: bool) -> str:
    """Без фразы копий нет: чьи ключи в копии — устройств, а со шлюзами и их линков."""
    keys = "устройств и линков шлюзов" if gateways else "устройств"
    return rich.para("⚠️ <b>Ключевая фраза не задана — копии не делаются</b>",
                     f"В копии ключи {keys}, без шифрования она не уходит")


def when(day: int, hour: int) -> str:
    """«5-е число, 03:00» — строка экрана и «сейчас» приглашения."""
    return f"{day}-е число, {terms.hour(hour)}"


def channel_said(word: str) -> str:
    """Всплывашка выбора канала по новому слову."""
    return f"Копии — {TO_MAIL if word == 'email' else TO_CHAT}"


def gateway(name: str, label: str) -> str:
    """Подпись строки шлюза: `name` — уже HTML (имя-дверь на карточку), подпись места — из чужих рук."""
    return f"🛰 {name}" + (f" ({_e(label)})" if label else "")


def offline(seen: str, keep: str) -> str:
    """Шлюз не на связи: с какого момента и на какой момент его настройки в копии; чего не узнать — того не названо."""
    return "🟡 не на связи" + (f" с {_e(seen)}" if seen else "") + (f", в копии настройки на {_e(keep)}" if keep else "")


__all__ = ["AUTO", "AUTO_SAID", "MAKE_NOW", "NOTE", "OUTDATED", "RESTORE", "TO_CHAT", "TO_MAIL", "WAITING", "WHEN",
           "WHEN_ASK", "WHEN_BAD", "WHEN_HINT", "WHERE", "channel_said", "gateway", "no_phrase", "offline", "when"]
