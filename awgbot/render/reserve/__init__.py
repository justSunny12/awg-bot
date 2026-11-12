"""reserve/ — тексты уведомлений пары серверов, общие у агента и бота.

Части: pair — связь с резервом (Т-РУ8), совместимость направлений (Т-РУ9),
смена админа второго сервера, удаление пары второй стороной; move — переезд и
возврат пользователей (админу резерва, админу основы, итоги возврата, запись
DNS, пользователям «переподключи VPN», возврат без резерва); gw — шлюзы и
резерв, агент шлюза; quorum — кворум и аварийный код; tg — пул адресов
Telegram и вебхук; rf — РФ-доступ через второй сервер; fmt — общие помощники;
tail — журнал данных (хвост старой эпохи, Т-Ж4…Т-Ж6, строки Т-РУ5б о
недошедших правках); keep — приём сорвался после смены записи процессом
открытия, зона остаётся; pult — пульт у основы; quorum_why — запрос
аварийного кода словами по кодам причины; events_quorum и events_journal —
шаблоны событий кворума и журнала данных. Пакет отдаёт имена pair, move, gw,
quorum, tg, rf, fmt под одним путём (как прежний фасад); tail, keep, pult,
quorum_why и шаблоны берутся своим модулем.

Имена серверов — «имя», адреса и имена записей моноширинным, без точки в
конце; «один раз на расхождение». Пояс показа — настройка установки, а
`render` настроек не читает: тексты с моментом берут пояс аргументом `tz`
(и «сейчас», где нужен текущий год, — аргументом `now`); прежние имена в
`domain/notices/reserve*` берут их сами.
"""
from __future__ import annotations

from .fmt import _e, _n, _when
from .gw import (gateway_move_failed, gateway_moved, gateway_reserve_down, gateway_reserve_up, gateway_tg_via,
                 gateways_reserve_all_down)
from .move import (client_moved, client_returned, dns_token_rotate, forced_home, forced_no_merge, hosting_ended,
                   hosting_failed, hosting_refused, hosting_started, hosting_without_bot, lost_device, lost_orphan,
                   lost_profile, merge_failure, move_failed, moved_to_reserve, primary_back, record_foreign,
                   record_manual_forced, record_manual_needed, record_missing,
                   record_multi, record_not_changed, record_own_unknown, return_failed, return_resumed,
                   returned_home, returned_without_replica, take_tg_stuck, webhook_stuck_removed)
from .pair import (direction_off, direction_on, pair_same_base, pair_unconfirmed, peer_admin_changed, peer_admin_clash,
                   peer_down, peer_unpaired,
                   peer_up, zone_tools_failed)
from .quorum import (_names, _qn, _qnames, _tie_head, _tie_info, code_open_failed, code_window_closed, code_wrong,
                     quorum_code_needed_primary, quorum_code_needed_reserve, quorum_enabled, quorum_enabled_peer,
                     quorum_fenced, quorum_tie_candidate, quorum_tie_leader, quorum_tie_over, quorum_tie_peer,
                     quorum_unfenced)
from .rf import rf_peer_done, rf_peer_use, rf_transit_back, rf_transit_lost, rf_transit_on
from .tg import (_date, tg_pool_core_lost, tg_pool_ok, tg_pool_stale, webhook_foreign_reserve,
                 webhook_restored_reserve, webhook_stalled_reserve)

__all__ = ["_e", "_n", "_when", "peer_down", "peer_up", "zone_tools_failed", "pair_unconfirmed", "pair_same_base", "peer_unpaired",
           "direction_off", "direction_on", "peer_admin_changed", "peer_admin_clash",
           "hosting_started", "hosting_ended", "hosting_failed", "hosting_refused", "hosting_without_bot", "return_resumed",
           "moved_to_reserve", "returned_home", "lost_device", "lost_orphan", "lost_profile", "merge_failure",
           "primary_back", "move_failed",
           "return_failed", "record_not_changed", "record_own_unknown", "record_manual_needed", "record_manual_forced",
           "record_missing",
           "record_multi", "record_foreign", "dns_token_rotate", "client_moved", "client_returned", "forced_home",
           "take_tg_stuck", "returned_without_replica", "forced_no_merge", "webhook_stuck_removed",
           "gateway_reserve_down", "gateways_reserve_all_down", "gateway_reserve_up", "gateway_moved",
           "gateway_tg_via", "gateway_move_failed",
           "quorum_code_needed_reserve", "quorum_code_needed_primary", "code_window_closed", "code_wrong",
           "code_open_failed", "_names", "quorum_enabled", "quorum_fenced", "quorum_unfenced", "quorum_enabled_peer",
           "_qn", "_qnames", "_tie_head", "_tie_info", "quorum_tie_leader", "quorum_tie_candidate", "quorum_tie_peer",
           "quorum_tie_over",
           "tg_pool_stale", "tg_pool_core_lost", "tg_pool_ok", "_date", "webhook_stalled_reserve",
           "webhook_foreign_reserve", "webhook_restored_reserve",
           "rf_transit_on", "rf_transit_back", "rf_transit_lost", "rf_peer_use", "rf_peer_done"]
