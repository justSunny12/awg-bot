"""
peeradmin.py — часть пакета reserve (см. __init__): роль админа второго
сервера в этом боте.

Участник с ролью `peer_admin` и его аккаунты Telegram. Вторая сторона новой формы
(возможность `id1`) называет своего администратора описателем идентичности — до
четырёх привязок — в конвертах сопряжения и полем `admin` слова `st`; сторона
прежнего выпуска — одним номером `st.admin_id`. Пока решения этой базы пишет вторая
сторона, смена ждёт возврата эпохи. Роль узнаётся по любой привязке участника. Роль — только чтение
сведений о паре и ввод аварийного кода, пока открыто окно кода (codewin:
этот сервер не видит второй, а голосов или точек для переезда не хватает). Сводка экрана собирается из таблицы
пары, ключей `rsv_*` и счётчиков — ни одного поля пользователей этого сервера.

Что помнится (`rsv_peer_admin`): описатель второй стороны и его отпечаток — «сменился
администратор» решает смена отпечатка, а не состав привязок участника (у человека с
профилем здесь их больше); номер основной привязки (`admin_id`) — его читает слой
базы, когда роль у участника с несколькими аккаунтами.
"""
from __future__ import annotations

import hashlib
import json
import logging

from awgbot.agent.identity.model import BOUND_ELSEWHERE, BindingRef
from awgbot.agent.kernel.transit import Notification
from awgbot.common import config, idwire, settings
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.render.reserve import pair as rp
from typing import Any

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
compat: Any = None                                  # awgbot.domain.services.reserve.compat
timeutil: Any = None                                # awgbot.util.timeutil
access_cache: Any = None                            # awgbot.agent.access_cache — в момент вызова
ReservePeerAdminMixin: Any = None                   # прежний класс-примесь: собирает прежний путь


def reserve_peer_admin_id(self) -> int:
    return int(self.db.reserve_peer_admin_id())

def reserve_peer_admin_ids(self) -> frozenset[int]:
    """Все аккаунты Telegram администратора второго сервера (пусто — пары нет)."""
    return frozenset(int(x) for x in self.db.reserve_peer_admin_ids())

def reserve_is_peer_admin(self, uid: int) -> bool:
    """Этот аккаунт — админ второго сервера, любой его привязкой (и не админ этого:
    совпавший ADMIN_ID — админ)."""
    return int(uid) in self.reserve_peer_admin_ids() and int(uid) != int(config.ADMIN_ID)

def reserve_self_peer_admin(self) -> bool:
    """Один человек — админ обоих серверов: роль не наступает, экран роли —
    разделом его же «🛟 Резерв» («🛰 Для «Alpha»»), ввод кода там же."""
    pid = self.reserve_peer_admin_id()
    return bool(pid) and pid == int(config.ADMIN_ID)

def reserve_code_sender_ok(self, uid: int) -> bool:
    """Кому принимать аварийный код: админу второго сервера в его роли или
    общему админу в своём разделе."""
    # общий администратор — основной аккаунт установки или любой другой его аккаунт
    mine = getattr(self, "admin_accounts", None)
    own = int(uid) == int(config.ADMIN_ID) or (mine is not None and int(uid) in mine())
    return self.reserve_is_peer_admin(int(uid)) or (own and self.reserve_self_peer_admin())

def reserve_peer_admin_client(self):
    """Пользователь этого сервера с аккаунтом админа второго (в. 51) или None."""
    pid = self.reserve_peer_admin_id()
    if not pid or pid == int(config.ADMIN_ID):
        return None
    try:
        return self.db.get_client_by_tg(pid)
    except Exception:                                     # noqa: BLE001
        return None

def reserve_peer_admin_is_client(self) -> bool:
    """Админ второго сервера — ещё и пользователь этого: на экране роли «👤 Меню пользователя»."""
    return self.reserve_peer_admin_client() is not None

def reserve_peer_admin_opened(self) -> None:
    """Админ второго сервера открыл бот (/start) — ему теперь можно писать."""
    cur = self.rsv_get("rsv_peer_admin")
    if not cur.get("opened"):
        self.rsv_update("rsv_peer_admin", opened=True, opened_at=timeutil.now_iso())

