"""
meta.py — часть пакета backup (см. __init__): метка копии схемы 3, опись
шлюзов и сторожа метки словами.

Метка лежит ВНУТРИ архива (state/backup-meta.json): имя файла переименуют, а
роль, дату, версию, линию базы и шаг схемы её базы восстановление читает
отсюда. Опись шлюзов — то, что сервер знает о каждом слоте на момент копии, в
том числе о шлюзе не на связи (seen, keep_at говорят, насколько свежо); по ней
план восстановления сопоставляет копию с текущими слотами.

Правило приёма — у модуля копий агента (`agent/backups/_accept`): база копии
по её заголовку, метки схемы 2 (выпуски 4.x) и 3, администратор копии.
Здесь — его исход словами для чата и терминала. Чтения схемы 1 нет.
"""
from __future__ import annotations

import json
import os
import socket
from typing import Callable, Sequence

from awgbot.agent.backups import _accept
from awgbot.agent.backups import model as _m
from awgbot.common import compat, config
from awgbot.util import timeutil

SCHEMA = _accept.SCHEMA
META_NAME = "state/backup-meta.json"
ROOT_DIR = "/root"                     # выданные шлюзовые стороны линков: /root/gw-<линк>.conf


def _peer_pub(path: str) -> str:
    """PublicKey первого [Peer] конфига интерфейса; файла нет — пусто. Живые каталоги
    (конфиги AWG, выданные стороны) читает служба хоста (`hostfiles.text`), каталог
    разобранной копии — сам процесс. Ключ — для описи и журнала снятых слотов:
    служба хоста не ответила — пусто, как непрочитанный файл, и строка журнала."""
    from awgbot.infra import hostfiles
    from awgbot.util import wgconf
    try:
        return wgconf.parse(hostfiles.text(path)).get("Peer", "PublicKey")
    except (OSError, wgconf.WgConfError):
        return ""
    except hostfiles.HostFilesRefused as e:
        import logging
        logging.getLogger("awgbot.backup").warning("ключ пира %s не прочитан: %s", path, e)
        return ""


def link_pubs(link_if: str, *, awg_dir: str | None = None, root_dir: str | None = None) -> tuple[str, str]:
    """(ключ шлюзовой стороны линка, ключ стороны ВПС): пир в конфиге ВПС —
    шлюз, пир в выданном конфиге шлюза — ВПС."""
    awg_dir = awg_dir or config.AWG_DIR
    root_dir = root_dir or ROOT_DIR
    return (_peer_pub(os.path.join(awg_dir, f"{link_if}.conf")),
            _peer_pub(os.path.join(root_dir, f"gw-{link_if}.conf")))


def _state(db, key: str) -> str:
    return db.get_state(key) or ""


def _state_json(db, key: str) -> dict:
    raw = _state(db, key)
    try:
        data = json.loads(raw) if raw.startswith("{") else {}
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def _agent(db, slot: int) -> str:
    """Версия агента: из сессии, без неё — из последнего снимка."""
    from awgbot.agent.updates.github.release import parse_version
    sess = _state(db, f"gwlink_session_{slot}")
    for part in sess.split():
        if part.startswith("agent="):
            ver = part[len("agent="):]
            if parse_version(ver) is not None:
                return ver
    ver = str(_state_json(db, f"gwlink_snap_{slot}").get("agent_version") or "")
    return ver if parse_version(ver) is not None else ""


def gateways(db, *, awg_dir: str | None = None, root_dir: str | None = None) -> list[dict]:
    """Опись слотов для метки."""
    out = []
    if db is None:
        return out
    for gw in db.gateways():
        dev = db.get_device(gw.device_id)
        twin = next((d for d in db.list_all_devices()
                     if dev is not None and (d.twin_of == dev.id or dev.twin_of == d.id)), None)
        gw_pub, vps_pub = link_pubs(gw.link_if, awg_dir=awg_dir, root_dir=root_dir)
        keep = _state_json(db, f"gwkeep_{gw.id}")
        out.append({"slot": gw.id, "link_if": gw.link_if,
                    "name": dev.name if dev is not None else "", "label": gw.label or "",
                    "device_pub": dev.public_key if dev is not None else "",
                    "twin_pub": twin.public_key if twin is not None else "",
                    "link_gw_pub": gw_pub, "link_vps_pub": vps_pub,
                    "agent": _agent(db, gw.id), "seen": _state(db, f"gwlink_seen_{gw.id}"),
                    "keep_at": str(keep.get("at") or "")})
    return out


def installed_digest(db) -> str:
    """digest установленного релиза («sha256:<hex>»): его сохраняет
    обновление из релиза вместе с версией; установка не из релиза — пусто."""
    if db is None:
        return ""
    ver, _, hexd = _state(db, "update_installed_digest").partition(" ")
    return f"sha256:{hexd}" if ver == config.INSTALLED_VERSION and hexd else ""


def _db_base(db) -> tuple[int, int]:
    """(номер шага схемы, редакция) базы `db`; без базы — к чему код приводит базу."""
    if db is None:
        return _accept.code_base()
    from awgbot.agent.kernel import migrate
    con = db._connection()
    return migrate.user_version(con), migrate.revision(con)


