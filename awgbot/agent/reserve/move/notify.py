"""
notify.py — часть пакета reserve (см. __init__): уведомления пользователям о
переезде (Т-РК1, шлёт гость) и о возврате (Т-РК2, шлёт бот
основы на основе). Только тем, кто на связи (Р21): последнее рукопожатие не
старше `notify_online_minutes` к моменту опроса; минус заблокированные и
админ; при переезде — минус уже переехавшие (рукопожатие на клоне после
подъёма); при возврате — только идущие через резерв (эндпоинт — адрес
резерва). Один раз на переезд и на возврат. Звук — как у остальных
уведомлений пользователям: со звуком вне тихих часов (Р34).
"""
from __future__ import annotations

from awgbot.common import config, settings

from awgbot.agent.kernel.events import To
from awgbot.proto import events as ev
import logging
from typing import Any

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
timeutil: Any = None                                # awgbot.util.timeutil
awg: Any = None                                     # awgbot.infra.awg — в момент вызова
rn: Any = None                                      # awgbot.domain.notices.reserve — в момент вызова
rsvjrn: Any = None                                  # awgbot.util.rsvjrn — в момент вызова
rsvzone: Any = None                                 # awgbot.infra.rsvzone — в момент вызова
ReserveNotifyMixin: Any = None                      # прежний класс-примесь: собирает прежний путь

MOVE_NOTIFIED_KEY = "move_notified"          # server_state гостя (едет в реплике — GUEST_STATE)
RETURN_NOTIFY_DELAY_S = 600


def _online_window(self) -> int:
    return settings.get_int("reserve.notify_online_minutes", 15) * 60

def _recipient_profiles(self, device_ids: list[int]) -> list[tuple[Any, str]]:
    """Профили владельцев («user») и держателей («holder») устройств с аккаунтом, без админа и
    служебного — по порядку устройств, профиль может повториться."""
    if not device_ids:
        return []
    out: list[tuple[Any, str]] = []
    clients = {c.id: c for c in self.db.list_clients(include_service=True)}
    for d in self.db.list_all_devices():
        if d.id not in device_ids:
            continue
        for cid, role in ((d.client_id, "user"), (getattr(d, "holder_client_id", None), "holder")):
            c = clients.get(cid) if cid else None
            if c is not None and c.tg_id and int(c.tg_id) != int(config.ADMIN_ID) and not getattr(c, "is_service", 0):
                out.append((c, role))
    return out

def _recipients(self, device_ids: list[int]) -> list[int]:
    """tg_id владельцев и держателей устройств, без админа; без повторов."""
    return sorted({int(c.tg_id) for c, _role in self._recipient_profiles(device_ids)})

def _recipient_parts(self, device_ids: list[int]) -> list[To]:
    """Те же люди, что у `_recipients`, адресатами события: участник профиля, каждый один раз;
    владелец хоть одного из устройств — ролью пользователя, только держатель — ролью держателя."""
    roles: dict[int, str] = {}
    for c, role in self._recipient_profiles(device_ids):
        pid = self.agent.users.get(int(c.id)).participant
        if pid:
            roles[int(pid)] = "user" if role == "user" or roles.get(int(pid)) == "user" else "holder"
    return [To(role, pid) for pid, role in sorted(roles.items())]

# ── отметка «переподключи VPN» после эпизода (основа) ───────────────────
def reserve_move_notified_reset(self) -> None:
    """Эпизод кончился — итог возврата и каждый путь домой без ожидания слияния (резерв
    вернулся пустым, вебхук снят, «остатки», срыв переезда): «переподключи VPN» — заново
    на следующий переезд, иначе отметка уехала бы в пакет его гостю. Отметка —
    решение, её пишет держатель эпохи; к концу возврата право записи может быть ещё
    не здесь (лидер огражён без кворума — эпоху вернёт правило роли). Отказ базы тогда
    не роняет итог возврата (иначе пропадало всё сообщение со сводкой — и строка о
    недошедших правках оставалась только в журнале): сброс ждёт права записи
    (`move_notified_due`), его повторяет такт дома (`reserve_move_notified_settle`).
    Отметки нет — не писать: сброс зовёт каждый путь домой, в том числе срыв переезда на
    первом шаге, и пустая запись решения стала бы событием журнала, которого ждёт `go_req`."""
    try:
        if self.db.get_state(MOVE_NOTIFIED_KEY):
            self.db.set_state(MOVE_NOTIFIED_KEY, "")
    except Exception as e:                                # noqa: BLE001 — отказ базы приходит IntegrityError
        if not rsvjrn.is_refusal(e):
            raise
        if not self.rsv_get("rsv_out").get("move_notified_due"):
            log.warning("резерв: отметка «переподключи VPN» не снята — право записи ещё не здесь, сниму, когда вернётся")
        self.rsv_update("rsv_out", move_notified_due=True)
        return
    if self.rsv_get("rsv_out").get("move_notified_due"):
        self.rsv_update("rsv_out", move_notified_due=False)

