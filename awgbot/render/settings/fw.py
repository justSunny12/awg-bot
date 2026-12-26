"""fw.py — слова «🛡 SSH-доступ»: порт входа, кому открыт вход из туннеля и снаружи, список адресов и почему чего-то сейчас не
сменить. Слова о порте, фильтре и списке — без «сервера»: тот же вход есть у шлюза (`bot/inbound.py`), и его отказы —
здесь же. Чего не узнать, сказано словами: «не узнать» не выглядит как «всё хорошо». Отказы — простым текстом:
экранирует их показ."""
from __future__ import annotations

from typing import Final

from awgbot.render.settings import terms
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e

PORT: Final = "🅿️ Порт"
TUNNEL: Final = "🔀 Из туннеля"
FILTER: Final = "🛡 Фильтр снаружи"
FILTER_SAID: Final = "Фильтр снаружи"
LETS: Final = f"{rich.NEST}пускает"
REMOVE: Final = "убрать"
ADD: Final = "➕ Адрес"
UNRESOLVED: Final = "⚠️ не резолвится"

ADMINS_ANY: Final = "устройствам администратора"        # таблица не прочиталась: сколько их — не узнать
NO_ADMINS: Final = "устройств администратора нет"
LETS_ONLY: Final = "🟢 только адреса из списка"
LETS_EMPTY: Final = "⚠️ всех: список адресов пуст"
LETS_UNRES: Final = "⚠️ всех: ни одно имя не резолвится"
LETS_ALL: Final = "всех, только по SSH-ключам"
OWNED: Final = {"omv": " — ведёт OMV", "generator": " — ведёт другая программа"}

LIST: Final = "📋 Адреса для входа снаружи"
NO_LIST: Final = "Адресов нет — фильтр включать не с чем"
SSHD_DOWN: Final = "🔴 sshd не запущен"
SSHD_UNKNOWN: Final = "⚠️ Какой порт слушает sshd — не узнать"
OMV: Final = ("Порт меняй в OMV: Службы → SSH → «Порт», затем «Применить». Новый порт бот увидит сам и переведёт на него "
              "фильтр")
REBUILT: Final = "Порт меняй там, откуда файл собирается: бот увидит новый и переведёт на него фильтр"
OWNER_UNKNOWN: Final = "Кто ведёт sshd_config, не узнать — порт отсюда не меняю"
UFW: Final = "⚠️ ufw активен: второй владелец правил, лучше выключить (<code>ufw disable</code>)"
FIREWALLD: Final = "⚠️ firewalld активен: второй владелец правил, новый порт открывай и в нём или выключи его"

# ── отказы и исходы ──────────────────────────────────────────────────────────
NO_ADDRESS: Final = "Сначала добавь адрес: с пустым списком фильтр включать не с чем"
LAST_ADDRESS: Final = "Последний адрес не убрать: фильтр открыл бы вход всем. Сначала выключи фильтр"
BUSY: Final = "Идёт смена порта SSH — попробуй через минуту"
SSHD_BLIND: Final = "Фильтр не включён: какой порт слушает sshd, не узнать — вход мог бы закрыться"
OFF_LATER: Final = "Фильтр снаружи выключен, а таблица файервола ещё прежняя — бот поставит её при следующей сверке"
ADDED_LATER: Final = "Список дополнен, а таблица файервола ещё прежняя — бот поставит её при следующей сверке"
FOREIGN: Final = "Порт не изменён: файлом sshd_config управляет другая программа"
# отказы, которые даёт только шлюз: фильтр включается перевыставлением обвязки, смена порта кончается в вызове
OLD_PLUMBING: Final = "Фильтр появится после «🚑 Восстановить»: обвязка шлюза старого образца"
NO_PLUMBING: Final = "Фильтр появится после «🚑 Восстановить»: обвязки на шлюзе нет"
APPLYING: Final = "Шлюз применяет настройки — попробуй через минуту"
SSHD_REFUSED: Final = "Порт не изменён: sshd не принял новый порт, вход — на прежнем"
SSHD_STOPPED: Final = "Порт не изменён: sshd не запущен"

# ── ввод ─────────────────────────────────────────────────────────────────────
PORT_ASK: Final = "Порт SSH"
PORT_WHAT: Final = "Порт"                               # переспрос о границах: чем названо введённое
PORT_HINT: Final = ("Пришли номер от 1 до 65535. Занятый порт не возьму. В файерволе провайдера, ufw или fail2ban открой "
                    "новый порт сам")
ADD_ASK: Final = (rich.para("➕ <b>Адреса для SSH-доступа</b>"),
                  rich.para("Пришли через пробел IP, подсети или доменные имена; имена буду резолвить сам. IPv6 не "
                            "поддерживается"))
ENTRY_WHAT: Final = "Запись"                            # переспрос о длине


def admins(count: int | None) -> str:
    """Кому открыт вход из туннеля; `None` — таблицу не прочитать, числа нет."""
    if count is None:
        return ADMINS_ANY
    return f"{ADMINS_ANY} ({count})" if count else NO_ADMINS


