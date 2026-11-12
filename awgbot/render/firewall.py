"""firewall.py — тексты событий файервола: проверка входа при правке списка
адресов SSH-доступа (начало и итоги), порт sshd ушёл с порта фильтра, фильтр
открыт всем.

Слова те же, что у прежних функций текста (`domain/notices/firewall`) и строк
на месте выпуска (`domain/services/sshaccess`, `domain/gwssh`): там они теперь
берутся отсюда. Каждое сообщение проверки входа говорит, что меняется и кто
это начал (канал и пользователь).
"""
from __future__ import annotations

import html
from typing import Iterable

from awgbot.proto import events as ev
from awgbot.render.events import Shown, template
from awgbot.render.words import esc_q, items, num, text

_WHAT = "список адресов, которым разрешён SSH-доступ к серверу"
_WHAT_IN = "списке адресов, которым разрешён SSH-доступ к серверу"
NAMES_SHOWN = 5                    # имён в «фильтр открыт всем»; дальше — «[+N]»

# Канал действия словами: ключ → (именительный — «(SSH, user: …)», родительный — «отмена из …»).
# Единственное место, где канал превращается в слово; новый канал — одна строка.
CHANNELS: dict[str, tuple[str, str]] = {
    "ssh": ("SSH", "SSH"),
    "bot": ("бот", "бота"),
}


def channel_words(channel: object) -> tuple[str, str] | None:
    """Слова канала. Ключ ищется без учёта регистра: в записях прежних выпусков
    канал терминала написан как «SSH». Канала нет в таблице — None."""
    return CHANNELS.get(str(channel or "").strip().lower())


def _plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    return few if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else many


def span(seconds: int) -> str:
    """Срок словами в винительном падеже («через …»): «3 минуты»; не целое число
    минут — секундами, без округления («90 секунд»). Один счёт для чата и терминала."""
    s = max(1, int(seconds))
    if s % 60:
        return f"{s} {_plural(s, 'секунду', 'секунды', 'секунд')}"
    n = s // 60
    return f"{n} {_plural(n, 'минуту', 'минуты', 'минут')}"


def by_words(channel: object, user: object) -> str:
    """Кто начал: «(SSH, user: root)»."""
    words = channel_words(channel)
    # канал не из таблицы — как записан: заголовок не теряет, кто начал
    chan, who = words[0] if words else str(channel or ""), str(user or "")
    inside = ", ".join(x for x in (esc_q(chan), f"user: {esc_q(who)}" if who else "") if x)
    return f" ({inside})" if inside else ""


def _lines(addrs: Iterable[object]) -> str:
    return "\n".join(f"<code>{esc_q(str(a))}</code>" for a in addrs)


def changes(new: list[object], was: list[object] | None) -> str:
    """Что меняется: добавленные и удалённые адреса; фильтр включается впервые
    (`was` — None) — список, которым доступ ограничивается."""
    if was is None:                                   # фильтра не было: вход был открыт со всех адресов
        return "Доступ ограничен адресами:\n" + _lines(new) if new else "Доступ открыт со всех адресов"
    added = [a for a in new if a not in was]
    removed = [a for a in was if a not in new]
    parts = []
    if added:
        parts.append("Добавлены адреса:\n" + _lines(added))
    if removed:
        parts.append("Удалены адреса:\n" + _lines(removed))
    return "\n\n".join(parts) or "Список адресов прежний"


def returned(was: list[object] | None) -> str:
    """К чему вернулись: прежний список или доступ со всех адресов."""
    if not was:
        return "Возвращён доступ со всех адресов"
    return "Возвращён список адресов:\n" + _lines(was)


def cancelled(channel: object) -> str:
    """Откуда пришла отмена: «отмена из бота». Кто отменил, не назван (итог
    записан прежним выпуском) или канал не из таблицы — просто «отмена»."""
    words = channel_words(channel)
    return f"отмена из {words[1]}" if words else "отмена"


def trial_started(by: str, seconds: int, change: str) -> str:
    """Сообщение о начале проверки входа: под ним — «Подтвердить», «Откатить сейчас» и «Скрыть».
    `by` — кто начал (by_words), `change` — что меняется (changes)."""
    return (f"<b>Внесены изменения в {_WHAT}{by}</b>\n"
            f"Проверь вход новым подключением и подтверди изменения, или они будут отменены через "
            f"{span(seconds)}.\n\n"
            f"{change}")


def trial_confirmed(by: str, change: str) -> str:
    return f"<b>Изменён {_WHAT}{by}</b>\n\n{change}"


def trial_rolled(cancel: str, back: str) -> str:
    return f"Изменения в {_WHAT_IN}, <b>не применены</b> — {cancel}\n\n{back}"


def trial_expired(back: str) -> str:
    return (f"Изменения в {_WHAT_IN}, <b>не применены</b> — не получено подтверждение\n\n"
            f"{back}")


def trial_cut(back: str) -> str:
    return (f"Изменения в {_WHAT_IN}, <b>не применены</b> — прервано другим действием, попробуй снова\n\n"
            f"{back}")


