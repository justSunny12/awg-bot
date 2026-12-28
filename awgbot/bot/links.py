"""links.py — какой экран открывает параметр `/start` и имя своего бота для ссылок `t.me/…?start=`.

Грамматика параметра (построение и разбор) — одна, в `awgbot/render/links.py`: по ней тексты строят ссылки,
и по ней же бот их разбирает. Здесь — только «разобранный параметр → экран роли»: разборщики ссылок
администратора (шапка главной, карточки, уведомления), пользователя (подписка, РФ-доступ, устройство) и гостя
(РФ-доступ, устройство).

Метка «-n» — последней, у ссылок из уведомлений и следов событий: экран открывается новым сообщением внизу,
а не на месте живого меню где-то выше («ничего не произошло»). Её ставит `mark_new` — точка отправки
уведомлений и следы событий, которые остаются в чате отдельным сообщением; у ссылок экранов и итогов на месте
меню метки нет никогда. Коды приглашений метку не получают и не теряют: у пользователя код проверяется по
исходному параметру.
"""
from __future__ import annotations

import re
from typing import Any

from awgbot.render import links as grammar

NEW = "-n"

# слово без id → вид экрана администратора; прежние ссылки на экраны РФ открывают трафик
_ADMIN_WORDS = {
    grammar.ONLINE: "online",
    grammar.EXPIRING: "expiring",
    grammar.UNASSIGNED: "unassigned",
    grammar.UPD: "set_upd",                            # экран раздела настроек «⬆️ Обновления»
    grammar.CHANGES: "changes",                        # он же с раскрытым списком изменений
    grammar.TRAFFIC: "traffic",
    grammar.TRAFFIC_LOCAL: "traffic",
    grammar.MIGRATION: "migration",
    grammar.GATEWAYS: "set_rt",                        # корень «🛰 Шлюзы» — раздел общего механизма настроек
}
# слово с id (хвост «-t» допустим) → вид экрана администратора
_ADMIN_HEADS = {
    grammar.TRAFFIC: "traffic_dev",
    grammar.TRAFFIC_LOCAL: "traffic_dev",
    grammar.EXTEND: "cl",                              # «продлить» — в карточке
    grammar.GW: "gw",
    grammar.CL: "cl",
    grammar.DEV: "dev",
    grammar.MIGRATION: "migration_cl",
}
_CLIENT_WORDS = {grammar.SUB: "sub", grammar.RF: "rf"}
# вид «весь список», ставший экраном раздела → вид экрана администратора: ссылка та же, что в отправленных сообщениях,
# а рамки «всего списка» у экрана нет
_ADMIN_LISTS = {grammar.MIGDROP: "mig_dropping", grammar.PEERNETS: "gw_peers"}
# то же со слотом в ref: без слота такой ссылки не бывает; у связи подсетей шлюза своего экрана нет — его подсети
_ADMIN_SLOT_LISTS = {grammar.GWNETS: "gw_nets", grammar.GWPEERS: "gw_nets", grammar.DRIFT: "gw_drift"}


def bot_name(port: Any) -> str:
    """Имя своего бота для ссылок `t.me/…?start=` — тем же путём, что у главной администратора; пусто — ссылки
    текстом."""
    return str(port.identity().username or "")


def parse_admin(payload: str) -> tuple[str, int] | None:
    """Ссылка шапки, карточек и уведомлений администратора → (вид экрана реестра, ref) или None. Ссылка на список — только
    на тот, что стал экраном раздела; прочие списки открывает `bot/lists`."""
    listed = grammar.parse(payload)
    if listed is not None:
        kind = _ADMIN_LISTS.get(listed.kind)
        if kind is not None:
            return None if listed.ref or listed.key else (kind, 0)
        kind = _ADMIN_SLOT_LISTS.get(listed.kind)
        return None if kind is None or not listed.ref or listed.key else (kind, listed.ref)
    p = grammar.parse_param(payload)
    if p is None:
        return None
    if p.ref is None:
        kind = _ADMIN_WORDS.get(p.word)
        return None if kind is None else (kind, 0)
    head = _ADMIN_HEADS.get(p.word)
    return None if head is None else (head, p.ref)


def parse_client(payload: str) -> tuple[str, int] | None:
    """«sub», «rf», «dev-<id>» → (вид экрана, ref); иначе None (код приглашения)."""
    p = grammar.parse_param(payload)
    if p is None:
        return None
    if p.ref is None:
        kind = _CLIENT_WORDS.get(p.word)
        return None if kind is None else (kind, 0)
    if p.word == grammar.DEV and not p.t:
        return "dev", p.ref
    return None


def parse_guest(payload: str) -> tuple[str, int] | None:
    """«rf», «dev-<id>» → (вид экрана, ref): те же экраны, что у пользователя, кроме подписки — её у гостя нет."""
    screen = parse_client(payload)
    return None if screen is not None and screen[0] == "sub" else screen


def is_screen(payload: str) -> bool:
    """Ссылка на экран или экран «весь список» любой роли (без метки «-n»)."""
    return parse_admin(payload) is not None or parse_client(payload) is not None or grammar.is_list(payload)


def strip_new(payload: str) -> tuple[str, bool]:
    """(ссылка без «-n», была ли метка); «-n» снимается, только если без неё остаётся ссылка на экран —
    код приглашения, оканчивающийся на «-n», цел."""
    if payload.endswith(NEW) and is_screen(payload[:-len(NEW)]):
        return payload[:-len(NEW)], True
    return payload, False


_HREF = re.compile(r'(href="https://t\.me/[A-Za-z0-9_]+\?start=)([A-Za-z0-9_-]{1,64})(")')


def _mark(m: re.Match[str]) -> str:
    p = m.group(2)
    # метка, вытолкнувшая параметр за 64 знака, — Telegram перестаёт считать текст ссылкой
    if p.endswith(NEW) or not is_screen(p) or len(p) + len(NEW) > 64:
        return m.group(0)
    return m.group(1) + p + NEW + m.group(3)


def mark_new(text: str) -> str:
    """Каждой ссылке на экран или список в тексте уведомления — метка «-n» (один раз: повторный проход ничего
    не меняет). Прочие ссылки и голые адреса — как есть."""
    if not text or "?start=" not in text:
        return text
    return _HREF.sub(_mark, text)


__all__ = ["NEW", "bot_name", "is_screen", "mark_new", "parse_admin", "parse_client", "parse_guest", "strip_new"]
