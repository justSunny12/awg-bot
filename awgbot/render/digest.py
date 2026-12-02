"""digest.py — слова сводки после простоя интерфейса.

Интерфейс молчал (бот не работал, канал не отвечал), и несрочных событий одному
адресату накопилось много: вместо десятков сообщений подряд он получает одно —
сколько событий и о чём (по группам). Срочные в сводку не входят: они идут по
одному. Сами события остаются в журнале событий агента — их показывает команда
терминала.
"""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.render.units import plural_ru
from awgbot.render.words import esc

# группа сводки (область каталога или её `digest`) → как её назвать человеку
GROUPS: Final[Mapping[str, str]] = {
    "subscription": "Подписки", "traffic": "Трафик", "profile": "Профили", "device": "Устройства",
    "interface": "Интерфейс AWG", "firewall": "Файервол", "gateway": "Шлюзы", "regionalRouting": "РФ-доступ",
    "lan": "Локальные подсети", "dns": "DNS", "softwareUpdate": "Обновления", "backup": "Бэкапы",
    "migration": "Переезд профилей", "channel": "Канал Telegram",
    "health": "Здоровье", "service": "Сервис",
}
OTHER: Final = "Прочее"
EVENTS: Final = ("событие", "события", "событий")
LIST_COMMAND: Final = "sudo awg-bot events --last {n}"


def lines(groups: Mapping[str, int]) -> list[tuple[str, int]]:
    """Строки сводки: название группы и число, по убыванию числа; незнакомые группы — вместе."""
    named: dict[str, int] = {}
    for group, n in groups.items():
        name = GROUPS.get(group, OTHER)
        named[name] = named.get(name, 0) + int(n)
    return sorted(named.items(), key=lambda row: (-row[1], row[0]))


ADMIN: Final = "admin"


def marked(groups: Mapping[str, int], mailed: int = 0, role: str = "") -> str:
    """Сводка размеченным текстом. Строка с командой терминала — только администратору: у остальных
    доступа к терминалу хоста нет; роль не названа — строки нет (команду не показываем тому, чья роль
    неизвестна)."""
    total = sum(int(n) for n in groups.values())
    out = [f"📬 Пока бот не был на связи, накопилось {total} {plural_ru(total, *EVENTS)}"]
    out += [f"• {esc(name)} — {n}" for name, n in lines(groups)]
    if mailed:
        out.append(f"Письмом уже ушло: {mailed}")
    if role == ADMIN:
        out.append("Список: <code>" + esc(LIST_COMMAND.format(n=total)) + "</code>")
    return "\n".join(out)


def plain(groups: Mapping[str, int], mailed: int = 0) -> str:
    """Та же сводка простым текстом (письмо, терминал) — для администратора, со строкой команды."""
    from awgbot.render.events import plain as to_plain
    return to_plain(marked(groups, mailed, ADMIN))
