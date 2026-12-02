"""gateway.py — слова панели шлюза: шапка хоста с ролью и временем работы, линк до сервера, канал конфигурации,
пометка шлюза у сервера, ход и неудача обновления по команде сервера, SSH, железо, VPN-транзит, ждущие вопросы сервера,
сводка здоровья, трафик месяца и строка свежести; подписи кнопок панели и всплывашка «Снимаю показания…».

Что показать, решает обработчик по ответам агента; здесь — только слова и склейка тем же текстом, что видел
человек. Пустые строки — разделители блоков: пустой блок не оставляет двух пустых строк подряд.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Final

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.gateway.own import where_final, where_fleet, where_retry
from awgbot.render.panel.admin import refreshed_line
from awgbot.render.screen import head
from awgbot.render.textfmt.base import _e, updown_brief
from awgbot.render.textfmt.tail import more_count
from awgbot.render.timeutil.fmt import age_ago, age_short, brief_units, fmt_remaining_short
from awgbot.render.units import disk_lines, plural_ru, ram_pair, volume
from awgbot.render.words import ver

# ── подписи кнопок панели ───────────────────────────────────────────────────
HEALTH: Final = "🩺 Здоровье"
REPAIR: Final = "🚑 Восстановить"
TRANSIT: Final = "🔀 VPN-транзит"
SETTINGS: Final = "⚙️ Настройки"

REFRESHING: Final = "Снимаю показания…"  # всплывашка прежней кнопки «🔄 Обновить»
HOST_UNKNOWN: Final = "шлюз"             # имя хоста не узнать
SERVER_UNKNOWN: Final = "сервера AWG"    # имени сервера нет ни в настройке, ни в документе

# короткое имя проверки в сводке панели — без технического в скобках (полное — на «🩺 Здоровье»)
CHECK_NAMES: Final[dict[str, str]] = {
    "guard": "фильтр шлюза", "ip_forward": "пересылка пакетов", "masq_isolation": "маскарад и изоляция пользователей",
    "chains": "цепочки фильтра шлюза", "forward_policy": "политика пересылки", "unit": "автозапуск обвязки",
    "uplink_policy": "политика аплинка", "uplink_masq": "маскарад в аплинк", "client_masq": "маскарад пользователей",
    "router_masq": "маскарад к роутеру", "tg_route": "маршрут к Telegram", "gh_route": "маршрут к GitHub",
    "peer_nets": "локальные подсети других шлюзов", "link": "линк", "module": "модуль awg", "egress": "выход наружу",
    "lists_script": "скрипт списков", "transit": "VPN-транзит", "resolver": "резолвер",
    "upstream": "апстрим через аплинк", "lan_table": "таблица локальной сети", "lists": "списки",
    "lan_traffic": "трафик с роутера", "lan_dns": "DNS с роутера", "own_lists": "свои списки",
    "smb_own": "SMB этой подсети", "smb_peers": "SMB подсетей других шлюзов", "ssh_port": "порт SSH",
    "ssh_filter": "фильтр SSH снаружи",
}
# проблема VPN-транзита в строке панели: одно имя после 🔴 не говорит, что с ним
_TRANSIT_FAULTS: Final = {"resolver": "резолвер не отвечает", "lists": "списки не загружены",
                          "upstream": "апстрим не отвечает"}
# слово питания платы, которое было у человека; бит без слова на панель не идёт
THROTTLE: Final[dict[str, str]] = {"under_voltage": "недонапряжение", "freq_capped": "частота ограничена",
                                   "throttled": "троттлинг"}
QUESTIONS: Final[dict[str, str]] = {"link": "ключи линка", "uplink": "конфиг аплинка", "mail": "почта",
                                    "keep": "настройки из бэкапа", "keep_dev": "настройки прежнего устройства",
                                    "keep_same": "настройки шлюза с сервера AWG"}
_OWNERS: Final = {"omv": "OMV", "generator": "другой процесс"}


_SERVER_CHAT: Final = "бота сервера AWG"
_BOT_NAME: Final = re.compile(r"[A-Za-z0-9_]{3,64}")


@dataclass(frozen=True)
class UpdFailed:
    """Неудачная команда обновления для строки панели: цель и прежняя версия (без буквы «v»), состояние команды
    (`rolled_back` — обновлённый шлюз откатился; иначе до перезапуска не дошло), причина кодом и её данные
    (`need` — версия при коде, `detail` — текст системы), почему пришла команда (`fleet` — ход набора, `retry` —
    догон, сервер повторит; `final` — догон последний) и прошлых неудач, короткое имя бота сервера (пусто — нет)."""
    target: str
    prev: str
    state: str
    why: str
    need: str = ""
    detail: str = ""
    cause: str = "fleet"
    tries: int = 0
    bot: str = ""


def upd_reason(f: UpdFailed) -> str:
    """Причина неудачи словами — теми же, что писал прежний шлюз о каждом исходе проверки и ступени; кода без
    слов нет — пусто."""
    t, need = _e(ver(f.target)), _e(ver(f.need))
    detail = _e(f.detail)
    words = {
        "busy": "идёт смена ключей линка",
        "signature": "подпись выпуска не сошлась",
        "fetch": "GitHub не ответил" + (f": {detail}" if detail else ""),
        "requires": f"{t} нужен сервер AWG новее",
        "install": detail or "установка не удалась",
        "host": "служба хоста отказала" + (f": {detail}" if detail else ""),
        "version": "версия не читается",
        "older": f"{t} старше установленной {need} — обновление только вперёд",
        "line": f"{t} другой линии выпусков, чем сервер AWG",
        "not_release": f"шлюз — сборка не из выпуска ({_e(ver(f.prev))})",
        "no_release": f"выпуска {t} нет на GitHub",
        "meta": f"метаданные {t} не прочитаны",
        "barrier": f"{t} за пропущенным выпуском {need}",
        "digest": f"digest {t} у GitHub не совпал с названным сервером AWG",
        "generation": f"{t} несёт другое поколение AmneziaWG, чем у шлюза",
        "no_step": f"ступени до {t} для шлюза нет",
        "not_applied": "обновление не применилось" + (" — шлюз на прежней версии" if f.state == "failed" else ""),
        "revert": "прежняя версия не вернулась",
        "silent": "обновлённый шлюз не вышел на связь за 10 минут",
    }
    return words.get(f.why, "")


def upd_failed_line(f: UpdFailed) -> str:
    """«⚠️ Обновление до v1.3.0 не удалось — шлюз вернулся на v1.2.3: <причина>. Подробности — в чате бота сервера
    AWG»; до перезапуска не дошло — «не выполнено — шлюз остался на». Чат бота сервера — ссылкой, если бот известен."""
    chat = f'<a href="https://t.me/{f.bot}">{_SERVER_CHAT}</a>' if _BOT_NAME.fullmatch(f.bot) else _SERVER_CHAT
    where = where_retry(chat, f.tries) if f.cause == "retry" else where_final(chat) if f.cause == "final" \
        else where_fleet(chat)
    how = "не удалось — шлюз вернулся на" if f.state == "rolled_back" else "не выполнено — шлюз остался на"
    reason = upd_reason(f)
    return (f"⚠️ Обновление до {_e(ver(f.target))} {how} {_e(ver(f.prev))}" + (f": {reason}" if reason else "")
            + f". {where}")


def answer_label(n: int) -> str:
    """«⏳ Ответить (N)» — ждут вопросы сервера."""
    return f"⏳ Ответить ({n})"


@dataclass(frozen=True)
class Ssh:
    """SSH-доступ для строки панели: порт таблицы, владелец конфига sshd (`none` — агент), запущен ли sshd,
    обвязка нового образца (есть цепочка `ssh_in`), фильтр снаружи и сколько в нём адресов."""
    port: int
    owner: str
    sshd_down: bool
    current: bool
    filter: bool
    allow: int


@dataclass(frozen=True)
class Panel:
    """Всё, что панель показывает. `role` — роль слота по слову сервера при живом канале (пусто — не говорим);
    `link_alive` — рукопожатие не старше порога агента; `age` — возраст рукопожатия, с (не было — `None`);
    `mark` — пометка шлюза у сервера (`confirmed` и `unknown` строки не дают); `updating` — версия, до которой идёт
    обновление по команде сервера (пусто — не идёт), `failed` — неудачная команда (нет — `None`); `ssh` — `None`:
    не узнать, строки нет; `cpu`, `temp_c`,
    `ram_used`/`ram_total` (байты; нет — процент `ram_pct`), `disks` [(занято, всего)] — `None`/пусто: величины нет; `transit` — VPN-транзит
    включён, `transit_faults` — коды его непрошедших проверок; `pending` — разделы ждущих вопросов по порядку;
    `problems` — коды проблемных проверок в порядке монитора, `smart_fail` — сбой SMART; `at` — момент замера."""
    host: str
    role: str
    uptime: int | None
    link_up: bool
    link_alive: bool
    age: int | None
    server: str
    channel: bool
    mark: str
    updating: str
    ssh: Ssh | None
    cpu: float | None
    temp_c: float | None
    ram_used: int | None
    ram_total: int | None
    ram_pct: float | None = None
    disks: list[tuple[int, int]] = field(default_factory=list)
    throttled: tuple[str, ...] = ()
    transit: bool = False
    transit_faults: tuple[str, ...] = ()
    pending: tuple[str, ...] = ()
    problems: tuple[str, ...] = ()
    smart_fail: bool = False
    month_rx: int = 0
    month_tx: int = 0
    at: Moment | None = None
    failed: UpdFailed | None = None


def _role(p: Panel) -> str:
    # пометка не подтверждена — роль из последнего слова сервера не говорим: шлюз, которого сервер не назначил,
    # трафик не несёт, а сохранённая роль могла остаться от прежней сессии
    role = p.role if p.channel and p.mark in ("confirmed", "unknown") else ""
    if role == "active":
        return "🟢 несёт трафик"
    if role:
        return "🟢 в резерве"
    return "🟢 линк поднят" if p.link_up else "🔴 линк лежит"


def link_line(p: Panel) -> str:
    """«📡 Линк до awg-srv 🟢 40 с»; рукопожатие старше порога — «🟡 хендшейк 12 мин назад». Всегда «Линк до …»:
    голое «Линк» читается как сетевой интерфейс."""
    head_ = f"📡 Линк до {_e(p.server or SERVER_UNKNOWN)}"
    if not p.link_up:
        return f"{head_} 🔴 интерфейс лежит"
    if p.age is None:
        return f"{head_} 🟡 хендшейка не было"
    if p.link_alive:
        return f"{head_} 🟢 {age_short(p.age)}"
    return f"{head_} 🟡 хендшейк {age_ago(p.age)}"


def mark_line(mark: str, channel: bool) -> str:
    """Пометка шлюза у сервера не подтверждена — строка; токен пометки при живом канале агент отправляет сам."""
    if mark == "unmarked":
        return ("⚠️ Шлюз в боте сервера AWG не подключён — запрос ушёл по каналу конфигурации" if channel else
                "⚠️ Шлюз в боте сервера AWG не подключён, канала конфигурации нет — подключи это устройство "
                "командой из бота сервера AWG: «🛰 Шлюзы» → «🛰 Подключить шлюз»")
    return {"foreign": "⚠️ Шлюз указывает на устройство, отличное от выбранного; линк лежит",
            "unconfirmed": "⚠️ Аплинк этого устройства не найден — шлюз не подтверждён"}.get(mark, "")


def ssh_line(s: Ssh | None) -> str:
    """«🛡 SSH :22 (OMV), фильтр: 2 адреса»; не узнать — строки нет."""
    if s is None:
        return ""
    if s.sshd_down:
        return "🛡 SSH: sshd не запущен"
    who = f" ({_OWNERS[s.owner]})" if s.owner in _OWNERS else ""
    if not s.current:
        outside = "без фильтра (обвязка старого образца)"
    elif s.filter:
        outside = f"фильтр: {s.allow} " + plural_ru(s.allow, "адрес", "адреса", "адресов") if s.allow \
            else "фильтр: только сервер AWG"
    else:
        outside = "без фильтра"
    return f"🛡 SSH :{s.port}{who}, {outside}"


def hardware_lines(p: Panel) -> list[str]:
    """«📈 CPU 12% | 48 °C · RAM 1 630/3 975 МБ», носители по два в строку, питание своей строкой."""
    hw = []
    if p.cpu is not None:
        hw.append(f"CPU {p.cpu:.0f}%" + (f" | {p.temp_c:.0f} °C" if p.temp_c is not None else ""))
    elif p.temp_c is not None:
        hw.append(f"{p.temp_c:.0f} °C")
    if p.ram_used is not None and p.ram_total:
        hw.append(f"RAM {ram_pair(p.ram_used, p.ram_total)}")
    elif p.ram_pct is not None:
        hw.append(f"RAM {p.ram_pct:.0f}%")
    out = ["📈 " + " · ".join(hw)] if hw else []
    out += disk_lines(p.disks)
    now = [THROTTLE[c] for c in p.throttled if c in THROTTLE]
    out.append("🔌 питание " + ("⚠️ " + "; ".join(now) if now else "ОК"))
    return out


def transit_line(faults: tuple[str, ...]) -> str:
    """«🔀 VPN-транзит 🟢» / «🔴 резолвер не отвечает» — до трёх проблем, остальные — на «🩺 Здоровье»."""
    named = list(dict.fromkeys(_TRANSIT_FAULTS.get(c, CHECK_NAMES.get(c, c)) for c in faults))
    state = "🔴 " + ", ".join(named[:3]) + more_count(len(named) - 3) if named else "🟢"
    return f"🔀 VPN-транзит {state}"


def pending_line(sections: tuple[str, ...]) -> str:
    """«⏳ Ждут решения: почта, настройки из бэкапа» — в порядке очереди; пусто — строки нет."""
    return f"⏳ Ждут решения: {', '.join(QUESTIONS.get(s, s) for s in sections)}" if sections else ""


def health_summary(problems: tuple[str, ...], smart_fail: bool) -> str:
    """«🔴 Проблемы: 3 — линк, фильтр шлюза, выход наружу» / «✅»: число совпадает с шапкой «🩺 Здоровье»."""
    names = list(dict.fromkeys(CHECK_NAMES.get(c, c) for c in problems))
    if smart_fail:
        names.append("диск")
    if not names:
        return "✅"
    return f"🔴 Проблемы: {len(names)} — " + ", ".join(names[:4]) + more_count(len(names) - 4)


def panel_text(clock: Clock, username: str, p: Panel) -> str:
    """Панель по строкам: шапка, линк, канал, предупреждения, SSH; железо; транзит, вопросы, здоровье, трафик
    месяца; свежесть ссылкой «перечитать»."""
    up = f" · {brief_units(fmt_remaining_short(p.uptime))}" if p.uptime is not None else ""
    lines = [head(f"🛰 {_e(p.host or HOST_UNKNOWN)}", _role(p)) + up, "", link_line(p),
             "🔧 Канал конфигурации " + ("🟢" if p.channel else "🔴 нет связи")]
    lines += [ln for ln in (mark_line(p.mark, p.channel),
                            f"⬆️ Обновляюсь до {_e(ver(p.updating))} по команде сервера AWG" if p.updating else "",
                            upd_failed_line(p.failed) if p.failed is not None else "",
                            ssh_line(p.ssh)) if ln]
    lines += ["", *hardware_lines(p), ""]
    if p.transit:
        lines.append(transit_line(p.transit_faults))
    if p.pending:
        lines.append(pending_line(p.pending))
    lines.append(f"🩺 Здоровье {health_summary(p.problems, p.smart_fail)}")
    if p.month_rx + p.month_tx:
        lines.append(f"📊 {volume(p.month_rx + p.month_tx)} {updown_brief(p.month_rx, p.month_tx)}")
    lines += ["", refreshed_line(clock, username, p.at)]
    out: list[str] = []
    for ln in lines:                                   # пустой блок не оставляет двух пустых строк подряд
        if not (ln == "" and out and out[-1] == ""):
            out.append(ln)
    return "\n".join(out)


__all__ = ["CHECK_NAMES", "HEALTH", "HOST_UNKNOWN", "Panel", "QUESTIONS", "REFRESHING", "REPAIR", "SERVER_UNKNOWN",
           "SETTINGS", "Ssh", "THROTTLE", "TRANSIT", "UpdFailed", "answer_label", "hardware_lines", "health_summary",
           "link_line", "mark_line", "panel_text", "pending_line", "ssh_line", "transit_line", "upd_failed_line",
           "upd_reason"]
