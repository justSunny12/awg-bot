"""remarks.py — «Замечания при запуске»: строки замечаний сервера AWG и шлюза и
сообщение из них.

Слова те же, что у прежнего сборщика замечаний (`runtime/preflight`): там они
теперь берутся отсюда. Замечание — простой текст (в нём бывает текст ошибки:
экранируется; команды в обратных кавычках — моноширинным) или уже готовая
разметка (строка со ссылкой на карточку шлюза): в событии каждое лежит готовой
разметкой, сообщение собирается из них.

Замечание в событии — код, место строки и данные JSON-объектом: слова по коду
выбирает таблица `WORDS`. Незнакомый код или данные не той формы — строка-заглушка
с кодом и строка журнала: остальные замечания при этом доходят.
"""
from __future__ import annotations

import html
import json
import logging
import re
from typing import Callable, Final, Iterable, Mapping, Sequence

from awgbot.proto import events as ev
from awgbot.render import dns
from awgbot.render.events import Shown, ref, template
from awgbot.render.regional import effect_line
from awgbot.render.routing import gateway_warning
from awgbot.render.words import esc, items

log = logging.getLogger("awgbot.render")

_TICKS: Final = re.compile(r"`([^`\n]+)`")

# ── шлюз ─────────────────────────────────────────────────────────────────────

GW_NO_CLIENT_SUBNET: Final = ("подсеть пользователей неизвестна (нет конфигурации с сервера AWG?) — "
                              "проверка MASQUERADE выключена")
GW_GUARD_SCRIPT_FAILED: Final = ("скрипт обвязки (awg-link-gw) не отработал, таблицы awg_gw_guard нет: "
                                 "шлюз открыт пользователям туннеля; смотри journalctl -u awg-link-gw -o short-iso -b")
GW_GUARD_SCRIPT_STALE: Final = ("скрипт обвязки (awg-link-gw) не отработал — таблица awg_gw_guard стоит с прошлого "
                                "прогона и может быть устаревшей; смотри journalctl -u awg-link-gw -o short-iso -b")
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
                             "🛡 SSH-доступ → «🛡 Фильтр снаружи»")
SSH_OPEN_UNRESOLVED: Final = ("ни одно доменное имя из списка адресов для SSH не резолвится, сохранённых IP-адресов "
                              "нет. SSH-доступ временно открыт для любых адресов (вход только по ключам). Проверь DNS "
                              "сервера или добавь адрес: ⚙️ Настройки → 🛡 SSH-доступ → «➕ Адрес»")
SSH_OPEN_EMPTY: Final = ("список адресов для SSH пуст. SSH-доступ открыт для любых адресов "
                         "(вход только по ключам). Добавь адрес: ⚙️ Настройки → "
                         "🛡 SSH-доступ → «➕ Адрес»")
NO_LISTEN_PORT: Final = ("файервол: не найден ListenPort ни в одном conf интерфейса — "
                         "входящий порт AWG может быть закрыт — пользователи не подключатся")
UFW_BESIDE: Final = ("ufw активен рядом с таблицей awg_bot_guard — два владельца "
                     "правил; выключи его: `sudo ufw disable`")
FIREWALLD_BESIDE: Final = ("firewalld активен рядом с таблицей awg_bot_guard — два владельца "
                           "правил; порт SSH и порты awg открывай и в нём или выключи его")
NFTABLES_ON: Final = ("служба nftables включена: при старте и обновлении пакета она стирает все правила хоста — "
                      "таблицу awg_bot_guard вернёт юнит awg-bot-guard, правила других программ не вернёт никто; "
                      "выключи её: `systemctl disable nftables`")
CONF_MISSING: Final = "файла нет"
NO_SERVER_HOST: Final = ("адрес сервера для конфигов устройств не задан — устройства с новым конфигом не "
                         "подключатся. Укажи его: ⚙️ Настройки → 🖥 Сервер AWG → «🌐 Адрес»")


def ssh_unresolved(names: Iterable[str]) -> str:
    return "firewall.ssh_allow: не резолвятся " + ", ".join(names)


