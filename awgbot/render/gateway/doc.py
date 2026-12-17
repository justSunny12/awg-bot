"""doc.py — часть пакета gateway (см. __init__): шлюз о документе конфигурации с
сервера AWG — что применено и что при этом случилось (одно сообщение: применённые
разделы, отказ окружения, почта, отказ токена бота, итоги аплинка), документ не прошёл проверку; аплинк вне документа — отказ нового
конфига, откат прерванной транзакции, применение без подтверждения. Причины отказа — словами по коду (`why`), текст
системы — отдельной строкой.

Событие несёт коды, а не слова: `sections` — разделы документа, а вместо раздела
обвязки — сменившиеся её строки строчными именами ключей; `notes` — пояснения
`{code, os?, names?}` по порядку, в котором случились. Слова каждого кода — те же,
что шлюз писал в этой ситуации прежде; незнакомый код строки не даёт.
"""
from __future__ import annotations

import html
import re
from typing import Callable, Final, Iterable, Mapping

from awgbot.proto import events as ev
from awgbot.render.events import Shown, TemplateFn, template
from awgbot.render.gateway.why import cfg_why, uplink_why
from awgbot.render.words import OS_SHOWN, esc, esc_q, items, lines, os_line, text

# ── документ конфигурации ────────────────────────────────────────────────────

MAIL_OK: Final = "✉️ Почта с сервера AWG принята: IMAP и SMTP отвечают, вход выполнен"
MAIL_FIX_TAIL: Final = "Проверь логин и пароль в «✉️ E-mail» в боте сервера AWG"
MAIL_GONE: Final = "✉️ Почта шлюза теперь задаётся на сервере AWG — сейчас ящик там не подключён, ящик шлюза снят"

