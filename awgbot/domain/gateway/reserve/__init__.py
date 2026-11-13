"""
reserve — резерв серверов на стороне агента шлюза: прежние пути и прежние имена.

Сторона резерва — объект агента шлюза (`awgbot.agent.gw.reserve.ops.GwReserve`,
его создаёт сборка агента шлюза): раздел `reserve` документа и линк `awgrsv`,
решение о пересылке, связь с резервом, гостевой канал, кворум (зонды, взгляд
голосующего, слова кандидата), факт записи DNS, перерезолв аплинка. Здесь от неё
осталось две таблицы, без логики:

- `SAME` — прежний путь модуля отдаёт тот же объект модуля агента: подмена
  атрибута модуля (`time`, `PIN_PATH`, `STORE_LOCK`) в тестах и на стенде доходит
  до тела;
- `FORWARDED` — имена, на которые объект сервисов шлюза по-прежнему отвечает
  (их зовут исполнители каналов и тактов, порты соседних модулей шлюза, тесты):
  чтение и запись имени уходят стороне резерва агента этого объекта.

`tgvia` — выход агента в Telegram через `awgrsv` и немедленный перерезолв
аплинка: его тело ещё исполняется на объекте сервисов (примесь прежнего вида).
"""
from __future__ import annotations

import sys

from awgbot.agent.gw.reserve import (notes, quorum, quorum_disk, quorum_doc, quorum_view, record, section, uplink,
                                     vote, watch)

store = section                                        # прежнее имя модуля раздела

# прежний путь модуля → модуль агента: тот же объект, не копия
SAME = {"notes": notes, "quorum": quorum, "quorum_disk": quorum_disk, "quorum_doc": quorum_doc,
        "quorum_view": quorum_view, "record": record, "store": section, "uplink": uplink, "vote": vote,
        "watch": watch}
for _old, _module in SAME.items():
    sys.modules[f"{__name__}.{_old}"] = _module

from .tgvia import ReserveTgViaMixin  # noqa: E402 — после таблицы путей: сборка обхода берёт у них замок и нить события

# имена объекта сервисов шлюза, которые исполняет сторона резерва агента
FORWARDED = (
    # файлы состояния
    "_RSV_STORE", "_QUO_STORE", "_read", "_write",
    # раздел reserve, линк к резерву, пересылка, панель и снимок
    "reserve_section", "reserve_present", "reserve_print", "reserve_apply", "reserve_link_retry_tick",
    "reserve_counters_cached", "reserve_counters_reset", "reserve_remove", "_reserve_admin_ips_known",
    "_reserve_admin_ips", "reserve_state_in", "_state_in_locked", "_share_mark_state", "_moved_withdraw",
    "reserve_share_released",
    "reserve_forward_decide", "_forward_decide_locked", "_reserve_sources", "reserve_record_fact",
    "reserve_panel_view", "_quorum_point_present", "_uplink_conf_ip", "reserve_snapshot",
    # прежняя очередь заметок, наблюдатель связи с резервом
    "reserve_legacy_notes_drop", "_rsv_thresholds", "reserve_watch_tick", "_reserve_rx", "reserve_guest_pong_in",
    "reserve_guest_word", "reserve_seen",
    # гостевой канал
    "reserve_guest_hello_body", "reserve_guest_channel_key", "reserve_guest_target", "reserve_guest_in",
    "reserve_guest_session_opened", "reserve_guest_online", "_moved_notice", "_moved_notice_locked",
    # кворум
    "quorum_section", "quorum_present", "quorum_print", "quorum_apply", "quorum_remove", "quorum_probe_ifaces",
    "_primary_away", "_conf_addrs", "quorum_runtime_plan", "quorum_timing", "quorum_my_node",
    "_quorum_epoch_known", "_quorum_epoch_sane", "_quorum_epoch_in", "_quorum_epoch_settle",
    "_quorum_take_persist", "_quorum_take_unpersist", "_quorum_epoch_persist", "_quorum_word_without_voter",
    "_quorum_need_in", "_pledge_store", "_pledge_restore", "quorum_own_view", "quorum_panel_view",
    "quorum_snapshot", "quorum_probes_apply", "quorum_tick", "quorum_reply_in", "quorum_probe_unsent",
    "_quorum_view_changed", "quorum_guest_in", "_quorum_asked", "_quorum_qview_now", "_quorum_guest_view",
    "_quorum_le_changed",
    # факт записи, перерезолв аплинка
    "record_points_to", "uplink_resolve", "uplink_set_endpoint", "uplink_reresolve_now", "uplink_reresolve",
    "_uplink_pins", "_uplink_pins_save", "_uplink_pin", "_uplink_pinned",
    # память процесса стороны резерва
    "_rsv_counters", "_rsv_moved_withdrawn", "_rsv_lv_reserve", "_rsv_legacy_notes_done", "_rsv_reserve_since",
    "_gw_qvoters", "_quo_apply_digest", "_quo_apply_mono", "_quo_ask_due", "_quo_le_sent", "_quo_reserve_online",
    "_quo_guest_session", "_quo_online_prev", "_quo_session_prev",
    # проба адреса сервера AWG по подсказке резерва: правило и его память — объектом
    "srvaddr",
)


def _side(services):
    """Сторона резерва агента шлюза этого объекта сервисов (агент собирается один раз на объект)."""
    from awgbot.domain.gateway import agentmods
    return agentmods.gw(services).reserve


def _forward(name: str) -> property:
    return property(lambda self: getattr(_side(self), name), lambda self, value: setattr(_side(self), name, value))


class GatewayReserveMixin(ReserveTgViaMixin):
    """Резерв у агента шлюза — одним миксином в GatewayServices: имена `FORWARDED` над стороной
    резерва агента и обход Telegram через резерв."""


for _name in FORWARDED:
    setattr(GatewayReserveMixin, _name, _forward(_name))


__all__ = ["FORWARDED", "SAME", "uplink", "record", "GatewayReserveMixin"]