def reserve_peer_admin_summary(self) -> dict:
    """Данные экрана роли (Т-РН1): как этот сервер видит второй, готовность
    направления «его пользователи → сюда», пакет, трафик; без пользователей."""
    peer = self.reserve_peer() or {}
    ps = self.reserve_peer_state()
    dirs = self.reserve_directions()
    pkg_in = self.rsv_get("rsv_pkg_in")
    return {
        "peer": peer, "me": str(config.SERVER_NAME or ""), "version": str(config.INSTALLED_VERSION).lstrip("v"),
        "direction_in": dirs["in"],                          # его пользователи → сюда
        "awg_ok": bool(self.server_ok()) if hasattr(self, "server_ok") else True,
        "link_online": self.reserve_online(), "seen": self.reserve_peer_seen(),
        "down_since": self.reserve_down_since(),
        "inn": self.reserve_in(), "in_since": self.rsv_get("rsv_in").get("since") or "",
        "pkg_at": pkg_in.get("at") or "", "pkg_gen": int(pkg_in.get("gen") or 0),
        "rf_via_mine": settings.get_bool("reserve.rf_via_mine", True),
        "rfpeer": self.reserve_rfpeer_view() if hasattr(self, "reserve_rfpeer_view") else {},
        "has_gateway": bool(self.db.gateways()),
        "traffic": self._reserve_traffic_view(),
        "peer_ready": bool(ps.get("ready")), "my_ready": settings.get_bool("reserve.ready", False),
        "code_needed": bool(self.reserve_code_window()["open"]),
        "code_by": self._code_by(),
        "code_since": self.reserve_code_window()["since"],
        "in_kind": str(self.rsv_get("rsv_in").get("kind") or ""),
        "gw_views": self.reserve_gw_links_view() if hasattr(self, "reserve_gw_links_view") else [],
        "zone_links": [int(k) for k in self.reserve_guest_links() if str(k).isdigit()],
        "mem_free": self.reserve_mem_free_mb(), "has_client": self.reserve_peer_admin_is_client(),
        "self_admin": self.reserve_self_peer_admin(), "tg_pool": self.reserve_tg_pool_view(),
        "quorum": self._peer_admin_quorum(),
    }

def _peer_admin_quorum(self) -> dict:
    """Т-К22: голоса о его сервере по моему зонду — {y, v, w, since}; пусто — кворума нет."""
    if not hasattr(self, "reserve_quorum_other_view") or not self.reserve_quorum_peer_line().get("active"):
        return {}
    view = self.reserve_quorum_other_view()
    if not view or "y" not in view:
        return {}
    return {"y": int(view.get("y") or 0), "v": int(view.get("v") or 0), "w": str(view.get("w") or ""),
            "since": str(view.get("since") or "")}

def _code_by(self) -> str:
    """Почему окно кода открыто: `link` — линк пары молчит, а кворума о нём нет; иначе — голоса."""
    return str((self.rsv_get("rsv_view").get("code") or {}).get("by") or "")

def reserve_code_prompt_data(self) -> dict:
    """Т-РН2: имена, момент аварии, почему окно кода открыто (как на экране роли),
    запись основы (из заголовка пакета — нет: из st)."""
    return {"peer": self.reserve_peer_name(), "me": str(config.SERVER_NAME or ""),
            "since": self.reserve_code_window()["since"], "code_by": self._code_by(),
            "record": str(self.reserve_peer_state().get("record") or "")}

# ── описатель администратора: свой — второй стороне, её — сюда ───────────

def reserve_own_admin_descriptor(self) -> list[dict] | None:
    """Свой администратор описателем — привязки Telegram, как их называет идентичность,
    основная первой, не больше предела описателя (источник тот же, что у раздела
    администратора шлюзам); None — администратора ещё нет. Короткое имя — подсказка:
    не по форме описателя — запись едет без него, номер остаётся."""
    admin = self.agent.identity.admin()
    if admin is None:
        return None
    out: list[dict] = []
    for b in admin.bindings:
        if b.provider != idwire.PROVIDER or len(out) >= idwire.MAX:
            continue
        bare = {"p": idwire.PROVIDER, "s": str(b.subject)}
        for one in (({**bare, "h": str(b.handle)},) if b.handle else ()) + (bare,):
            try:
                out.extend(idwire.check_descriptor([one]))
                break
            except idwire.IdWireError:
                continue
    return out

def reserve_admin_st_part(self) -> dict:
    """Поле `admin` слова `st`: свой описатель — только второй стороне новой формы
    (сторона прежнего выпуска поле молча отбрасывает, а пока возможности второй стороны
    не названы — решать рано). Число `admin_id` в `st` остаётся всегда: без него прежний
    выпуск рвёт сессию."""
    if compat.peer_speaks_id1(self.reserve_peer_state()) is not True:
        return {}
    got = self.reserve_own_admin_descriptor()
    return {} if got is None else {"admin": got}

def _peer_admin_said(self, body: dict, peer: dict) -> list | None:
    """Описатель администратора второй стороны из её `st`; None — прежний путь по
    `admin_id`: поля нет, сторона не новой формы или значение не по форме (строка
    журнала — раз на значение; сессия не рвётся)."""
    if "admin" not in body or compat.peer_speaks_id1(peer) is not True:
        return None
    raw = body.get("admin")
    try:
        return idwire.check_descriptor(raw)
    except idwire.IdWireError as e:
        mark = hashlib.sha256(json.dumps(raw, sort_keys=True, default=str).encode()).hexdigest()[:16]
        if self.__dict__.get("_rsv_admin_bad") != mark:
            self.__dict__["_rsv_admin_bad"] = mark
            log.warning("резерв: администратор второго сервера в st не по форме (%s) — как без поля", e)
        return None

