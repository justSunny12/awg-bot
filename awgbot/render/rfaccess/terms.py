"""terms.py — слова раздела «РФ-доступ», которые говорят несколько его экранов: отказы доступа, подписи «➕ Сайт» и
«📋 Свои сайты» (кнопки панели и списка, шапка списка)."""
from __future__ import annotations

from typing import Final

from awgbot.render.panel.client import RF_NAME
from awgbot.render.textfmt.base import _e

# пользователю и гостю — без причины: почему доступа нет (отозвано, выключено, обвязка не стоит), им не говорится
UNAVAILABLE: Final = f"{RF_NAME} временно недоступен. Попробуй позже"
# администратору — причина и следующий шаг; подписи кнопок раздела «Шлюзы» — буквами, пока его слов нет
NOT_ALLOWED_ADMIN: Final = f"{RF_NAME} этому профилю не разрешён — разреши в «🛰 Шлюзы» → «👥 Кому доступен»"
ADD_SITE: Final = "➕ Сайт"
SITES: Final = "📋 Свои сайты"
CLEAR: Final = "🗑 Очистить"                 # вход в вопрос об очистке — на списке; его слова — `clear`
SHORT: Final = 60                        # адрес в строке и во всплывашке: всплывашка — до 200 знаков


def short(domain: str, limit: int = SHORT) -> str:
    return domain if len(domain) <= limit else domain[:limit - 1] + "…"


def site(domain: str) -> str:
    """Адрес в таблице списка (HTML) — по нему же подсвечиваются новые строки."""
    return f"<code>{_e(short(domain))}</code>"


__all__ = ["ADD_SITE", "CLEAR", "NOT_ALLOWED_ADMIN", "SHORT", "SITES", "UNAVAILABLE", "short", "site"]
