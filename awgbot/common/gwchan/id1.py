"""id1.py — новая форма канала ВПС ↔ шлюз: возможность `id1`.

Под возможностью — одна идея: человек шлюза назван описателем идентичности,
а Telegram — адаптер, которого может не быть. Отсюда: описатель в ответе
сопряжения и раздел `admin` документа, раздел `bot` вместо `token`, перечень
адаптеров в снимке и в первом сообщении сервера вместо имени одного бота.

Шлюз объявляет возможность всегда; сервер — только шлюзу, который её назвал:
шлюз прежнего выпуска получает первое сообщение сервера прежним, байт в байт.
Новой формой стороны говорят, только когда возможность есть у обеих.

Разбор строгий: лишнее поле, не тот тип, значение не по форме — отказ раздела
целиком (`CfgError`, причина — кодовым словом).
"""
from __future__ import annotations

import re
from typing import Final, Iterable

from awgbot.common import idwire
from awgbot.common.gwchan.gwcfg.doc import CfgError
from awgbot.common.gwchan.gwcfg.prints import section_print

CAP: Final = "id1"

# Прежняя форма — замороженные перечни выпуска, с которого идёт обновление: по ним
# строятся эталоны провода, и шлюзу без `id1` сервер говорит ровно ими.
CAPS_PRIOR: Final[tuple[str, ...]] = ("cfg1", "confirm1", "token1", "keep1", "upd1", "rekey2", "join1", "rsv1",
                                      "quo1", "rsvtg1")
SERVER_CAPS_PRIOR: Final[tuple[str, ...]] = ("cfg1", "confirm1", "token1", "keep1", "restore1")
SECTIONS_PRIOR: Final[tuple[str, ...]] = ("server", "env", "link", "mail", "token", "uplink", "reserve", "quorum")
QUESTION_SECTIONS_PRIOR: Final[tuple[str, ...]] = ("uplink", "mail", "keep")

# Новая форма. Администратор раньше бота: новый бот поднимается уже при принятых
# привязках. В очереди вопросов аплинк первый (дорога шлюза в Telegram),
# администратор второй (от него зависит, кто отвечает на остальные в чате).
SECTIONS: Final[tuple[str, ...]] = ("server", "env", "link", "mail", "admin", "bot", "uplink", "reserve", "quorum")
QUESTION_SECTIONS: Final[tuple[str, ...]] = ("uplink", "admin", "mail", "keep")

ADAPTERS_MAX: Final = 4
JOIN_REFUSED_VERSION: Final = "version"                  # отказ сопряжения шлюзу без `id1`
_TOKEN: Final = re.compile(r"[0-9]{5,}:[A-Za-z0-9_-]{20,}\Z")
_HANDLE: Final = re.compile(r"[A-Za-z0-9_]{1,32}\Z")
_LABEL_MAX: Final = 64


def gateway_caps() -> tuple[str, ...]:
    """Что шлюз объявляет в `hello` и в `hello` сопряжения."""
    return CAPS_PRIOR + (CAP,)


def server_caps(gateway: Iterable[str]) -> tuple[str, ...]:
    """Что сервер объявляет шлюзу в первом сообщении: `id1` — только назвавшему её."""
    return SERVER_CAPS_PRIOR + (CAP,) if CAP in tuple(gateway) else SERVER_CAPS_PRIOR


def spoken(own: Iterable[str], peer: Iterable[str]) -> bool:
    """Говорят ли стороны новой формой: возможность есть у обеих."""
    return CAP in tuple(own) and CAP in tuple(peer)


# ── раздел bot ───────────────────────────────────────────────────────────────

