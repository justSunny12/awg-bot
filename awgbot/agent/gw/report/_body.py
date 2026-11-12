"""_body.py — что агент шлюза докладывает серверу каналом и что знает о сервере из
`role`: первый выход, роль слота и возможности сервера, версия сервера (условие
`needs_main` при команде обновления), адреса в туннеле своей сети (только
показ), пометка."""
from __future__ import annotations

import ipaddress
import re
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from awgbot.agent.gw.report.ops import Report

_SERVER_VERSION_RE: Final = re.compile(r"^\d+\.\d+\.\d+(\.\d+)?$")

FIRST_START_KEY: Final = "agent_first_start_at"
INSTALLED_SENT_KEY: Final = "gwlink_installed_sent"
INSTALLED_REPORT_WINDOW_S: Final = 3600
LINK_ROLE_KEY: Final = "gwlink_role"
LINK_STANDBY_KEY: Final = "gwlink_standby"
LINK_SLOT_NAME_KEY: Final = "gwlink_slot_name"
LINK_SERVER_CAPS_KEY: Final = "gwlink_server_caps"
LINK_SERVER_VERSION_KEY: Final = "gwlink_server_version"
LINK_LAN_VIRTUAL_KEY: Final = "gwlink_lan_virtual"
LINK_SERVER_BOT_KEY: Final = "gwlink_server_bot"

_LAN_VIRTUAL_MAX: Final = 64   # подсетей на слот у сервера (_LAN_SUBNETS_MAX) — двойников не больше


def server_version_of(r: "Report", raw: Any) -> str:
    """Версия сервера из `role` — данные с чужой машины: только форма X.Y.Z[.P],
    иначе — «old» (сервер, не приславший версию, старше 3.3.0)."""
    val = raw.strip() if isinstance(raw, str) else ""
    return val if len(val) <= 32 and _SERVER_VERSION_RE.match(val) else r.p.host.server_old()


def lan_virtual_of(r: "Report", raw: Any) -> list[str]:
    """Адреса в туннеле своей сети из `role` — данные с чужой машины, только
    для показа: список не длиннее 64, каждая запись — сеть (без битов хоста)
    с префиксом /16–/30 внутри диапазона, где может лежать пространство
    (10/8, 172.16/12). Что-то не так — поле целиком отбрасывается (пусто):
    показывать половину чужого списка незачем."""
    if not isinstance(raw, list) or len(raw) > _LAN_VIRTUAL_MAX:
        return []
    out: list[str] = []
    ranges = r.p.host.space_ranges()
    for item in raw:
        if not isinstance(item, str) or len(item) > 18:
            return []
        try:
            net = ipaddress.IPv4Network(item)
        except ValueError:
            return []
        if not 16 <= net.prefixlen <= 30 or not any(net.subnet_of(x) for x in ranges):
            return []
        if str(net) not in out:
            out.append(str(net))
    return out


# ── первый выход на связь после установки — серверу каналом ─────────────────

def first_start_note(r: "Report", fresh_db: bool) -> None:
    """Отметить первый запуск агента — только когда базы до этого запуска не
    было (её создал установщик). Обновлённый со старой версии агент отметки
    не имеет и не получает: иначе первый запуск после обновления сошёл бы за
    установку, и администратор получил бы «успешно настроен» по каждому шлюзу.
    Повторные запуски отметку не двигают."""
    db = r.p.db()
    if fresh_db and not db.get_state(FIRST_START_KEY):
        db.set_state(FIRST_START_KEY, r.clock.moment())
        r.p.svc.keep_base_note()                     # настройки по умолчанию — мерило чистоты установки


def installed_report_pending(r: "Report") -> bool:
    """Сказать ли серверу «установлен»: один раз, и только если агент
    впервые запустился меньше часа назад. Канала в этот час не было —
    уведомления не будет вовсе: «шлюз настроен» спустя дни только пугает."""
    db = r.p.db()
    if db.get_state(INSTALLED_SENT_KEY):
        return False
    try:
        age = r.clock.now().timestamp() - r.clock.parse(db.get_state(FIRST_START_KEY) or "").timestamp()
    except ValueError:
        return False
    return age <= INSTALLED_REPORT_WINDOW_S


