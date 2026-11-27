"""doc.py — часть пакета gateway (см. __init__): шлюз о документе конфигурации с
сервера AWG — что применено и что при этом случилось (одно сообщение: применённые
разделы, отказ окружения, почта, отказ токена бота, итоги аплинка), документ не прошёл проверку; аплинк вне документа — отказ нового
конфига, откат прерванной транзакции, применение без подтверждения.

Слова те же, что у строк на месте выпуска (`agent/gw/cfg/_apply`,
`agent/gw/cfg/_uplinkback`) и у прежних функций текста (`domain/notices/gateway`:
причина отказа почты): там они теперь берутся отсюда. Строки документа после
заголовка собирают функции слов этого модуля в месте выпуска — в событии они
лежат готовой разметкой, по порядку, в котором случились.
"""
from __future__ import annotations

import html
import re
from typing import Final, Iterable

from awgbot.proto import events as ev
from awgbot.render.events import Shown, TemplateFn, template
from awgbot.render.words import esc, esc_q, items, text

# ── документ конфигурации ────────────────────────────────────────────────────

MAIL_OK: Final = "✉️ Почта с сервера AWG принята: IMAP и SMTP отвечают, вход выполнен"
MAIL_FIX_TAIL: Final = "Проверь логин и пароль в «✉️ E-mail» в боте сервера AWG"

# Имена разделов документа и ключей окружения обвязки — в заголовке «применено: …» и в
# отказе «не применилась (…)»; ключа нет в словаре — показывается как есть.
HUMAN: Final[dict[str, str]] = {
    "ADMIN_IPS": "устройства администратора", "LAN_SUBNETS": "локальные подсети",
    "LAN_MODE": "VPN-транзит", "RESOLVER": "резолвер",
    "PEER_LAN_NETS": "локальные подсети других шлюзов",
    "CLIENT_SUBNET": "подсеть пользователей",
    "LINK_CHANNEL_PORT": "порт канала конфигурации",
    "env": "настройки обвязки",
    "link": "конфиг линка",
    "uplink": "конфиг аплинка",
    "mail": "почта",
    "token": "токен бота",
    "bot": "бот шлюза",
    "admin": "аккаунты администратора",
    "server": "имя сервера",
}


def names(keys: Iterable[str]) -> str:
    """Разделы документа словами; пусто — «ничего»."""
    return ", ".join(HUMAN.get(k, k) for k in keys) or "ничего"


def head(sections: Iterable[str]) -> str:
    return f"⚙️ Сервер AWG прислал конфигурацию шлюза — применено: {names(sections)}"


def applied(sections: list[str], notes: Iterable[str]) -> str:
    """Итог документа: заголовок с применёнными разделами (их нет — без него) и
    строки частей по порядку."""
    first = head(sections) if sections else ""
    return "\n".join([x for x in (first, *notes) if x])


def rejected(reason: str) -> str:
    """Документ не прошёл проверку целиком: шлюз не тронут."""
    return (f"⚠️ Сервер AWG прислал конфигурацию шлюза, которая не прошла проверку: "
            f"{esc(reason)}. Ничего не менял")


def env_failed(sections: Iterable[str], error: str) -> str:
    """Окружение и линк одной транзакцией не применились — вернул прежнюю."""
    return (f"⚠️ Сервер AWG прислал конфигурацию шлюза ({names(sections)}), "
            f"но она не применилась: {esc(error)}. Вернул прежнюю")


def mail_why(why: str) -> str:
    """Причина отказа почты для человека: «IMAP imap.example.org:993: вход
    отклонён» → «IMAP <code>imap.example.org:993</code> — вход отклонён»,
    «SMTP: авторизация отклонена» → «SMTP — авторизация отклонена». Готовый HTML."""
    why = str(why or "ошибка").strip()
    m = re.match(r"^(IMAP|SMTP)\s+(\S+):\s*(.+)$", why)
    if m:
        return f"{m.group(1)} <code>{esc_q(m.group(2))}</code> — {esc_q(m.group(3))}"
    m = re.match(r"^(IMAP|SMTP):\s*(.+)$", why)
    if m:
        return f"{m.group(1)} — {esc_q(m.group(2))}"
    return esc_q(why)