def resolver_dead(addresses: Iterable[str], hint: str = "") -> str:
    """hint — почему молчит (`unit_inactive` — юнит не запущен, `no_answer` — жив, но не отвечает или отвечает
    отказом): привязка порта при незапущенном юните отдельной строкой не идёт, и про юнит говорит только эта строка."""
    why = _RESOLVER_HINT.get(hint)
    return (f"резолвер пользователей не отвечает на {', '.join(sorted(addresses))} — у людей "
            f"с приватным DNS в конфиге нет резолва; {why + '; ' if why else ''}"
            "journalctl -u awgbot-dns -o short-iso -e")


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


def service_autostart(units: Sequence[tuple[str, str]]) -> str:
    """Юниты частей, не включённые на автозагрузку: (имя, слово systemd)."""
    shown = ", ".join(f"`{unit}` ({state})" for unit, state in units)
    verb = "не включён" if len(units) == 1 else "не включены"
    return (f"{shown} {verb} на автозагрузку — после ребута бот не поднимется. "
            f"Исправить: `systemctl enable {' '.join(unit for unit, _ in units)}`")


def iface_autostart(iface: str, unit: str, state: str) -> str:
    return (f"интерфейс {iface} не включён на автозагрузку "
            f"({unit}: {state}) — после ребута туннели не поднимутся. "
            f"Исправить: systemctl enable {unit}")


def resolver_bind_failed(addrs: Iterable[str], why: str, proc: str = "") -> str:
    """Порт 53 своего экземпляра: why — как у события привязки (`taken`, `system_dnsmasq`, `host_dns`,
    `unit_inactive`, `not_bound`); команды те же, что в его словах."""
    shown = ", ".join(addrs)
    if why == dns.UNIT_INACTIVE:
        return (f"служба awgbot-dns не запущена ({shown}) — у пользователей на этих адресах нет DNS; "
                f"`{dns.JOURNAL_CMD}`")
    if why == "not_bound":
        return (f"служба awgbot-dns запущена, но не слушает {shown} — у пользователей на этих адресах нет DNS; "
                f"перезапусти её: `{dns.RESTART_CMD}`")
    head = f"порт 53 на {shown} держит {f'«{proc}»' if proc else 'чужой процесс'} — служба awgbot-dns там не отвечает"
    if why == "system_dnsmasq":
        return f"{head}; это системная служба dnsmasq — выключи её или перенастрой: `{dns.SYSTEM_DNSMASQ_OFF_CMD}`"
    if why == "host_dns":
        return (f"{head}; это системная служба dnsmasq, через неё ищет имена сам сервер — не выключай её, "
                "переведи DNS сервера на другой резолвер")
    return f"{head}; кто держит порт: `{dns.PORT_CMD}`"


def standby_down_at_start(gw: str, active: str) -> str:
    """Резервный шлюз РФ-доступа не ответил замеру на старте; имена — готовой разметкой, несущего нет — пусто."""
    return (f"Резервный шлюз {gw} не отвечает на старте — резерва сейчас нет, трафик идёт через "
            f"{active or 'основной'}")


def all_down_at_start(names: Iterable[str]) -> str:
    """Ни один из шлюзов РФ-доступа не ответил замеру на старте; имена — готовой разметкой."""
    return f"Шлюзы РФ-доступа {' и '.join(names)} не отвечают.\n" + effect_line()


# слой самопроверки обвязки РФ-доступа (`routing.model.SelfcheckCode`) — причиной в скобках; `{net}` — подсеть
_LAYER: Final = {
    "no_ip": "ip не установлен на хосте",
    "no_table": "ядро не даёт таблицу транзита nftables — на виртуализации уровня ОС доступ неработоспособен",
    "no_dnsmasq": "dnsmasq не установлен на хосте",
    "no_nftset": "dnsmasq без поддержки наборов nftables — наполнять наборы нечем",
    "no_link": "интерфейс линка не найден на хосте",
    "subnets": "служба хоста ответила не о тех подсетях пользователей",
    "no_route": "на хосте нет маршрута до {net} — обратный трафик не дойдёт до пользователей",
    "route_astray": "маршрут до {net} ведёт мимо интерфейса подсети — ответы пользователям уйдут не туда",
    "no_nat": "на хосте нет MASQUERADE для {net} — трафик включённых устройств не выйдет наружу",
    "no_resolver_unit": "нет юнита резолвера — применить списки доменов будет нечем",
    "unknown": "проверка не удалась",
}
# вход в ящик не прошёл (`notify.mail.model.CheckWhy`), когда сервер ничего не сказал
_MAIL_WHY: Final = {
    "login": "вход в ящик не прошёл",
    "unreachable": "почтовый сервер не отвечает",
    "tls": "защищённое соединение с почтовым сервером не установлено",
    "refused": "почтовый сервер отказал",
}
# почему молчит свой резолвер пользователей (`resolver.model.Hint`) — как в уведомлении о нём
_RESOLVER_HINT: Final = {
    dns.UNIT_INACTIVE: "служба awgbot-dns не активна",
    "no_answer": "служба awgbot-dns жива, но на адресе не отвечает или отвечает отказом",
}
# почему не читается конфиг основного интерфейса (`why` данных): текста ошибки системы в данных нет — слова по коду
_CONF_WHY: Final = {
    "absent": CONF_MISSING,
    "read": "ошибка чтения",
}


