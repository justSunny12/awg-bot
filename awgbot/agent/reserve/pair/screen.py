"""
screen.py — часть пакета reserve (см. __init__): данные экранов раздела
«🛟 Резерв» — без пары и карточки — одним словарём, чтобы слой бота ничего
не считал сам.
"""
from __future__ import annotations

import ipaddress

from awgbot.common import config, settings
import logging
from typing import Any

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
HEALTHY_S: Any = None                               # awgbot.domain.services.reserve.outbound.HEALTHY_S
return_mode: Any = None                             # awgbot.domain.services.reserve.away.return_mode
timeutil: Any = None                                # awgbot.util.timeutil
month_name: Any = None                              # awgbot.util.textfmt.month_name — в момент вызова
rsvzone: Any = None                                 # awgbot.infra.rsvzone — в момент вызова
volume: Any = None                                  # awgbot.util.textfmt.volume — в момент вызова
ReserveScreenMixin: Any = None                      # прежний класс-примесь: собирает прежний путь



def _liveness_problem() -> str:
    from awgbot.agent.reserve.session.liveness import pair_liveness_problem
    return pair_liveness_problem()


def _reserve_gateways_view(self) -> list[dict]:
    out = []
    for gw in self.db.gateways():
        caps = self.gwlink_agent_caps(gw.id) if hasattr(self, "gwlink_agent_caps") else []
        ver = str((self.gwlink_session(gw.id) if hasattr(self, "gwlink_session") else {}).get("agent") or "")
        out.append({"slot": gw.id, "name": self._gw_name(gw) if hasattr(self, "_gw_name") else f"Шлюз {gw.id}",
                    "rsv": "rsv1" in (caps or []), "version": ver})
    return out

def reserve_section_data(self) -> dict:
    host = str(settings.get("app.network.server_host", config.SERVER_HOST) or "").strip()
    try:
        ipaddress.ip_address(host)
        is_ip = True
    except ValueError:
        is_ip = False
    inv = self.reserve_invite()
    live = self.reserve_invite_live()
    return {"paired": self.reserve_paired(), "host": host, "host_is_ip": is_ip,
            "port": int(config.SERVER_PORT or 0), "gateways": self._reserve_gateways_view(),
            # запись DNS — по настройке «🌐 DNS-запись»: тот же сборщик, что у карточки пары (без DNS-запросов)
            "dns": self.reserve_dns_line_data(),
            "ready": settings.get_bool("reserve.ready", False),
            "invite_live": live and inv.get("role") != "acceptor",
            "accepting": live and inv.get("role") == "acceptor"}

def reserve_card_data(self) -> dict:
    """Данные карточки пары целиком: карточка без двух блоков (`reserve_card_view`), строка DNS-записи
    и блок голосов. Эти два блока собраны отдельно, потому что их сборщики пишут при чтении: свой
    адрес резолвом запоминается в состоянии записи, а ключи голосования, впервые сошедшиеся у всех,
    — отметкой «подтверждены»; чтение договора их не берёт."""
    return {**self.reserve_card_view(), "dns": self.reserve_dns_screen_data(), "quorum": self._quorum_card_safe()}