def build(db, role: str) -> dict:
    """Метка копии. Шаг и редакция схемы — базы сервера; сборщик архива ставит
    поверх них заголовок снимка, легшего в копию."""
    from awgbot.infra import awglock
    step, rev = _db_base(db)
    return {"schema": SCHEMA, "role": role, "created_at": timeutil.now_iso(),
            "hostname": socket.gethostname(), "version": config.INSTALLED_VERSION,
            "awg_gen": awglock.generation(), "digest": installed_digest(db),
            "db_line": _state(db, "db_line") if db is not None else "",
            "db_step": step, "db_rev": rev,
            "gateways": gateways(db) if role == "main" else []}


def read(plain: bytes) -> dict | None:
    """Метка из распакованного архива; не архив или метки нет — None."""
    import io
    import tarfile
    try:
        with tarfile.open(fileobj=io.BytesIO(plain), mode="r:*") as tar:
            f = tar.extractfile(META_NAME)
            meta = json.loads(f.read().decode()) if f else None
    except Exception:                                  # noqa: BLE001 — не архив, не JSON
        return None
    return meta if isinstance(meta, dict) else None


def env_admin_id(raw_env: bytes | str | None) -> str:
    """ADMIN_ID из env копии; нет — пусто."""
    from awgbot.util import kvfile
    text = raw_env.decode("utf-8", "replace") if isinstance(raw_env, bytes) else str(raw_env or "")
    return kvfile.line_value(text, "ADMIN_ID").strip('"').strip("'")


def accept(meta: dict | None, *, admin_id_copy: str = "", chat: bool = True, db: bytes | None = None,
           here: Callable[[], Sequence[str]] | None = None) -> _accept.Verdict:
    """Исход правила приёма кодом. admin_id_copy — ADMIN_ID из env копии; db —
    база копии (`state/bot.db`) байтами: шаг схемы по заголовку и
    администратор копии; без неё — по метке. here — привязки Telegram
    здешнего администратора (без них — только номер окружения)."""
    from awgbot.infra import awglock

    def copy_admins() -> Sequence[str] | None:
        from awgbot.agent.backups import plan
        return plan.copy_admins(db) if db is not None else None

    return _accept.decide(meta, db_head=_accept.head(db), generation=awglock.generation, chat=chat,
                          env_admin=admin_id_copy, admin_here=lambda: str(config.ADMIN_ID),
                          copy_admins=copy_admins, here_admins=here or (lambda: ()))


def _too_old(ver: str, floor: str = "") -> str:
    line = floor or compat.COMPAT_FLOOR
    if not ver:
        return f"резервная копия снята версией до {line} — восстановиться из неё не получится"
    return f"резервная копия снята версией {ver} — резервные копии версий до {line} не применяются"


def words(v: _accept.Verdict) -> str:
    """Исход правила словами (без HTML); годится — «». Копия ниже линии
    называет ту линию, по которой отказано: копия 4.x ниже нижней границы копий
    — её (`BACKUP_FLOOR`), остальные — линию совместимости. Копия 4.x через шаг
    схемы — годная копия: отказ у неё бывает только от следующих сторожей."""
    if v.ok:
        return ""
    ver = v.version
    return {
        _m.NOT_BACKUP: "не похоже на резервную копию сервера AWG",
        _m.GW_COPY: ("это резервная копия шлюза прежних версий — шлюзы теперь восстанавливаются из резервной копии "
                     "сервера AWG"),
        _m.TOO_OLD: _too_old(ver, v.floor),
        _m.COPY_GENERATION: "резервная копия снята на другом поколении AmneziaWG — восстановление из него невозможно",
        _m.OTHER_ADMIN: ("резервная копия другого администратора — из чата её не восстановить; на сервере: "
                         "sudo awg-bot restore <файл>"),
        _m.BUILD_COPY: "резервная копия снята промежуточной сборкой — восстановить её можно только на той же сборке",
        _m.SCHEMA_NEWER: (f"резервная копия снята версией {ver}: её база новее, чем у этой версии, — сначала обнови "
                          f"сервер до {ver}" if ver else
                          "резервная копия снята более новой версией: её база новее, чем у этой версии, — сначала "
                          "обнови сервер"),
        _m.SCHEMA_OLDER: (f"резервная копия снята версией {ver}: её база старше, чем у этой версии, — восстановить её "
                          f"можно только на версии {ver}" if ver else
                          "резервная копия снята более старой версией: её база старше, чем у этой версии, — "
                          "восстановить её здесь не получится"),
    }[v.why]


def step_words(why: str, detail: str = "") -> str:
    """Отказ шага схемы над базой копии 4.x словами (без HTML): база не читается —
    как прежде; провал шага — причиной ядра (у ключей без владельца — их имена)."""
    if why == _m.DB_UNREADABLE or not (detail or why):
        return "база в резервной копии не читается"
    return f"базу резервной копии не перевести на эту версию: {detail or why}"


def copy_base(copy_dir: str) -> bytes | None:
    """База распакованной копии (`state/bot.db`) байтами — правилу приёма: какая в
    копии база, решает её заголовок; файла нет — `None`."""
    try:
        with open(os.path.join(copy_dir, "state", "bot.db"), "rb") as f:
            return f.read()
    except OSError:
        return None


def check(meta: dict | None, *, admin_id_copy: str = "", chat: bool = True, db: bytes | None = None,
          here: Callable[[], Sequence[str]] | None = None) -> str:
    """Сторожа метки — до остановки сервиса и в чате: «» — годится, иначе
    причина словами (без HTML). admin_id_copy — ADMIN_ID из env копии: из чата
    чужую копию не восстанавливают (chat=False — терминал, можно); db и here —
    как у `accept`."""
    return words(accept(meta, admin_id_copy=admin_id_copy, chat=chat, db=db, here=here))