def installed_report_done(r: "Report") -> None:
    r.p.db().set_state(INSTALLED_SENT_KEY, r.clock.moment())


# ── роль слота и диагностика по каналу ──────────────────────────────────────

def set_link_role(r: "Report", active: bool, standby: Any = None, name: Any = None, caps: Any = None,
                  server: Any = ..., lan_virtual: Any = ..., bot: Any = ...) -> None:
    """Роль этого шлюза, как её видит сервер: несёт он трафик или в резерве;
    standby — есть ли другой шлюз (для честных хвостов про синхронизацию и
    РФ-доступ), name — имя слота на сервере (заголовок рецепта роутера).
    Сам агент узнать это не может — решает автомат переключения на ВПС.
    caps — возможности сервера (список имён, контракт канала). Старый сервер
    шлёт только active — тогда прочее не трогаем. server — версия сервера AWG из `role` (с 3.3.0):
    по ней агент проверяет команду обновления (`roles.gw.needs_main`); `role` без
    версии или с чужой формой — сервер старше 3.3.0 («old»). lan_virtual —
    адреса в туннеле своей сети (с 3.3.0, только для показа): нет поля
    (None) или мусор — пусто. server и lan_virtual не переданы вовсе (...) —
    сохранённое не трогаем."""
    db = r.p.db()
    db.set_state(LINK_ROLE_KEY, "active" if active else "standby")
    if server is not ...:
        db.set_state(LINK_SERVER_VERSION_KEY, server_version_of(r, server))
    if lan_virtual is not ...:
        db.set_state(LINK_LAN_VIRTUAL_KEY, " ".join(lan_virtual_of(r, lan_virtual)))
    if bot is not ...:
        # username бота сервера (с 3.4.0) — ссылкой на его чат; мусор — пусто
        user = str(bot or "")
        ok = 3 <= len(user) <= 64 and all(ch.isalnum() or ch == "_" for ch in user) and user.isascii()
        db.set_state(LINK_SERVER_BOT_KEY, user if ok else "")
    if caps is not None:
        good = [c for c in (caps if isinstance(caps, list) else []) if isinstance(c, str)]
        db.set_state(LINK_SERVER_CAPS_KEY, " ".join("".join(ch for ch in c if ch.isalnum())[:16] for c in good[:16]))
    if standby is not None:
        db.set_state(LINK_STANDBY_KEY, "1" if standby else "0")
    if name is not None:
        db.set_state(LINK_SLOT_NAME_KEY, str(name)[:80])


def link_role(r: "Report") -> str:
    return (r.p.db().get_state(LINK_ROLE_KEY) or "").strip()


def link_standby_known(r: "Report") -> bool | None:
    raw = r.p.db().get_state(LINK_STANDBY_KEY)
    return None if raw is None or raw == "" else raw == "1"


def link_server_bot(r: "Report") -> dict[str, str]:
    user = r.p.db().get_state(LINK_SERVER_BOT_KEY) or ""
    return {"username": user} if user else {}


def link_server_caps(r: "Report") -> list[str]:
    return (r.p.db().get_state(LINK_SERVER_CAPS_KEY) or "").split()


def server_version(r: "Report") -> str:
    return (r.p.db().get_state(LINK_SERVER_VERSION_KEY) or "").strip()


def lan_virtual(r: "Report") -> list[str]:
    return (r.p.db().get_state(LINK_LAN_VIRTUAL_KEY) or "").split()


def link_slot_name(r: "Report") -> str:
    return (r.p.db().get_state(LINK_SLOT_NAME_KEY) or "").strip()


def carries_traffic(r: "Report") -> bool:
    """Шлюз сейчас несёт трафик пользователей: сервер назначил его активным и
    линк жив по последнему снимку. Только тогда предупреждаем, что
    РФ-доступ прервётся."""
    if r.p.svc.link_role() != "active":
        return False
    st = r.p.svc.cached_status(900)
    return bool(st is not None and r.p.svc.link_ok(st))


def rf_note(r: "Report", text: str) -> str:
    """Хвост «РФ-доступ … не работает» к алерту — только если шлюз нёс
    трафик и резерва, на который сервер мог переключиться, нет."""
    if r.p.svc.link_role() == "active" and r.p.svc.link_standby_known() is not True:
        return text
    return ""