def check_bot(raw: object) -> dict[str, str]:
    """Раздел `bot`: `{"p": "telegram", "token": …}` — включить или сменить бота
    шлюза; `{"p": ""}` — шлюз без бота."""
    if not isinstance(raw, dict):
        raise CfgError("bot: not_dict")
    provider = raw.get("p")
    if provider == "":
        if set(raw) != {"p"}:
            raise CfgError("bot: extra_key")
        return {"p": ""}
    if provider != idwire.PROVIDER:
        raise CfgError("bot: provider")
    if set(raw) != {"p", "token"}:
        raise CfgError("bot: extra_key")
    token = raw.get("token")
    if not isinstance(token, str) or _TOKEN.match(token) is None:
        raise CfgError("bot: token")
    return {"p": idwire.PROVIDER, "token": token}


def bot_from_token(token_section: object) -> dict[str, str]:
    """Раздел `token` прежней формы — как раздел `bot`: шлюз новой версии с
    сервером прежнего выпуска принимает токен тем же путём."""
    if not isinstance(token_section, dict):
        raise CfgError("bot: not_dict")
    return check_bot({"p": idwire.PROVIDER, "token": token_section.get("value")})


def bot_print(section: dict[str, str]) -> str:
    """Отпечаток раздела `bot`; у «без бота» — свой, отличный от любого токена."""
    return section_print("bot", f"p={section['p']}\ntoken={section.get('token', '')}\n")


# ── раздел admin ─────────────────────────────────────────────────────────────

def check_admin(raw: object) -> list[dict[str, str]]:
    """Раздел `admin` — описатель администратора; пустой — привязок Telegram нет."""
    try:
        return idwire.check_descriptor(raw)
    except idwire.IdWireError as e:
        raise CfgError(f"admin: {e}") from None


def admin_print(descriptor: list[dict[str, str]]) -> str:
    """Отпечаток раздела `admin` — над номерами привязок."""
    return section_print("admin", idwire.descriptor_print(descriptor))


# ── адаптеры: снимок шлюза и первое сообщение сервера ────────────────────────

def check_adapters(raw: object) -> list[dict[str, str]]:
    """Перечень адаптеров `{"p", "handle", "name"}` (пустой — адаптеров нет):
    `handle` — короткое имя бота (идёт в ссылку), `name` — как его показывать."""
    if not isinstance(raw, list):
        raise CfgError("adapters: not_list")
    if len(raw) > ADAPTERS_MAX:
        raise CfgError("adapters: too_many")
    out: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise CfgError("adapters: not_dict")
        if set(item) != {"p", "handle", "name"}:
            raise CfgError("adapters: extra_key")
        handle, name = item.get("handle"), item.get("name")
        if item.get("p") != idwire.PROVIDER:
            raise CfgError("adapters: provider")
        if not isinstance(handle, str) or (handle and _HANDLE.match(handle) is None):
            raise CfgError("adapters: handle")
        if not isinstance(name, str) or len(name) > _LABEL_MAX:
            raise CfgError("adapters: name")
        out.append({"p": idwire.PROVIDER, "handle": handle, "name": name})
    return out


# ── ответ сопряжения ─────────────────────────────────────────────────────────

def check_join_box(raw: object) -> dict[str, object]:
    """Тело `join_ok` под ключом сопряжения: описатель администратора,
    адаптеры сервера, номер слота и его имя, как слот назван на сервере (пусто —
    шлюз оставляет имя из команды). Описатель применяется сразу — сопряжение и
    есть момент доверия."""
    if not isinstance(raw, dict):
        raise CfgError("join: not_dict")
    if set(raw) != {"admin", "server_adapters", "slot", "name"}:
        raise CfgError("join: extra_key")
    slot, name = raw.get("slot"), raw.get("name")
    if isinstance(slot, bool) or not isinstance(slot, int) or slot < 1:
        raise CfgError("join: slot")
    if not isinstance(name, str) or len(name) > _LABEL_MAX or (name and not name.isprintable()):
        raise CfgError("join: name")
    try:
        admin = idwire.check_descriptor(raw.get("admin"))
    except idwire.IdWireError as e:
        raise CfgError(f"join: admin {e}") from None
    return {"admin": admin, "server_adapters": check_adapters(raw.get("server_adapters")), "slot": slot, "name": name}
