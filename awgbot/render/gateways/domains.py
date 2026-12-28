"""domains.py — слова своих доменов VPN за шлюзом: строка таблицы, ввод «в туннель» и «напрямую», итог правки по
доменам, почему правка не встала, синхронизация с сервером AWG.

Свои домены одни на все шлюзы сервера: их показывает экран «🔀 VPN за шлюзом», а правят ввод и «убрать». Отказы и итоги
для всплывашки и слоя — простым текстом (экранирует показ); строки таблицы и синхронизации — разметкой, домены и текст
системы в них экранированы здесь.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final, Mapping

from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e

OWN: Final = "Свои домены"                  # строка счёта; ею же подсвечивается правка
TUNNEL: Final = "в туннель"
DIRECT: Final = "напрямую"
WHERE: Final[Mapping[str, str]] = {"vpn": TUNNEL, "ru": DIRECT}
FLAG: Final[Mapping[str, str]] = {"vpn": "🌍", "ru": "🇷🇺"}
ADD_TUNNEL: Final = "➕ 🌍 В туннель"
ADD_DIRECT: Final = "➕ 🇷🇺 Напрямую"
NONE: Final = "нет"
COUNTS_UNREAD: Final = "не прочитаны"       # файлы списков служба хоста шлюза не отдала
WHEN_OFF: Final = "покажу, когда включишь"  # VPN за шлюзом выключен: скрипта списков на шлюзе нет, сами списки целы
ITEMS_UNREAD: Final = "Список своих доменов не прочитан"

# ── ввод ─────────────────────────────────────────────────────────────────────
_ASK_HEAD: Final[Mapping[str, str]] = {"vpn": "🌍 В туннель", "ru": "🇷🇺 Напрямую"}
_ASK_WAY: Final[Mapping[str, str]] = {"vpn": "в туннель, через сервер AWG", "ru": "напрямую, через провайдера"}
EMPTY: Final = "Пришли хотя бы один домен"
UNREAD: Final = "Правка прошла, а итог по каждому домену шлюз не прочитал — проверь список"
UNFILLED: Final = ("Записано, а набор адресов шлюз ещё не перестроил: до перестройки трафик к этим доменам может идти "
                   "прежним путём")
# итог домена правки: код → слова; прочего при добавлении не бывает
OUTCOME: Final[Mapping[str, str]] = {"present": "уже в списке", "not_domain": "не домен",
                                     "server": "адрес самого сервера AWG, в туннель его не направить"}
NOT_TAKEN: Final = "не добавлен"

# ── почему правка не встала ──────────────────────────────────────────────────
BUSY: Final = "списки сейчас правит другое задание — попробуй через минуту"
NO_HELPER: Final = "на шлюзе нет скрипта своих списков"
NOT_WRITTEN: Final = "файл списка не записан"
BROKEN: Final[Mapping[str, str]] = {"no_space": "на шлюзе нет места", "read_only": "диск шлюза только для чтения",
                                    "old_plumbing": "обвязка выставлена не целиком", "no_helper": NO_HELPER}

# ── синхронизация с сервером AWG ─────────────────────────────────────────────
_WAIT: Final[Mapping[str, str]] = {"no_link": "нет связи с сервером AWG", "pending": "сервер AWG ещё не ответил",
                                   "stale_server": "сервер AWG не отвечает дольше 10 минут"}
NO_SPACE: Final = "⚠️ Не удалось применить. Ошибка записи файла: на шлюзе нет места"
OLD_SCRIPT: Final = "⚠️ Не применились: скрипт старого образца — обвязка перевыставляется"
# почему сервер AWG не взял домен в общий список
REJECTED: Final[Mapping[str, str]] = {"server_host": "это адрес самого сервера AWG, в туннель его не направить",
                                      "not_domain": "не домен", "limit": "общий список уже полон",
                                      "unknown": "причина не названа"}


def counts(vpn: int | None, ru: int | None) -> str:
    """Сколько своих доменов; не прочитано — так и сказано, а не «нет»."""
    if vpn is None or ru is None:
        return COUNTS_UNREAD
    return f"{ru} {DIRECT}, {vpn} {TUNNEL}" if vpn or ru else NONE


def row(kind: str, domain: str) -> str:
    """Подпись строки таблицы — по ней же подсвечивается добавленное."""
    return f"{FLAG.get(kind, '')} {_e(domain)}"


def where(kind: str) -> str:
    return WHERE.get(kind, "")


def ask(kind: str) -> tuple[str, ...]:
    return (rich.para(f"➕ <b>{_ASK_HEAD.get(kind, '')}</b>"),
            rich.para(f"Пришли домены через пробел, запятую или с новой строки — пойдут {_ASK_WAY.get(kind, '')}. "
                      "<code>example.com</code> действует и на поддомены"))


def too_many(most: int, got: int) -> str:
    return f"Не больше {most} доменов за раз, а пришло {got} — пришли частями"


def too_long(most: int) -> str:
    return f"Длиннее {most} знаков — такого домена не бывает"


def partly(unread: bool) -> str:
    """Над не принятым: правка прошла, а итог годных шлюз не прочитал, — и это сказано."""
    return "Остальное записано, итог по нему шлюз не прочитал. Не добавлено:" if unread else "Не добавлено:"


def result(domain: str, outcome: str) -> str:
    return f"<code>{_e(domain)}</code> — {OUTCOME.get(outcome, NOT_TAKEN)}"


def snap_title(kind: str) -> str:
    """Заголовок списка не принятого, когда оно не помещается поимённо."""
    return f"Не добавлено {where(kind)}"


def reason(code: str, broken: str, detail: str) -> str:
    """Почему правка не встала (простой текст): занято, нет скрипта, файл не записан и чем."""
    if code == "busy":
        return BUSY
    if code == "no_helper":
        return NO_HELPER
    return BROKEN.get(broken) or detail or NOT_WRITTEN


def not_added(why: str) -> str:
    return f"Не добавлено: {why}"


def removed(domain: str) -> str:
    return f"{domain}: убран"


def removed_unread(domain: str) -> str:
    return f"{domain}: правка прошла, а итог шлюз не прочитал — проверь список"


def removed_unfilled(domain: str) -> str:
    return f"{domain}: убран, а набор адресов шлюз ещё не перестроил — до перестройки трафик к нему идёт прежним путём"


def not_removed(domain: str, why: str) -> str:
    """Отказ — с заглавной: показ поднимает первую букву, и домен впереди исказился бы."""
    return f"Домен {domain} не убран: {why}"


def sync(state: str, pending: int, broken: str, detail: str, rejected: Sequence[tuple[str, str]]) -> str:
    """Синхронизация общих своих списков абзацем; расхождений нет — пусто. `rejected` — (домен, код причины): названы
    все, по причинам."""
    if state in _WAIT:
        return rich.para(f"🟡 Ждут синхронизации: {pending} — {_WAIT[state]}")
    if state == "failed":
        if broken == "no_space":
            return rich.para(NO_SPACE)
        if broken == "io":
            return rich.para(f"⚠️ Не удалось применить. {_e(detail or NOT_WRITTEN)}")
        return rich.para(f"⚠️ Не применились: {_e(reason('', broken, detail))} — подробности в «🩺 Здоровье»")
    if state == "old_script":
        return rich.para(OLD_SCRIPT)
    if state != "rejected" or not rejected:
        return ""
    why: dict[str, list[str]] = {}
    for domain, code in rejected:
        why.setdefault(code, []).append(f"<code>{_e(domain)}</code>")
    return rich.para(*(f"⚠️ Сервер AWG не принял: {', '.join(names)} — {REJECTED.get(code, REJECTED['unknown'])}"
                       for code, names in why.items()))


__all__ = ["ADD_DIRECT", "ADD_TUNNEL", "BROKEN", "BUSY", "COUNTS_UNREAD", "DIRECT", "EMPTY", "FLAG", "ITEMS_UNREAD",
           "NONE", "NOT_TAKEN", "NOT_WRITTEN", "NO_HELPER", "NO_SPACE", "OLD_SCRIPT", "OUTCOME", "OWN", "REJECTED",
           "TUNNEL", "UNFILLED", "UNREAD", "WHEN_OFF", "WHERE", "ask", "counts", "not_added", "not_removed", "partly", "reason",
           "removed", "removed_unfilled", "removed_unread", "result", "row", "snap_title", "sync", "too_long",
           "too_many", "where"]