def mail_failed(why: str, tail: str) -> str:
    """Почта принята, но не работает: `why` — причина разметкой (`mail_why`),
    `tail` — следующий шаг."""
    return f"⚠️ Почта с сервера AWG принята, но не работает: {why}. {tail}"


def token_failed(error: str) -> str:
    """Бот на прежнем токене может быть жив (токен другого бота) — сказать."""
    return f"⚠️ Токен бота с сервера AWG не применён: {esc(error)}"



# ── аплинк ───────────────────────────────────────────────────────────────────

UPLINK_REVERTED: Final = "⚠️ Новый конфиг аплинка не поднялся — вернул прежний"
ROLLED_BACK: Final = {
    "interrupted": "⚠️ Применение конфига аплинка прервал перезапуск агента — вернул прежний",
    "deferred": "⚠️ Отложенный откат конфига аплинка выполнен — прежний на месте",
}
ROLLBACK_FAILED: Final = {
    "interrupted": "⚠️ Применение конфига аплинка прервал перезапуск агента, и прежний не вернулся",
    "deferred": "🔴 Отложенный откат конфига аплинка не удался: прежний не вернулся. Загляни в «🩺 Здоровье»",
}


def emergency(same_device: bool) -> str:
    """Аплинк молчал, вопрос висел — новый конфиг применён без подтверждения."""
    tail = "ключ устройства тот же" if same_device else "сервер AWG выдал его этому шлюзу"
    return f"⚠️ Аплинк молчал 10 мин — применил новый конфиг с сервера AWG без подтверждения: {tail}"


def uplink_refused(error: object) -> str:
    why = html.escape(str(error or "ошибка"), quote=False)
    return f"⚠️ Новый конфиг аплинка не применён: {why}"


def uplink_revert_failed(back_why: object, error: object = "") -> str:
    bk = html.escape(str(back_why or error or "ошибка"), quote=False)
    return (f"🔴 Новый конфиг аплинка не поднялся, прежний вернуть не удалось: {bk}. "
            "Загляни в «🩺 Здоровье»; связь с сервером AWG может пропасть")


# ── шаблоны ──────────────────────────────────────────────────────────────────

@template(ev.evt_gateway_cfg_applied)
def _applied(s: Shown) -> str:
    return applied([str(k) for k in items(s, "sections")], (str(n) for n in items(s, "notes")))


@template(ev.evt_gateway_cfg_rejected)
def _rejected(s: Shown) -> str:
    return rejected(text(s, "reason"))


@template(ev.evt_gateway_uplink_apply_failed, variants=["refused"])
def _uplink_refused(s: Shown) -> str:
    return uplink_refused(text(s, "reason"))


@template(ev.evt_gateway_uplink_apply_failed, variants=["reverted"])
def _uplink_reverted(s: Shown) -> str:
    return UPLINK_REVERTED


@template(ev.evt_gateway_uplink_apply_failed, variants=["revert_failed"])
def _uplink_revert_failed(s: Shown) -> str:
    return uplink_revert_failed(text(s, "back_why"), text(s, "reason"))


def _const(words: str) -> TemplateFn:
    return lambda s: words


for _case in ROLLED_BACK:
    template(ev.evt_gateway_uplink_rolled_back, variants=[_case])(_const(ROLLED_BACK[_case]))
    template(ev.evt_gateway_uplink_rollback_failed, variants=[_case])(_const(ROLLBACK_FAILED[_case]))


@template(ev.evt_gateway_uplink_emergency_applied)
def _emergency(s: Shown) -> str:
    return emergency(bool(s.get("same_device")))