def port(table: int, owner: str | None) -> str:
    """Порт таблицы и кто ведёт конфиг sshd, если не бот."""
    return f"{table}{OWNED.get(owner or '', '')}"


def changing(before: int, after: int) -> str:
    return f"{before} · меняю на {after}"


def lets(on: bool, some: bool, open_to_all: bool) -> str:
    """Кого пускает снаружи: фильтр включён, а адресов нет — всех, и это сказано."""
    if not on:
        return LETS_ALL
    if not some:
        return LETS_EMPTY
    return LETS_UNRES if open_to_all else LETS_ONLY


def entry(value: str) -> str:
    """Подпись строки списка: по ней же подсвечивается добавленное."""
    return terms.code(value)


def entry_verb(remove: str, lost: bool) -> str:
    return f"{UNRESOLVED} · {remove}" if lost else remove


def sshd(seen: str, listening: int | None, table: int, *, drift: bool, on: bool, owner: str | None) -> str:
    """Что не так с sshd: не запущен, не узнать, слушает не порт таблицы (`owner` — кто ведёт конфиг; `None` — не узнать,
    и совета тогда нет)."""
    if seen == "stopped":
        return rich.para(SSHD_DOWN)
    if seen == "unknown":
        return rich.para(SSHD_UNKNOWN)
    if not drift or listening is None:
        return ""
    head = (f"⚠️ sshd слушает порт {listening}, а фильтр держит {table} — вход закрыт" if on else
            f"⚠️ sshd слушает порт {listening}, а в настройках бота — {table}")
    tail = (f". Смени порт здесь на {listening} или верни sshd на {table}" if owner == "none" else
            ". Бот перейдёт на новый порт сам" if owner in OWNED else "")
    return rich.para(head + tail)


def owner(kind: str | None, file: str, detail: str) -> str:
    """Где менять порт, когда конфиг sshd ведёт не бот; `None` — не узнать, кто ведёт."""
    if kind is None:
        return rich.para(OWNER_UNKNOWN)
    if kind == "omv":
        return rich.para(OMV)
    if kind != "generator":
        return ""
    if file and detail:
        return rich.para(f"В <code>{_e(file)}</code> сказано: «<i>{_e(detail)}</i>». {REBUILT}")
    return rich.para(f"sshd_config собирает другая программа. {REBUILT}")


def rivals(ufw: bool | None, firewalld: bool | None) -> str:
    """Вторые владельцы правил; не узнать — строки нет."""
    return (rich.para(UFW) if ufw else "") + (rich.para(FIREWALLD) if firewalld else "")


def listing(rows: list[tuple[str, str]], under: str) -> str:
    """Список адресов и ряд под ним (листание, «➕ Адрес»)."""
    if not rows:
        return rich.para(NO_LIST) + under
    return rich.para(LIST) + rich.facts(rows) + under


def drift_refused(listening: object, table: object) -> str:
    return f"Фильтр не включён: sshd слушает порт {listening}, а фильтр держал бы {table} — вход закрылся бы"


def timed_out(on: bool) -> str:
    """Перевыставление обвязки шлюза не уложилось в срок: файл записан, фильтр сменится, когда она доработает."""
    return f"Обвязка шлюза ещё перевыставляется — фильтр {'включится' if on else 'выключится'}, когда она доработает"


def removed(value: str) -> str:
    return f"{value} убран"


def removed_later(value: str) -> str:
    return f"{value} убран, таблица файервола обновится при следующей сверке"


def same(value: object) -> str:
    return f"Порт уже {value} — пришли другой"


def taken(value: object, by: str) -> str:
    return f"Порт {value} занят" + (f" процессом {by}" if by else "") + " — пришли другой"


def too_many(most: int) -> str:
    return f"За раз — не больше {most} записей, пришли частями"


def not_entry(value: str) -> str:
    return f"«{value}» — не адрес, не подсеть и не имя"


def ipv6(value: str) -> str:
    return f"«{value}» — IPv6 не поддерживается, нужен IPv4"


__all__ = ["ADD", "ADDED_LATER", "ADD_ASK", "ADMINS_ANY", "APPLYING", "BUSY", "ENTRY_WHAT", "FILTER", "FILTER_SAID",
           "FIREWALLD", "FOREIGN", "LAST_ADDRESS", "LETS", "LETS_ALL", "LETS_EMPTY", "LETS_ONLY", "LETS_UNRES", "LIST",
           "NO_ADDRESS", "NO_ADMINS", "NO_LIST", "NO_PLUMBING", "OFF_LATER", "OLD_PLUMBING", "OMV", "OWNED",
           "OWNER_UNKNOWN", "PORT", "PORT_ASK", "PORT_HINT", "PORT_WHAT", "REBUILT", "REMOVE", "SSHD_BLIND", "SSHD_DOWN",
           "SSHD_REFUSED", "SSHD_STOPPED", "SSHD_UNKNOWN", "TUNNEL", "UFW", "UNRESOLVED", "admins", "changing",
           "drift_refused", "entry", "entry_verb", "ipv6", "lets", "listing", "not_entry", "owner", "port", "removed",
           "removed_later", "rivals", "same", "sshd", "taken", "timed_out", "too_many"]
