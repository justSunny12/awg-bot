"""_id1.py — новая форма канала на шлюзе: какой формой говорить с сервером и раздел `admin`.

Форма — новая, когда сервер назвал её возможность в своём первом сообщении
(`role`): шлюз объявляет её всегда, сервер прежнего выпуска — нет. До `role` и
с таким сервером — прежняя форма во всём: перечень разделов, имена в ответе и
отпечатках снимка.

Раздел `admin` — описатель администратора сервера: какие аккаунты Telegram
назвать администратором шлюза. Молча он не применяется никогда: совпал со
стоящим — ничего не меняется; отличается — вопрос человеку на шлюзе, и пустое
стоящее не заглушка, а ровно опасный случай (первая привязка вместе с ботом с
сервера — панель шлюза и его SSH-доступ взломанному серверу). Отвечает только
администратор шлюза — в чате бота шлюза или root в терминале шлюза.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from awgbot.agent.gw._kit import Rec, log
from awgbot.agent.identity.model import BOUND_ELSEWHERE, BindingRef
from awgbot.common import idwire
from awgbot.common.gwchan import gwcfg, id1
from awgbot.proto.errors import ApiError

if TYPE_CHECKING:
    from awgbot.agent.gw.cfg.ops import Cfg

# причина отказа принять раздел — серверу в ответе и человеку в чате
ADMIN_FAILED: dict[str, str] = {
    BOUND_ELSEWHERE: "аккаунт Telegram уже привязан к другому участнику на шлюзе",
}
_ADMIN_FAILED_ELSE = "аккаунты администратора на шлюзе не заменены"


def spoken(c: "Cfg") -> bool:
    """Говорит ли шлюз с сервером новой формой: сервер назвал её возможность."""
    return id1.spoken(id1.gateway_caps(), c.p.svc.server_caps())


def names(c: "Cfg") -> tuple[str, ...]:
    """Перечень разделов документа той формы, которой говорят стороны."""
    return id1.SECTIONS if spoken(c) else gwcfg.SECTIONS


# ── раздел admin ─────────────────────────────────────────────────────────────

def standing(c: "Cfg") -> list[dict[str, str]] | None:
    """Описатель стоящего: привязки Telegram участника с ролью администратора
    шлюза, по порядку (первая — основная). Участника нет — пустой описатель;
    сборка без идентичности — `None` (раздела у неё нет)."""
    if c.identity is None:
        return None
    admin = c.identity.admin()
    if admin is None:
        return []
    return [{"p": idwire.PROVIDER, "s": str(b.subject), **({"h": str(b.handle)} if b.handle else {})}
            for b in admin.bindings if b.provider == idwire.PROVIDER]


def standing_print(c: "Cfg") -> str:
    got = standing(c)
    return id1.admin_print(got if got is not None else [])


def difference(c: "Cfg", value: Any) -> Rec:
    """Что изменит принятие: какие аккаунты добавятся и какие уберутся. Номер —
    всегда (по нему сверяют), имя — у добавляемых, только если его прислал
    сервер; у убираемых — как его знает шлюз."""
    mine = standing(c) or []
    server = value if isinstance(value, list) else []
    have = {e["s"] for e in mine}
    want = {str(e.get("s")) for e in server if isinstance(e, dict)}
    adds = [{"s": str(e.get("s")), "h": str(e.get("h") or "")} for e in server
            if isinstance(e, dict) and str(e.get("s")) not in have]
    drops = [{"s": e["s"], "h": e.get("h", "")} for e in mine if e["s"] not in want]
    return {"section": "admin", "adds": adds, "drops": drops}


def accept(c: "Cfg", value: Any) -> Rec:
    """Принять описатель с сервера: привязки Telegram администратора шлюза
    заменяются им, привязка терминала `cli:root` остаётся за ним; файл
    окружения — за основной привязкой. {"ok", "why"}; отказ — ничего не
    тронуто, вопрос остаётся."""
    if c.identity is None:
        return {"ok": False, "why": _ADMIN_FAILED_ELSE}
    try:
        descriptor = id1.check_admin(value)
    except gwcfg.CfgError as e:                       # отложенное значение испорчено: ничего не тронуто
        log.warning("gateway: аккаунты администратора с сервера AWG не приняты: %s", e)
        return {"ok": False, "why": _ADMIN_FAILED_ELSE}
    refs = [BindingRef(provider=idwire.PROVIDER, subject=e["s"], label="", handle=e.get("h", "")) for e in descriptor]
    try:
        c.identity.admin_put(refs + [BindingRef(provider="cli", subject="root", label="", handle="")])
    except ApiError as e:
        why = str(e.data.get("why") or "")
        log.warning("gateway: аккаунты администратора с сервера AWG не приняты: %s", why or e.name)
        return {"ok": False, "why": ADMIN_FAILED.get(why, _ADMIN_FAILED_ELSE)}
    if not c.p.svc.admin_mirror():
        log.warning("gateway: строка ADMIN_ID окружения не сведена с администратором — сведётся на старте")
    log.info("gateway: аккаунты администратора шлюза заменены описателем с сервера AWG")
    return {"ok": True, "why": ""}