# Имена разделов документа и строк обвязки (строчными, как их называет событие) — в
# заголовке «применено: …» и в отказе «не применилась (…)»; ключа нет в словаре —
# показывается как есть.
HUMAN: Final[dict[str, str]] = {
    "admin_ips": "устройства администратора", "lan_subnets": "локальные подсети",
    "lan_mode": "VPN-транзит", "resolver": "резолвер",
    "peer_lan_nets": "локальные подсети других шлюзов",
    "client_subnet": "подсеть пользователей",
    "link_channel_port": "порт канала конфигурации",
    "env": "настройки обвязки",
    "link": "конфиг линка",
    "uplink": "конфиг аплинка",
    "mail": "почта",
    "watch": "мониторинг и уведомления",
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


def rejected(why: str) -> str:
    """Документ не прошёл проверку целиком: шлюз не тронут. `why` — причина словами (разметка; пусто — слов нет)."""
    return (f"⚠️ Сервер AWG прислал конфигурацию шлюза, которая не прошла проверку: "
            f"{why or 'причина не названа'}. Ничего не менял")


def env_failed(sections: Iterable[str], error: str) -> str:
    """Окружение и линк одной транзакцией не применились — вернул прежнюю."""
    return _env_failed(sections, esc(error))


def _env_failed(sections: Iterable[str], why: str) -> str:
    """`why` — причина разметкой."""
    return (f"⚠️ Сервер AWG прислал конфигурацию шлюза ({names(sections)}), "
            f"но она не применилась: {why}. Вернул прежнюю")


def unreverted_left(sections: Iterable[str]) -> str:
    """Что осталось новым после неудачного отката (`env`, `link`); пусто — не названо."""
    got = set(sections)
    if {"env", "link"} <= got:
        return "остались новые настройки обвязки и конфиг линка"
    if "env" in got:
        return "остались новые настройки обвязки"
    if "link" in got:
        return "остался новый конфиг линка"
    return ""


def env_unreverted(sections: Iterable[str], error: str) -> str:
    """Окружение и линк не применились, и прежнее не вернулось: «вернул прежнюю» было бы неправдой. Хвост про
    связь — только когда не вернулся линк: по нему идёт канал к серверу."""
    return _env_unreverted(sections, esc(error))


def _env_unreverted(sections: Iterable[str], why: str) -> str:
    got = list(sections)
    left = unreverted_left(got)
    tail = "Загляни в «🩺 Здоровье»" + ("; связь с сервером AWG может пропасть" if "link" in got else "")
    return (f"🔴 Сервер AWG прислал конфигурацию шлюза, но она не применилась: {why}. "
            f"Вернуть прежнюю не удалось" + (f" — на шлюзе {left}" if left else "") + f". {tail}")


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
    return _token_failed(esc(error))


def _token_failed(why: str) -> str:
    return f"⚠️ Токен бота с сервера AWG не применён: {why}"


# итог, ждавший долга перевыставления обвязки, сложился: такт перевыставил обвязку, отказ выше закрыт
ENV_SETTLED: Final = "✅ Конфигурация шлюза с сервера AWG применена: обвязка перевыставлена"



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


# обвязка занята — транзакция не начиналась, вопрос задан заново
UPLINK_BUSY: Final = "⚠️ Новый конфиг аплинка не применён: агент применяет другую конфигурацию шлюза"
# не поднялся, прежний вернёт отложенный откат (его итог — `ROLLED_BACK["deferred"]`)
UPLINK_REVERT_PENDING: Final = "⚠️ Новый конфиг аплинка не поднялся — прежний верну отложенным откатом"


def emergency(same_device: bool) -> str:
    """Аплинк молчал, вопрос висел — новый конфиг применён без подтверждения."""
    tail = "ключ устройства тот же" if same_device else "сервер AWG выдал его этому шлюзу"
    return f"⚠️ Аплинк молчал 10 мин — применил новый конфиг с сервера AWG без подтверждения: {tail}"


def _uplink_refused_words(why: str) -> str:
    """`why` — причина разметкой; пусто — без неё."""
    return "⚠️ Новый конфиг аплинка не применён" + (f": {why}" if why else "")


def _uplink_revert_failed_words(why: str) -> str:
    return ("🔴 Новый конфиг аплинка не поднялся, прежний вернуть не удалось" + (f": {why}" if why else "") +
            ". Загляни в «🩺 Здоровье»; связь с сервером AWG может пропасть")


def uplink_refused(error: object) -> str:
    """Пояснение итога: причина — текст системы как есть."""
    return _uplink_refused_words(html.escape(str(error or "ошибка"), quote=False))


def uplink_revert_failed(back_why: object, error: object = "") -> str:
    """Пояснение итога: причина — текст системы как есть."""
    return _uplink_revert_failed_words(html.escape(str(back_why or error or "ошибка"), quote=False))



# ── шаблоны ──────────────────────────────────────────────────────────────────

def _keys(listed: str) -> list[str]:
    return [k for k in listed.split(", ") if k]


# Пояснение итога по коду: (текст системы, о чём — имена строчными) → строка. Причины словами
# нет — текст системы прямо в строке, как прежде; пустой — общее «ошибка», как у отказа
# аплинка и почты.
_NOTES: Final[dict[str, Callable[[str, list[str]], str]]] = {
    "env_failed": lambda why, keys: env_failed(keys, why or "ошибка"),
    "env_unreverted": lambda why, keys: env_unreverted(keys, why or "ошибка"),
    "env_settled": lambda why, keys: ENV_SETTLED,
    "mail_ok": lambda why, keys: MAIL_OK,
    "mail_gone": lambda why, keys: MAIL_GONE,
    "mail_check_failed": lambda why, keys: mail_failed(mail_why(why), MAIL_FIX_TAIL),
    "bot_failed": lambda why, keys: token_failed(why or "ошибка"),
    "uplink_recovered": lambda why, keys: ROLLED_BACK["interrupted"],
    "uplink_recover_failed": lambda why, keys: ROLLBACK_FAILED["interrupted"],
    "uplink_emergency": lambda why, keys: emergency(False),
    "uplink_emergency_same": lambda why, keys: emergency(True),
    "uplink_refused": lambda why, keys: uplink_refused(why),
    "uplink_reverted": lambda why, keys: UPLINK_REVERTED,
    "uplink_revert_failed": lambda why, keys: uplink_revert_failed(why),
    "uplink_revert_pending": lambda why, keys: UPLINK_REVERT_PENDING,
    "uplink_busy": lambda why, keys: UPLINK_BUSY,
}


# Пояснение с причиной (`reason`, `key`, `n`): (причина разметкой, о чём — имена) → строка; слова причины — по
# своему перечню кодов (документ — `cfg_why`, обвязка аплинка — `uplink_why`)
_CAUSED: Final[dict[str, tuple[Callable[[str, str, int], str], Callable[[str, list[str]], str]]]] = {
    "env_failed": (cfg_why, lambda why, keys: _env_failed(keys, why)),
    "env_unreverted": (cfg_why, lambda why, keys: _env_unreverted(keys, why)),
    "bot_failed": (cfg_why, lambda why, keys: _token_failed(why)),
    "uplink_refused": (lambda c, k, n: uplink_why(c), lambda why, keys: _uplink_refused_words(why)),
    "uplink_revert_failed": (lambda c, k, n: uplink_why(c), lambda why, keys: _uplink_revert_failed_words(why)),
}


def _cause(words: str, os_text: str) -> str:
    """Причина словами и текст системы следом в скобках моноширинно: пояснение — одна строка итога."""
    if not os_text:
        return words
    cut = os_text if len(os_text) <= OS_SHOWN else os_text[:OS_SHOWN - 1] + "…"
    return f"{words} (<code>{html.escape(cut, quote=False)}</code>)"


def note_line(note: object) -> str:
    """Строка пояснения `{code, os?, names?, reason?, key?, n?}`; незнакомый код или не запись — пусто. Причина
    названа и слова у неё есть — словами; иначе — как прежде, текстом системы."""
    if not isinstance(note, Mapping):
        return ""
    code = str(note.get("code") or "")
    os_text, keys = str(note.get("os") or "").strip(), _keys(str(note.get("names") or ""))
    caused = _CAUSED.get(code)
    reason = str(note.get("reason") or "")
    if caused is not None and reason:
        n = note.get("n")
        words = caused[0](reason, str(note.get("key") or ""), n if isinstance(n, int) and not isinstance(n, bool) else 0)
        if words:
            return caused[1](_cause(words, os_text), keys)
    plain = _NOTES.get(code)
    if plain is None:
        return ""
    return plain(os_text, keys)


@template(ev.evt_gateway_cfg_applied)
def _applied(s: Shown) -> str:
    return applied([str(k) for k in items(s, "sections")], (note_line(n) for n in items(s, "notes")))


@template(ev.evt_gateway_cfg_rejected)
def _rejected(s: Shown) -> str:
    return rejected(cfg_why(text(s, "reason"), text(s, "key")))


@template(ev.evt_gateway_uplink_apply_failed, variants=["refused"])
def _uplink_refused(s: Shown) -> str:
    return lines(_uplink_refused_words(uplink_why(text(s, "reason"))), os_line(s))


@template(ev.evt_gateway_uplink_apply_failed, variants=["reverted"])
def _uplink_reverted(s: Shown) -> str:
    return UPLINK_REVERTED


@template(ev.evt_gateway_uplink_apply_failed, variants=["revert_failed"])
def _uplink_revert_failed(s: Shown) -> str:
    # почему не вернулся прежний важнее, чем почему не поднялся новый — как и прежде
    back = text(s, "back_why")
    return lines(_uplink_revert_failed_words(uplink_why(back or text(s, "reason"))), os_line(s),
                 os_line(s, "back_os"))


def _const(words: str) -> TemplateFn:
    return lambda s: words


for _case in ROLLED_BACK:
    template(ev.evt_gateway_uplink_rolled_back, variants=[_case])(_const(ROLLED_BACK[_case]))
    template(ev.evt_gateway_uplink_rollback_failed, variants=[_case])(_const(ROLLBACK_FAILED[_case]))


@template(ev.evt_gateway_uplink_emergency_applied)
def _emergency(s: Shown) -> str:
    return emergency(bool(s.get("same_device")))