# ── слова по коду ────────────────────────────────────────────────────────────

def mail_failed(said: str, check: str = "") -> str:
    """Почему вход в ящик не прошёл: ответ сервера как есть (простой текст), а сервер промолчал — слова по коду
    причины (`CheckWhy`)."""
    return said or _MAIL_WHY.get(check, "проверка не прошла")


Data = Mapping[str, object]


def _s(d: Data, key: str) -> str:
    value = d[key]
    if not isinstance(value, str):
        raise TypeError(f"{key}: не строка")
    return value


def _i(d: Data, key: str) -> int:
    value = d[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{key}: не число")
    return value


def _list(d: Data, key: str) -> list[str]:
    """Перечень, переданный строкой через запятую."""
    return [v for v in _s(d, key).split(", ") if v]


def _plain(fn: Callable[[Data], str]) -> Callable[[Data], str]:
    return lambda d: remark_line(fn(d))


def routing_layer(layer: str, net: str = "") -> str:
    """Слой самопроверки обвязки словами экрана (простой текст): незнакомый — как «проверка не удалась», подсети нет —
    «подсети пользователей»."""
    return _LAYER.get(layer, _LAYER["unknown"]).format(net=net or "подсети пользователей")


def _routing_down(d: Data) -> str:
    layer = _s(d, "layer")
    words = _LAYER.get(layer)
    if words is None:
        # незнакомый слой — данные, а не строка формата: фигурные скобки в нём не разворачиваются
        return f"`{layer}`"
    net = d.get("net")
    return words.format(net=net if isinstance(net, str) and net else "подсети пользователей")


def _gw_name(d: Data) -> str:
    """Имя шлюза разметкой; имени нет — «шлюз N», как у прежнего выпуска."""
    return esc(_s(d, "name") or f"шлюз {_i(d, 'slot')}")


def _active_down(d: Data) -> str:
    verdict = _s(d, "verdict")
    if verdict == "ok":
        raise ValueError("вердикт ok — не замечание")
    gw = ref("slot", _i(d, "slot"), _gw_name(d))
    return gateway_warning(verdict, at_start=True, gw=gw, ok="ok", no_path="path")


def _parts(d: Data) -> str:
    units, states = _list(d, "units"), _list(d, "states")
    if not units or len(units) != len(states):
        raise ValueError("юниты и их слова не в пару")
    return service_autostart(list(zip(units, states)))


def _conf_unreadable(d: Data) -> str:
    """Путь — тот, что назвала служба хоста (каталог конфигов — её настройка); не назван (файла нет) —
    имя интерфейса. `detail` — текст системы из отказа (слово errno) после слов причины."""
    path = d.get("path")
    shown = path if isinstance(path, str) and path else f"конфиг интерфейса {_s(d, 'iface')}"
    why = _s(d, "why")
    detail = d.get("detail")
    words = _CONF_WHY.get(why, why)
    return conf_unreadable(shown, f"{words}: {detail}" if isinstance(detail, str) and detail else words)


# замечание, которого не нарисовать: кода нет в таблице или данные не разобрать — код как есть
STUB: Final = "замечание <code>{code}</code>"

WORDS: Final[Mapping[str, Callable[[Data], str]]] = {
    # health
    "parts_autostart": _plain(_parts),
    # gw.host
    "no_link_conf": _plain(lambda d: gw_no_link_conf(f"`{_s(d, 'iface')}.conf`")),
    "guard_unit_off": _plain(lambda d: gw_unit_disabled("awg-link-gw.service")),
    "no_client_subnet": _plain(lambda d: GW_NO_CLIENT_SUBNET),
    "guard_failed": _plain(lambda d: GW_GUARD_SCRIPT_FAILED),
    "guard_not_started": _plain(lambda d: GW_GUARD_NOT_STARTED),
    "guard_script_failed": _plain(lambda d: GW_GUARD_SCRIPT_STALE),
    # configs
    "no_server_host": _plain(lambda d: NO_SERVER_HOST),
    # peers
    "autostart_off": _plain(lambda d: iface_autostart(_s(d, "iface"), f"awg-quick@{_s(d, 'iface')}",
                                                      _s(d, "state"))),
    "silent": _plain(lambda d: awg_silent(_s(d, "iface"))),
    "conf_unreadable": _plain(_conf_unreadable),
    # firewall
    "filter_off": _plain(lambda d: FIREWALL_UNMANAGED),
    "open_unresolved": _plain(lambda d: SSH_OPEN_UNRESOLVED),
    "open_empty": _plain(lambda d: SSH_OPEN_EMPTY),
    "unresolved": _plain(lambda d: ssh_unresolved(_list(d, "names"))),
    "no_listen_port": _plain(lambda d: NO_LISTEN_PORT),
    "rival_ufw": _plain(lambda d: UFW_BESIDE),
    "rival_firewalld": _plain(lambda d: FIREWALLD_BESIDE),
    "nftables_on": _plain(lambda d: NFTABLES_ON),
    # resolver
    "users_silent": _plain(lambda d: resolver_dead(_list(d, "addrs"), _s(d, "hint"))),
    "bind_failed": _plain(lambda d: resolver_bind_failed(_list(d, "addrs"), _s(d, "why"), _s(d, "proc"))),
    # health
    "disk_low": _plain(lambda d: disk_low(_i(d, "free_mb"), _i(d, "need_mb"))),
    # routing: строки шлюзов — уже разметка (имена экранированы; несущий — ссылкой на карточку слота)
    "routing_down": _plain(lambda d: routing_down(_routing_down(d))),
    "all_down": lambda d: all_down_at_start(esc(n) for n in _s(d, "names").split("\n") if n),
    "active_down": _active_down,
    "standby_down": lambda d: standby_down_at_start(_gw_name(d), esc(_s(d, "active"))),
    # notify.mail
    "mail_resume_broken": _plain(lambda d: mail_resume_broken(
        mail_failed(_s(d, "said"), _s(d, "check")))),
}


def remark_words(remark: object) -> str:
    """Замечание события словами (разметкой). Незнакомый код или данные не той формы — заглушка с кодом
    и строка журнала: шаблон не падает, остальные строки сообщения доходят."""
    code = remark.get("code") if isinstance(remark, Mapping) else None
    shown = code if isinstance(code, str) and code else "?"
    try:
        words = WORDS[shown]
        data = json.loads(_s(remark, "data")) if isinstance(remark, Mapping) else None
        if not isinstance(data, dict):
            raise TypeError("данные — не объект")
        return words(data)
    except Exception as e:                               # noqa: BLE001 — одно замечание не роняет сообщение
        log.warning("замечание при запуске %s не нарисовано: %s", shown, e)
        return STUB.format(code=html.escape(shown, quote=False))


# ── сообщение ────────────────────────────────────────────────────────────────

def remark_line(remark: str) -> str:
    """Простое замечание — разметкой: тексты несут str(e), угловая скобка не должна
    ломать HTML-отправку (иначе замечание молча потеряется); команды в обратных
    кавычках — моноширинным: копируются нажатием."""
    return _TICKS.sub(r"<code>\1</code>", html.escape(remark))


def startup_remarks(lines: Iterable[str]) -> str:
    """Сообщение администратору: замечания (уже разметкой) пунктами; их присылает и шлюз, а бота на нём нет."""
    return ("⚠️ <b>Замечания при запуске</b>\n\nВсё работает, но обрати внимание:\n• "
            + "\n• ".join(lines))


@template(ev.evt_health_startup_remarks)
def _startup_remarks(s: Shown) -> str:
    return startup_remarks(remark_words(r) for r in items(s, "remarks"))
