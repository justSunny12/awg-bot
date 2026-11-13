"""firewall.py — «🛡 SSH-доступ» сервера AWG над клиентом агента: чтения раздела, сборка — здесь.

Тексты и клавиатура раздела, отказ «порт здесь не меняется» и приглашение «🅿️ Порт» читают
состояние словарём с прежними ключами (`enabled`, `raw_allow`, `allow`, `ssh_port`, `listening`,
`drift`, `sshd_down`, `owner`, `owner_*`, `admin_ips`, `unresolved`, …). Вид (`view`) собирается
из ответов агента под теми же ключами: фильтр входа (`firewall.state`), порт sshd
(`sshaccess.port`), владелец конфига sshd (`sshaccess.owner`).

Обходы агента. Раздел — одна пачка из трёх чтений. Владелец конфига, которого служба хоста не
назвала, — «владельца не видно», и раздел рисуется: смена порта спросит его заново и на «не
узнать» откажет (как прежде). Состояние фильтра или порта не прочитано — отказ наверх: «не узнать»
не превращается в «выключено».

Строка «⚠️ Не резолвятся» ведёт на полный список ссылкой на бота — имя бота даёт вызывающий
(из `getMe` своего бота, `bot_name`).

Адрес в список («➕ Адрес») добавляет модуль фильтра (`allow_add`): он же разбирает каждую запись и
отказывает на первой негодной, перевыставляет таблицу и даёт слово шлюзам. Бот только делит ввод на
записи и сверяет то, чего договор не несёт: пустой ввод (слова прежние), записей больше, чем договор
берёт за раз (переспрос «пришли частями»), и запись длиннее предела договора — её разбирает сам тем
же разбором, что модуль, чтобы назвать её прежними словами.
"""
from __future__ import annotations

import logging
from typing import Any, Final

from awgbot.agent.firewall.model import Added, Entries, Entry, FwState
from awgbot.agent.sshaccess.model import PortFact, SshdOwner
from awgbot.bot import keyboards as kb
from awgbot.bot import paging, texts
from awgbot.bot.inputs import ceiling
from awgbot.bot.screens import bridge
from awgbot.bot.texts.refusals import firewall as words
from awgbot.common.nets import classify
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.bot.screens.firewall")

MODULES: Final = frozenset({"firewall", "sshaccess"})   # без них (гостевой экземпляр) раздела нет
SCREEN: Final = "fw"                                     # имя списка адресов у листания
ENTRY_MAX: Final = ceiling(Entry)                        # запись списка входа — предел договора
ENTRIES_MAX: Final = ceiling(Entries)                    # записей за один ввод — предел договора
EMPTY: Final = "пусто: жду адрес, подсеть или имя"


def too_many(limit: int) -> str:
    """Записей в одном вводе больше, чем договор берёт за раз."""
    return f"за один раз — не больше {limit} записей: пришли список частями"


async def bot_name(bot: Any) -> str:
    """Имя бота для ссылки «Не резолвятся» — из `getMe` (aiogram помнит ответ); бота нет — пусто."""
    if bot is None:
        return ""
    me = await bot.me()
    return str(me.username or "")


def agent_of_event() -> Any | None:
    """Клиент агента текущего события, если у сборки есть фильтр входа и порт sshd; иначе (вызов
    вне события) — `None`: раздел идёт прежним путём."""
    agent = bridge.get("agent")
    if agent is None or not MODULES <= set(getattr(agent, "modules", ())):
        return None
    return agent


def _owner(found: SshdOwner | None) -> dict[str, Any]:
    if found is None:
        return {"owner": "", "owner_where": "", "owner_port": None, "owner_detail": "", "owner_files": []}
    return {"owner": found.kind, "owner_where": found.where,
            "owner_port": None if found.port is None else int(found.port),
            "owner_detail": found.detail, "owner_files": list(found.files)}


