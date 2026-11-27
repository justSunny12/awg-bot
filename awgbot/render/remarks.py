"""remarks.py — «Замечания при запуске»: строки замечаний сервера AWG и шлюза и
сообщение из них.

Слова те же, что у прежнего сборщика замечаний (`runtime/preflight`): там они
теперь берутся отсюда. Замечание — простой текст (в нём бывает текст ошибки:
экранируется; команды в обратных кавычках — моноширинным) или уже готовая
разметка (строка со ссылкой на карточку шлюза): в событии каждое лежит готовой
разметкой, сообщение собирается из них.
"""
from __future__ import annotations

import html
import re
from typing import Final, Iterable

from awgbot.proto import events as ev
from awgbot.render.events import Shown, template
from awgbot.render.words import items

_TICKS: Final = re.compile(r"`([^`\n]+)`")

# ── шлюз ─────────────────────────────────────────────────────────────────────

GW_NO_CLIENT_SUBNET: Final = ("подсеть пользователей неизвестна (нет конфигурации с сервера AWG?) — "
                              "проверка MASQUERADE выключена")
GW_GUARD_SCRIPT_FAILED: Final = ("скрипт обвязки (awg-link-gw) не отработал, таблицы awg_gw_guard нет: "
                                 "шлюз открыт пользователям туннеля; смотри journalctl -u awg-link-gw -o short-iso -b")
GW_GUARD_NOT_STARTED: Final = ("обвязка не выставлена — автозапуск обвязки (awg-link-gw) не запущен, таблицы "
                               "awg_gw_guard нет: шлюз открыт пользователям туннеля; включи его "
                               "(systemctl enable --now awg-link-gw)")


def gw_no_link_conf(path: str) -> str:
    return (f"нет конфига линка {path} — линк не поднимется; "
            "шлюз подключается командой из бота сервера AWG: «🛰 Шлюзы» → «🛰 Подключить шлюз»")


def gw_unit_disabled(unit: str) -> str:
    return (f"автозапуск обвязки ({unit}) выключен — после перезагрузки обвязка "
            f"шлюза не восстановится")


# ── сервер AWG ───────────────────────────────────────────────────────────────

FIREWALL_UNMANAGED: Final = ("файервол хоста не под управлением бота: SSH из туннеля не "
                             "фильтруется по устройствам администратора. Включить — ⚙️ Настройки → "
                             "🛡 SSH-доступ → «✅ Фильтр снаружи»")
SSH_OPEN_UNRESOLVED: Final = ("ни одно доменное имя из списка адресов для SSH не резолвится, сохранённых IP-адресов "
                              "нет. SSH-доступ временно открыт для любых адресов (вход только по ключам). Проверь DNS "
                              "сервера или добавь адрес: ⚙️ Настройки → 🛡 SSH-доступ → «➕ Адрес»")
SSH_OPEN_EMPTY: Final = ("список адресов для SSH пуст. SSH-доступ открыт для любых адресов "
                         "(вход только по ключам). Добавь адрес: ⚙️ Настройки → "
                         "🛡 SSH-доступ → «➕ Адрес»")
NO_LISTEN_PORT: Final = ("файервол: не найден ListenPort ни в одном conf интерфейса — "
                         "входящий порт AWG может быть закрыт — пользователи не подключатся")
UFW_BESIDE: Final = ("ufw активен рядом с таблицей awg_bot_guard — два владельца "
                     "правил; после проверки входа: `awg-bot firewall confirm --disable-ufw`")
FIREWALLD_BESIDE: Final = ("firewalld активен рядом с таблицей awg_bot_guard — два владельца "
                           "правил; порт SSH и порты awg открывай и в нём или выключи его")
CONF_MISSING: Final = "файла нет"
NO_SERVER_HOST: Final = ("адрес сервера для конфигов устройств не задан — устройства с новым конфигом не "
                         "подключатся; укажи его в `server_host` файла `agent/network.yaml`")


def ssh_unresolved(names: Iterable[str]) -> str:
    return "firewall.ssh_allow: не резолвятся " + ", ".join(names)


def resolver_dead(addresses: Iterable[str]) -> str:
    return (f"резолвер пользователей не отвечает на {', '.join(sorted(addresses))} — у людей "
            "с приватным DNS в конфиге нет резолва; awg-bot resolver status, "
            "journalctl -u dnsmasq -o short-iso -e")


def disk_low(free_mb: int, threshold_mb: int) -> str:
    return (f"мало места на диске: {free_mb} МБ свободно "
            f"(порог {threshold_mb} МБ) — резервные копии и логи могут не поместиться")


def awg_silent(iface: str) -> str:
    return (f"интерфейс awg не ответил при инициализации — проверь вывод команд "
            f"`ip link show {iface}` и `awg show`")


def conf_unreadable(path: str, why: str) -> str:
    return (f"не читается {path} ({why}) — "
            "выдача конфигов/реконсиляция могут не работать")


def routing_down(reason: str) -> str:
    return (f"РФ-доступ не поднимется ({reason}) — "
            "российский IP у пользователей работать не будет, "
            "остальное не затронуто")


def mail_resume_broken(detail: str) -> str:
    return (f"почта: {detail} — аварийный email-выход из паузы не "
            f"работает. Проверь ящик в «⚙️ Настройки → ✉️ E-mail»")


def service_autostart(state: str) -> str:
    return (f"awg-bot не включён на автозагрузку ({state}) — после ребута бот "
            f"не поднимется. Исправить: systemctl enable awg-bot")


def iface_autostart(iface: str, unit: str, state: str) -> str:
    return (f"интерфейс {iface} не включён на автозагрузку "
            f"({unit}: {state}) — после ребута туннели не поднимутся. "
            f"Исправить: systemctl enable {unit}")


# ── сообщение ────────────────────────────────────────────────────────────────

def remark_line(remark: str) -> str:
    """Простое замечание — разметкой: тексты несут str(e), угловая скобка не должна
    ломать HTML-отправку (иначе замечание молча потеряется); команды в обратных
    кавычках — моноширинным: копируются нажатием."""
    return _TICKS.sub(r"<code>\1</code>", html.escape(remark))


def startup_remarks(lines: Iterable[str]) -> str:
    """Сообщение администратору: замечания (уже разметкой) пунктами."""
    return ("⚠️ <b>Замечания при запуске</b>\n\nБот работает, но обрати внимание:\n• "
            + "\n• ".join(lines))


@template(ev.evt_health_startup_remarks)
def _startup_remarks(s: Shown) -> str:
    return startup_remarks(str(r) for r in items(s, "remarks"))