def _refs(descriptor: list) -> list[BindingRef]:
    return [BindingRef(provider="telegram", subject=str(e["s"]), label="", handle=str(e.get("h") or ""))
            for e in descriptor]

def reserve_peer_admin_refs(self) -> list[BindingRef]:
    """Чем пара называет администратора второго сервера сейчас — для идентичности, которая
    применяет это заново после замены аккаунтов администратора этого сервера: описатель
    (у записи прежнего вида — её номер); пусто — пары нет или он не назван."""
    cur = self.rsv_get("rsv_peer_admin")
    if isinstance(cur.get("admin"), list):
        try:
            return _refs(idwire.check_descriptor(cur["admin"]))
        except idwire.IdWireError:
            return []
    one = cur.get("admin_id")
    return _refs([{"s": str(one)}]) if isinstance(one, int) and not isinstance(one, bool) and one > 0 else []

def peer_admin_changed_note(name: str) -> Notification:
    """«Сменился администратор второго сервера» — администратору этого, без звука."""
    return Notification(tg_id=int(config.ADMIN_ID), text=rp.peer_admin_changed(name), silent=True,
                        kind=ev.evt_reservePair_admin_changed)

def _peer_admin_apply(self, descriptor: list, name: str, cur: dict) -> tuple[dict, list[Notification]]:
    """Описатель — в роль у идентичности (зовётся в транзакции записи): новая запись
    `rsv_peer_admin` и уведомления. Не применился (привязки описателя у разных участников
    этого сервера, сверх предела) — ничего не меняется, запись без отпечатка (следующий
    `st` повторит), строка журнала и — у разных участников — уведомление администратору,
    раз на значение описателя."""
    fp = idwire.descriptor_print(descriptor)
    prev = cur.get("admin_id")
    prev_id = int(prev) if isinstance(prev, int) and not isinstance(prev, bool) else 0
    if not prev_id and not cur.get("print"):
        prev_id = int(self.db.reserve_peer_admin_id())   # записи нет, а роль есть — сверка, как у прежнего пути
    try:
        self.agent.identity.peer_admin_put(_refs(descriptor))
    except ApiError as e:
        why = str(e.data.get("why") or e.name)
        if cur.get("clash") == fp:
            return dict(cur), []
        log.warning("резерв: администратор второго сервера «%s» не применён (%s) — роль прежняя", name, why)
        notes = [] if why != BOUND_ELSEWHERE else [
            Notification(tg_id=int(config.ADMIN_ID), text=rp.peer_admin_clash(name), silent=True,
                         kind=ev.evt_reservePair_admin_clash)]
        return {**cur, "clash": fp}, notes
    subjects = idwire.subjects(descriptor)
    # запись прежнего вида (только номер), который описатель называет, — та же роль: описатель
    # дописывается без «сменился»; администратора не было вовсе — первое значение, не «смена»
    same = not cur.get("print") and (not prev_id or str(prev_id) in subjects)
    rec = {k: v for k, v in cur.items() if k != "clash"}
    rec.update(admin=descriptor, print=fp, admin_id=int(subjects[0]))
    if not (same and prev_id):
        rec.update(opened=False, bound_at=timeutil.now_iso())
    return rec, ([] if same else [peer_admin_changed_note(name)])

def _peer_admin_take(self, descriptor: list, name: str) -> list[Notification]:
    """`st` второй стороны новой формы назвал администратора описателем. Пустой — «без
    смены»; тот же отпечаток — ничего; пока решения этой базы пишет вторая сторона —
    ждёт возврата эпохи (`st` несёт описатель каждый раз, смена не теряется)."""
    if not descriptor:
        return []
    cur = self.rsv_get("rsv_peer_admin")
    if cur.get("print") == idwire.descriptor_print(descriptor) or self.reserve_following():
        return []
    with self.db.transaction(immediate=True):
        rec, notes = self._peer_admin_apply(descriptor, name, cur)
        if rec != cur:
            self.rsv_put("rsv_peer_admin", rec)
    if rec.get("print") != cur.get("print"):              # роль применена: привязки сменились
        try:
            access_cache.invalidate_all()
        except Exception:                                 # noqa: BLE001
            pass
    return notes

def _peer_admin_link(self, descriptor: list, name: str) -> None:
    """Сопряжение: описатель второй стороны — в роль и в запись (зовётся в транзакции записи
    пары). Не применился — запись с номером основной привязки и без отпечатка: первый `st`
    повторит и скажет администратору."""
    rec: dict = {}
    if descriptor:
        rec, _notes = self._peer_admin_apply(descriptor, name, {})
        rec.pop("clash", None)                            # сказать некуда — скажет первый st
        rec.setdefault("admin_id", int(idwire.subjects(descriptor)[0]))
    rec.update(admin_id=int(rec.get("admin_id") or 0), opened=False, bound_at=timeutil.now_iso())
    self.rsv_put("rsv_peer_admin", rec)