def compose(state: FwState, port: PortFact, owner: SshdOwner | None, bot_username: str = "") -> dict[str, Any]:
    """Вид раздела из ответов агента (см. шапку); `owner` `None` — владельца не видно."""
    listening = None if port.listening is None else int(port.listening)
    return {"enabled": state.enabled, "present": state.present, "trial": int(state.trial_left_s),
            "ufw": state.ufw, "firewalld": state.firewalld,
            "listening": listening, "drift": port.drift, **_owner(owner),
            # порты не прочитаны (служба хоста не ответила) — не «sshd не запущен»
            "sshd_down": port.known and listening is None,
            "ssh_port": int(state.ssh_port), "allow": list(state.allow4) + list(state.allow6),
            "raw_allow": list(state.allow), "unresolved": list(state.unresolved), "held": list(state.held),
            # устройства администратора — и при выключенном фильтре: строка «из туннеля» о них
            "admin_ips": [str(a) for a in state.admins],
            "nat": state.nat, "bot_username": bot_username or ""}


async def view(agent: Any, bot_username: str = "") -> dict[str, Any]:
    """Вид раздела одной пачкой (см. шапку)."""
    state, port, owner = await agent.batch(
        agent.firewall.state.call(), agent.sshaccess.port.call(), agent.sshaccess.owner.call(), partial=True)
    for got in (state, port):
        if isinstance(got, ApiError):
            raise got
    if isinstance(owner, ApiError):
        # раздел рисуется и без владельца; смена порта читает его заново и на «не узнать» откажет
        log.warning("firewall: владелец sshd_config не прочитан: %s %s", owner.name, owner.data)
        owner = None
    return compose(state, port, owner, bot_username)


def parts(st: dict[str, Any], chat_id: int) -> tuple[str, Any]:
    """(текст, клавиатура) раздела по виду `st`; страница списка адресов — по чату."""
    return texts.settings_firewall_text(st), kb.settings_firewall(st, page=paging.page_of(chat_id, SCREEN))


async def screen(agent: Any, chat_id: int, bot_username: str = "") -> tuple[str, Any]:
    """(текст, клавиатура) раздела «🛡 SSH-доступ» над агентом."""
    return parts(await view(agent, bot_username), chat_id)


# ── «➕ Адрес» ─────────────────────────────────────────────────────────────────
def entries_of(raw: str) -> list[str]:
    """Записи ввода — через запятые и пробелы, без повторов, в порядке ввода."""
    out: list[str] = []
    for tok in str(raw).replace(",", " ").split():
        if tok not in out:
            out.append(tok)
    return out


def input_problem(entries: list[str]) -> str | None:
    """Что с вводом не так до обращения к агенту (простой текст) или `None` (см. шапку)."""
    if not entries:
        return EMPTY
    if len(entries) > ENTRIES_MAX:
        return too_many(ENTRIES_MAX)
    if any(len(e) > ENTRY_MAX for e in entries):
        # длиннее предела договора — разбор здесь, по порядку ввода: первая негодная — прежними словами
        for e in entries:
            try:
                classify(e)
            except ValueError as err:
                return words.entry_words(e, str(err))
    return None


async def allow_add(agent: Any, entries: list[str]) -> list[str]:
    """Добавить записи в список действием модуля от приславшего; ответ — что добавлено (уже бывшие в
    списке пропущены). Таблицу служба хоста не поставила — настройка записана, строка в журнал:
    таблицу доставит сверка."""
    got: Added = await agent.firewall.allow_add(entries)
    r = got.refused
    if r is not None:
        log.warning("firewall: %s", words.host_words(r.op, r.code, r.why, r.detail))
    return list(got.entries)


__all__ = ["EMPTY", "ENTRIES_MAX", "ENTRY_MAX", "MODULES", "agent_of_event", "allow_add", "bot_name", "compose",
           "entries_of", "input_problem", "parts", "screen", "too_many", "view"]