def reserve_card_view(self) -> dict:
    """Карточка пары без строки DNS-записи и блока голосов — ничего не пишет."""
    peer = self.reserve_peer() or {}
    ps = self.reserve_peer_state()
    dirs = self.reserve_directions()
    sent = self.rsv_get("rsv_pkg_sent")
    out = self.rsv_get("rsv_out")
    return {"peer": peer, "peer_state": ps, "ready": settings.get_bool("reserve.ready", False),
            "rf_on": settings.get_bool("reserve.rf_via_mine", True), "has_gateway": bool(self.db.gateways()),
            "ret_immediate": return_mode() == "immediate",
            "healthy_s": settings.get_int("reserve.healthy_seconds", HEALTHY_S),   # срок «в строю» — словами карточки
            "ret_hold": self._reserve_ret_hold_view(out),
            "online": self.reserve_online(), "seen": self.reserve_peer_seen(), "down_since": self.reserve_down_since(),
            "liveness_problem": _liveness_problem(),
            "out": self.reserve_out(), "out_since": out.get("since") or "", "inn": self.reserve_in(),
            "dir_out": dirs["out"], "dir_in": dirs["in"],
            "pkg_sent_at": max(str(sent.get("at") or ""), self.reserve_jrn_synced_at()), "traffic": self._reserve_traffic_view(),
            "pkg_error": str(self.rsv_get("rsv_view").get("pkg_error") or ""),
            "move_why": self.reserve_move_check(), "evict_why": self.reserve_evict_check(),
            "in_since": str(self.rsv_get("rsv_in").get("taken_at") or self.rsv_get("rsv_in").get("since") or ""),
            "in_relay_until": str(self.rsv_get("rsv_in").get("relay_until") or ""),
            "out_relay_until": str(out.get("relay_until") or ""), "out_step": str(out.get("step") or ""),
            "gw_links": self.reserve_gateway_views(),
            "auto_block": str(self.rsv_get("rsv_view").get("auto_block") or ""),
            "code_open": bool(self.reserve_code_window()["open"]),
            "code_by": str((self.rsv_get("rsv_view").get("code") or {}).get("by") or ""),
            "mem_free": int(ps.get("mem_free") or 0), "here": self._online_count(), "there": int(ps.get("there") or 0),
            "force_why": self.reserve_force_check() if self.reserve_out() == "away" else "пользователи не у резерва",
            "await_merge": bool(out.get("await_merge")), "c9_wait": self.reserve_c9_wait_view(),
            "jrn_on": self.reserve_jrn_on(), "jrn_moved": self.reserve_jrn_moved(),
            "rfpeer": self.reserve_rfpeer_view() if hasattr(self, "reserve_rfpeer_view") else {},
            "jrn_follow": self.reserve_follow_view(),
            "self_admin": self.reserve_self_peer_admin(),
            "pkg_mem": self._reserve_pkg_mem_view(),
            "in_tg_wait": str(self.rsv_get("rsv_in").get("tg_wait") or "") if self.reserve_in_tg() == "wait" else "",
            "in_keep": self.reserve_in_keep(),
            # гостевой экземпляр только читает (эпоху после него взяла основа) и можно ли вернуть ему запись
            "in_ro": self.reserve_guest_ro_view(), "in_rearm": not self.reserve_guest_rearm_check(),
            "pult": self.reserve_pult_view(),               # Telegram моего бота здесь, пользователи у резерва
            "peer_pult": bool(self.reserve_hosting() and self.reserve_pult_hold_why())}   # …и наоборот

def _reserve_ret_hold_view(self, out: dict) -> dict:
    """Рычаг «сразу», пользователи у резерва, основа здорова положенный срок, а возврат держит
    только интервал между переключениями (кнопка возврата есть — `can_return`): до какого
    момента и какой интервал; иначе пусто."""
    if return_mode() != "immediate" or str(out.get("state") or "") != "away" or not out.get("can_return") \
            or out.get("merge_blocked"):
        return {}
    until = self.reserve_return_hold_until(out)
    if not until:
        return {}
    at = timeutil.parse_iso(until).astimezone(timeutil.TZ)
    return {"until": until, "today": at.date() == timeutil.now().astimezone(timeutil.TZ).date(),   # сегодня — без даты
            "minutes": settings.get_int("reserve.min_interval_minutes", 30)}

def _reserve_pkg_mem_view(self) -> dict:
    """База второй стороны больше PKG_MEM_WARN_BYTES — объём и сколько памяти возьмёт переезд
    сюда (процесс открытия и бот второй стороны в зоне с его хранилищем — одновременно); иначе
    пусто. Размер базы (несжатой) основа шлёт с пакетом (`db_size`); у прежней основы его нет —
    база оценена размером пакета (сжата, закрыта K). «Около» в обоих случаях: это потолки, а
    база после журнала больше той, что ушла в пакете."""
    pkg_in = self.rsv_get("rsv_pkg_in")
    pkg = int(pkg_in.get("size") or 0)
    db = rsvzone.db_size_of(pkg_in.get("db_size"))
    size = db or pkg
    if size <= rsvzone.PKG_MEM_WARN_BYTES:
        return {}
    need = (rsvzone.open_memory_mb(pkg, db) + rsvzone.guest_memory_mb(size)) * 1024 * 1024
    return {"size": volume(size), "need": volume(need)}

def _quorum_card_safe(self) -> dict:
    try:
        return self.reserve_quorum_card() if hasattr(self, "reserve_quorum_card") else {}
    except Exception as e:                                # noqa: BLE001
        log.info("кворум: блок карточки не собрался: %s", e)
        return {}

def _reserve_traffic_view(self) -> dict:
    tr = self.rsv_get("rsv_traffic")
    if not tr:
        return {}
    now = timeutil.now()
    month = now.strftime("%Y-%m")
    out, inn = tr.get("out") or {}, tr.get("in") or {}
    view = {"month_label": month_name(now)}
    if out.get("month") == month and (out.get("rx") or out.get("tx")):
        view["out"] = f"↑ {volume(int(out.get('tx') or 0))} · ↓ {volume(int(out.get('rx') or 0))}"
    if inn.get("month") == month and (inn.get("rx") or inn.get("tx")):
        view["in"] = f"↑ {volume(int(inn.get('tx') or 0))} · ↓ {volume(int(inn.get('rx') or 0))}"
    return view