def reserve_move_notified_settle(self, out: dict) -> None:
    """Такт дома: отложенный сброс отметки — как только право записи здесь."""
    if not out.get("move_notified_due"):
        return
    try:
        if self.db.jrn_meta()["role"] != "holder":
            return
    except Exception:                                     # noqa: BLE001 — схема без журнала: держатель всегда здесь
        pass
    self.reserve_move_notified_reset()

# ── переезд (гость) ─────────────────────────────────────────────────────
def guest_move_notify(self, rf: bool = False) -> list:
    """Т-РК1 один раз: по `last_handshake` реплики, минус переехавшие."""
    if self.db.get_state(MOVE_NOTIFIED_KEY):
        return []
    try:
        polled = int(self.db.get_state("online_polled_at") or 0)
    except ValueError:
        polled = 0
    if not polled:
        polled = int(timeutil.now().timestamp())
    window = self._online_window()
    taken_at = 0
    try:
        st = rsvzone.state()
        taken_at = int(timeutil.parse_iso(str(st.get("taken_at") or "")).timestamp()) if st.get("taken_at") else 0
    except ValueError:
        taken_at = 0
    moved: set[str] = set()
    try:
        for p in awg.show_dump(config.AWG_INTERFACE):
            if p.get("last_handshake") and taken_at and int(p["last_handshake"]) >= taken_at:
                moved.add(str(p["public_key"]))
    except Exception as e:                                # noqa: BLE001
        log.info("гость: дамп клона не прочитан — считаю, что никто ещё не переехал: %s", e)
    targets = []
    for d in self.db.list_all_devices():
        hs = getattr(d.traffic, "last_handshake", None) if getattr(d, "traffic", None) else None
        if not hs or polled - int(hs) > window or getattr(d, "block_reason", 0) or getattr(d, "is_gateway", 0):
            continue
        if d.public_key in moved:
            continue
        targets.append(d.id)
    self.db.set_state(MOVE_NOTIFIED_KEY, timeutil.now_iso())
    to = self._recipient_parts(targets)
    if to and rf:
        self.agent.events.emit(ev.evt_reserveSwitch_user_moved, "rf", to=to)
    elif to:
        self.agent.events.emit(ev.evt_reserveSwitch_user_moved, "plain", to=to)
    log.info("гость: «переподключи VPN» — %d адресатов из %d устройств на связи", len(to), len(targets))
    return []

# ── возврат (основа) ────────────────────────────────────────────────────
def reserve_return_notify_tick(self) -> list:
    """Т-РК2 через 10 мин после факта записи: устройства, идущие через резерв."""
    out = self.rsv_get("rsv_out")
    if str(out.get("state") or "") != "home" or out.get("notified") is not False:
        return []
    fact = str(out.get("back_fact_at") or "")
    if not fact:
        self.rsv_update("rsv_out", notified=True)
        return []
    try:
        if timeutil.elapsed(timeutil.parse_iso(fact)) < RETURN_NOTIFY_DELAY_S:
            return []
    except ValueError:
        self.rsv_update("rsv_out", notified=True)
        return []
    self.rsv_update("rsv_out", notified=True)
    peer_ip = self.reserve_peer_ip()
    now = int(timeutil.now().timestamp())
    window = self._online_window()
    targets = []
    try:
        dump = awg.show_dump(config.AWG_INTERFACE)
    except Exception as e:                                # noqa: BLE001
        log.info("резерв: дамп для Т-РК2 не прочитан: %s", e)
        return []
    by_pub = {d.public_key: d for d in self.db.list_all_devices()}
    for p in dump:
        ep = str(p.get("endpoint") or "")
        hs = p.get("last_handshake")
        if not ep or not hs or now - int(hs) > window:
            continue
        if peer_ip and ep.rsplit(":", 1)[0].strip("[]") != peer_ip:
            continue
        d = by_pub.get(p.get("public_key"))
        if d is not None and not getattr(d, "block_reason", 0) and not getattr(d, "is_gateway", 0):
            targets.append(d.id)
    to = self._recipient_parts(targets)
    if to:
        # срок пересылки не назван — слова «пока работает» и срок события сутки; год у даты в словах —
        # по моменту возврата, а не показа
        until = str(out.get("relay_until") or "")
        self.agent.events.emit(ev.evt_reserveSwitch_user_returned, "",
                               {**({"until": until} if until else {}), "returned_at": timeutil.now_iso()}, to=to)
    log.info("резерв: «сервер вернулся» — %d адресатов", len(to))
    return []
