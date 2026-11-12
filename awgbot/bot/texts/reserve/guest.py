"""guest.py — тексты гостя: первая строка
главной админа (Т-РГ1), всплывашка недоступного раздела (Т-РГ2), «⚙️
Настройки» на резерве (Т-РГ3), конфигурация старого устройства (Т-РГ4),
надзор вебхука (Т-РУ19 основе)."""
from __future__ import annotations

from awgbot.util.textfmt.base import details

from ..fmt import _e
from .common import _n, _when

from awgbot.domain.services.reserve.guest import DEVICE_CONFIG_LATER, GUEST_REFUSED

UNAVAILABLE = GUEST_REFUSED                         # Т-РГ2
__all__ = ["UNAVAILABLE", "DEVICE_CONFIG_LATER", "main_line", "primary_line", "settings_text", "card_text",
           "webhook_stalled", "webhook_restored"]
SETTINGS_ABOUT = ("Бот работает на резерве {name} — настройки сервера, шлюзы, резервные копии и обновления вернутся "
                  "вместе с пользователями")

_REASONS = {
    "dead": "сервер AWG не отвечает",
    "button": "ты перевёл пользователей кнопкой",
    "rf": "сервер AWG недоступен из РФ",
    "code": "переключён вручную по твоему аварийному коду",
}


def main_line(d: dict) -> str:
    """Т-РГ1: «🛟 Работаю на резерве «Beta» с 03:12 — сервер AWG не отвечает»;
    основа снова в строю — подсказка, где рычаг возврата (рычаг «по кнопке»)."""
    name = _n(d.get("name") or "резерв")
    since = _when(d.get("since") or "")
    head = f"🛟 Работаю на резерве {name}" + (f" с {since}" if since else "")
    primary = d.get("primary") or {}
    if primary.get("status") == "alive" and d.get("return") == "button":
        return head + " · сервер AWG снова в строю — «⚙️ Настройки» → «🛟 Резерв» → «↩️ Вернуть пользователей»"
    reason = _REASONS.get(str(d.get("reason") or ""), "")
    return head + (f" — {reason.format(name=name)}" if reason else "")


def primary_line(d: dict) -> str:
    """Строка сервера основы в Т-РГ3: по состоянию, которое знает резерв."""
    own = _n(d.get("own_name") or "сервер")
    name = _n(d.get("name") or "резерв")
    primary = d.get("primary") or {}
    st, since = str(primary.get("status") or ""), _when(primary.get("since") or "")
    tail = f" с {since}" if since else ""
    if st == "alive":
        return f"сервер AWG {own}: 🟢 на связи"
    if st == "rf":
        return f"сервер AWG {own}: 🚫 недоступен из РФ{tail} — {name} его видит, шлюзы нет"
    if st == "dead":
        return f"сервер AWG {own}: 🔴 не отвечает{tail}"
    return f"сервер AWG {own}: состояние неизвестно"


def settings_text(d: dict) -> str:
    """Т-РГ3: «⚙️ Настройки» на резерве — одна карточка резерва."""
    from awgbot.bot import ui
    name = _n(d.get("name") or "резерв")
    since = _when(d.get("since") or "")
    card = f"🛟 <b>Резерв {name}</b> 🟢 несёт нагрузку" + (f" с {since}" if since else "")
    return "\n\n".join([ui.head("⚙️ Настройки"), SETTINGS_ABOUT.format(name=name),
                        card + "\n" + details(primary_line(d))])


def card_text(d: dict) -> str:
    """Карточка «🛟 Резерв» на резерве: та же, что в Т-РГ3, плюс число устройств на связи."""
    name = _n(d.get("name") or "резерв")
    since = _when(d.get("since") or "")
    lines = [f"🛟 <b>Резерв {name}</b> 🟢 несёт нагрузку" + (f" с {since}" if since else "")]
    rows = [primary_line(d)]
    online = int(d.get("online") or 0)
    if online:
        rows.append(f"на связи здесь: {online}")
    q = d.get("quorum") or {}
    if q and "y" in q:                                        # Т-К1: голоса о боте здесь (гость — лидер)
        rows.append(f"🗳 Бот здесь видят {int(q['y'])} из {int(q['v'])} — пользователи вернутся сами, если не увидят {int(q.get('t') or 0)}")
    elif d.get("quorum_phase") == "waiting":                  # Т-К1б: состав ещё не пришёл — решений нет
        rows.append("🗳 Жду состав голосующих от бота резерва — бот не обрабатывает запросы")
    lines.append(details("\n".join(rows)))
    return "\n".join(lines)


def return_dialog(d: dict) -> str:
    """Т-Р11: вернуть пользователей на основу (из гостя)."""
    own, name = _n(d.get("own_name") or "сервер"), _n(d.get("name") or "резерв")
    since = _when((d.get("primary") or {}).get("since") or "")
    rec = ""
    if d.get("record") and d.get("own_ip"):
        rec = f"; запись <code>{_e(d['record'])}</code> вернётся на <code>{_e(d['own_ip'])}</code>"
    return (f"↩️ <b>Вернуть пользователей на {own}?</b>\n\n"
            f"Сервер {own} в строю" + (f" с {since}" if since else "") + f". Бот вернётся туда же, всё, что изменилось "
            f"здесь, — тоже{rec}. Устройства, которые ещё ходят через {name}, он будет пересылать на {own}, пока они не "
            "переподключатся, — у каждого связь прервётся на секунды")


def moved_here(d: dict) -> str:
    """Администратору основы в чат его бота, который теперь отвечает с резерва: пользователи и
    бот переехали не его кнопкой — почему, с какого момента и как вернуть. Пусто — говорить не
    о чем (переезд кнопкой: он нажал её сам)."""
    reason = str(d.get("reason") or "")
    if reason == "button":
        return ""
    own, name = _n(d.get("own_name") or "сервер"), _n(d.get("name") or "резерв")
    since = _when(d.get("since") or "")
    at = f" с {since}" if since else ""
    why = {"rf": f"{own} стал недоступен из РФ — его шлюзы его не видели, а {name} видел",
           "code": f"по твоему аварийному коду: {own} и его шлюзы не отвечали",
           }.get(reason, f"{own} не отвечал ни {name}, ни своим шлюзам")
    return (f"🛟 Пользователи и бот {own} работают на {name}{at}: {why}.\n\n"
            f"Когда {own} снова в строю, пользователи вернутся сами или кнопкой: «⚙️ Настройки» → «🛟 Резерв» → "
            "«↩️ Вернуть пользователей»")


def webhook_stalled(reserve_name: str, since: str, error: str) -> str:
    """Т-РУ19 основе (в её чат на резерве): Telegram не доставляет обновления."""
    return (f"⚠️ Telegram не доставляет обновления твоего бота на {_n(reserve_name)} с {_when(since)}: "
            f"<code>{_e(error)}</code> — ответы задерживаются, Telegram хранит сообщения сутки; администратор "
            f"{_n(reserve_name)} знает")


def webhook_restored(reserve_name: str) -> str:
    return f"🟢 Доставка на {_n(reserve_name)} восстановлена"