# ── порт sshd и фильтр, открытый всем ────────────────────────────────────────

def server_port_followed(conf: object, listening: object, owner: str) -> str:
    """Сервер: порт sshd сменила другая программа — фильтр перешёл на него."""
    who = "OMV" if owner == "omv" else "другой процесс"
    return (f"🛡 Порт SSH на сервере изменился: <code>{conf}</code> → <code>{listening}</code> "
            f"(задал {who}). Фильтр переведён на новый порт. Если снаружи стоит "
            "файервол провайдера — открой в нём новый порт")


def server_port_locked(listening: object, conf: object) -> str:
    return (f"⚠️ <code>sshd</code> слушает порт <code>{listening}</code>, а фильтр держит "
            f"<code>{conf}</code> — вход снаружи и из туннеля закрыт. Нажми «🅿️ Изменить порт» → "
            f"<code>{listening}</code> или верни <code>sshd</code> на <code>{conf}</code>")


def open_to_all(bad: list[str]) -> str:
    names = ", ".join(f"<code>{html.escape(n)}</code>" for n in bad[:NAMES_SHOWN]) + (
        f" [+{len(bad) - NAMES_SHOWN}]" if len(bad) > NAMES_SHOWN else "")
    return (f"⚠️ Фильтр снаружи: доменные имена из списка адресов не резолвятся ({names}), сохранённых "
            "IP-адресов нет.\nSSH-доступ временно открыт для любых адресов (вход только по ключам). "
            "Проверь DNS сервера или добавь адрес: ⚙️ Настройки → 🛡 SSH-доступ → «➕ Адрес»")


# кто сменил порт sshd на шлюзе: OMV, другая программа, правка мимо бота; не узнать — никого
GW_OWNER_OMV, GW_OWNER_OTHER, GW_OWNER_MANUAL = "omv", "other", "manual"


def gateway_who(owner: str | None) -> str:
    if owner is None:
        return ""
    if owner == GW_OWNER_MANUAL:
        return " — <code>sshd_config</code> правили мимо бота"
    return f" (задал {'OMV' if owner == GW_OWNER_OMV else 'другой процесс'})"


def gateway_port_followed(cur: object, port: object, who: str, ok: bool) -> str:
    """Шлюз: порт sshd сменился; `who` — gateway_who, `ok` — таблица перевыставлена."""
    tail = ("Фильтр переведён на новый порт: из туннеля, из локальной сети "
            "и снаружи" if ok else
            "Таблицу перевыставить не удалось — повторю через несколько минут; "
            "пока сервер по линку стучится в старый порт")
    return f"🛡 Порт SSH на шлюзе изменился: <code>{cur}</code> → <code>{port}</code>{who}. {tail}"


# ── шаблоны ──────────────────────────────────────────────────────────────────

def _was(s: Shown) -> list[object] | None:
    return None if s.get("was") is None else items(s, "was")


def _by(s: Shown) -> str:
    return by_words(s.get("by_channel"), s.get("by_user"))


@template(ev.evt_firewall_applied_unconfirmed)
def _started(s: Shown) -> str:
    return trial_started(_by(s), num(s, "seconds"), changes(items(s, "allow"), _was(s)))


@template(ev.evt_firewall_change_confirmed)
def _confirmed(s: Shown) -> str:
    return trial_confirmed(_by(s), changes(items(s, "allow"), _was(s)))


@template(ev.evt_firewall_rolled_back, variants=["cancelled"])
def _rolled(s: Shown) -> str:
    return trial_rolled(cancelled(s.get("ended_by")), returned(items(s, "returned")))


@template(ev.evt_firewall_rolled_back, variants=["expired"])
def _expired(s: Shown) -> str:
    return trial_expired(returned(items(s, "returned")))


@template(ev.evt_firewall_rolled_back, variants=["cut"])
def _cut(s: Shown) -> str:
    return trial_cut(returned(items(s, "returned")))


@template(ev.evt_firewall_ssh_port_followed, variants=["server"])
def _port_followed_server(s: Shown) -> str:
    return server_port_followed(num(s, "before"), num(s, "after"), text(s, "owner"))


@template(ev.evt_firewall_ssh_port_followed, variants=["gateway"])
def _port_followed_gateway(s: Shown) -> str:
    owner = s.get("owner")
    return gateway_port_followed(num(s, "before"), num(s, "after"), gateway_who(None if owner is None else str(owner)),
                                 True)


@template(ev.evt_firewall_ssh_port_followed, variants=["reassert_failed"])
def _port_followed_failed(s: Shown) -> str:
    owner = s.get("owner")
    return gateway_port_followed(num(s, "before"), num(s, "after"), gateway_who(None if owner is None else str(owner)),
                                 False)


@template(ev.evt_firewall_ssh_port_locked)
def _port_locked(s: Shown) -> str:
    return server_port_locked(num(s, "listening"), num(s, "conf"))


@template(ev.evt_firewall_ssh_open_to_all)
def _open_to_all(s: Shown) -> str:
    return open_to_all([str(n) for n in items(s, "names")])
