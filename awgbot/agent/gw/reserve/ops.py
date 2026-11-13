"""ops.py — сторона резерва на шлюзе одним объектом сборки агента шлюза.

Части лежат по файлам пакета функциями над `self: "GwReserve"`: раздел `reserve`
документа и пересылка (`section`), прежняя очередь заметок (`notes`), наблюдатель
связи с резервом (`watch`), гостевой канал (`vote`), кворум — раздел и зонды
(`quorum_doc`), диск голосующего (`quorum_disk`), взгляд, панель и снимок
(`quorum_view`), такт голосующего и слова кандидата (`quorum`), факт записи у
авторитетного сервера (`record`), перерезолв аплинка (`uplink`); проба адреса
сервера AWG по подсказке резерва — своим объектом с памятью (`srvaddr`). Здесь они
собраны в класс: что части берут у хоста и соседей — порты конструктора
(`_ports.Ports`), события — очередь сборки, память процесса — поля объекта.

Новая часть подключается так: функция над `self: "GwReserve"` в своём файле
пакета, строка `имя = модуль.имя` в теле класса ниже; хост и соседей она берёт
из `self.p`, события — из `self.events`, свою память — полем в `__init__`.
"""
from __future__ import annotations

from pathlib import Path
from typing import Final

from awgbot.agent.gw.reserve import (notes, quorum, quorum_disk, quorum_doc, quorum_view, record, section, srvaddr,
                                     uplink, vote, watch)
from awgbot.agent.gw.reserve._ports import Events, Ports
from awgbot.common import livestep
from awgbot.common.quorum.voter import Voter

__all__ = ["GwReserve", "Ports"]


class GwReserve:
    """Сторона резерва на шлюзе: раздел и линк к резерву, пересылка, гостевой канал, голосующий кворума,
    перерезолв аплинка. Файлы состояния — `reserve.json` и `quorum.json` (переживают перезапуск);
    остальное — память процесса в полях."""

    _RSV_STORE: Path = section._RSV_STORE
    _QUO_STORE: Path = quorum._QUO_STORE

    def __init__(self, *, ports: Ports, events: Events) -> None:
        """`ports` — хост и соседи; `events` — очередь событий сборки (Т-РА3, Т-РА5 и снятие их нитей)."""
        self.p: Final = ports
        self.events: Final = events
        # ── память процесса: раздел и наблюдатель ──
        self._rsv_counters: tuple[int, int] | None = None     # (rx, tx) линка к резерву — один раз на такт
        self._rsv_moved_withdrawn: int | None = None          # номер переезда, чья заметка уже снята
        self._rsv_lv_reserve: Final = livestep.Liveness()     # живость резерва по линку
        self._rsv_legacy_notes_done = False                   # прежняя очередь заметок разобрана (раз за процесс)
        self._rsv_reserve_since = ""                          # с какого момента резерв не отвечает
        # ── память процесса: голосующий ──
        self._gw_qvoters: dict[str, Voter] = {}               # зонд → голосующий
        self._quo_apply_digest: str | None = None             # что ушло в подъём зондов в прошлый раз
        self._quo_apply_mono: float | None = None             # и когда
        self._quo_ask_due: dict[str, float] = {}              # зонд → срок ответа на `qask` после свежих проб
        self._quo_le_sent: dict[str, int | None] = {}         # зонд → эпоха сервера, уже сказанная резерву
        self._quo_reserve_online = False                      # сессия гостевого канала открыта (ставит исполнитель)
        self._quo_guest_session: int | None = None            # номер сессии гостевого канала (ставит исполнитель)
        self._quo_online_prev = False                         # отметка «на связи» прошлого такта
        self._quo_session_prev: int | None = None             # и номер сессии
        # ── память процесса: проба адреса сервера AWG по подсказке резерва (правило — `srvaddr`) ──
        self.srvaddr: Final = srvaddr.SrvAddr(srvaddr.LinkHost(self))

    # ── файлы состояния ─────────────────────────────────────────────────────
    _read = section._read
    _write = section._write

    # ── раздел `reserve`, линк к резерву, пересылка, панель и снимок ────────
    reserve_section = section.reserve_section
    reserve_present = section.reserve_present
    reserve_print = section.reserve_print
    reserve_apply = section.reserve_apply
    reserve_link_retry_tick = section.reserve_link_retry_tick
    reserve_counters_cached = section.reserve_counters_cached
    reserve_counters_reset = section.reserve_counters_reset
    reserve_remove = section.reserve_remove
    _reserve_admin_ips_known = section._reserve_admin_ips_known
    _reserve_admin_ips = section._reserve_admin_ips
    reserve_state_in = section.reserve_state_in
    _state_in_locked = section._state_in_locked
    _share_mark_state = section._share_mark_state
    _moved_withdraw = section._moved_withdraw
    reserve_share_released = section.reserve_share_released
    reserve_forward_decide = section.reserve_forward_decide
    _forward_decide_locked = section._forward_decide_locked
    _reserve_sources = section._reserve_sources
    reserve_record_fact = section.reserve_record_fact
    reserve_panel_view = section.reserve_panel_view
    _quorum_point_present = section._quorum_point_present
    _uplink_conf_ip = section._uplink_conf_ip
    reserve_snapshot = section.reserve_snapshot

    # ── прежняя очередь заметок ─────────────────────────────────────────────
    reserve_legacy_notes_drop = notes.reserve_legacy_notes_drop

    # ── наблюдатель связи с резервом ────────────────────────────────────────
    _rsv_thresholds = watch._rsv_thresholds
    reserve_watch_tick = watch.reserve_watch_tick
    _reserve_rx = watch._reserve_rx
    reserve_guest_pong_in = watch.reserve_guest_pong_in
    reserve_guest_word = watch.reserve_guest_word
    reserve_seen = watch.reserve_seen

    # ── гостевой канал ──────────────────────────────────────────────────────
    reserve_guest_hello_body = vote.reserve_guest_hello_body
    reserve_guest_channel_key = vote.reserve_guest_channel_key
    reserve_guest_target = vote.reserve_guest_target
    reserve_guest_in = vote.reserve_guest_in
    reserve_guest_session_opened = vote.reserve_guest_session_opened
    reserve_guest_online = vote.reserve_guest_online
    _moved_notice = vote._moved_notice
    _moved_notice_locked = vote._moved_notice_locked

    # ── кворум: раздел документа, зонды, цифры лидера ───────────────────────
    quorum_section = quorum_doc.quorum_section
    quorum_present = quorum_doc.quorum_present
    quorum_print = quorum_doc.quorum_print
    quorum_apply = quorum_doc.quorum_apply
    quorum_remove = quorum_doc.quorum_remove
    quorum_probe_ifaces = quorum_doc.quorum_probe_ifaces
    _primary_away = quorum_doc._primary_away
    _conf_addrs = quorum_doc._conf_addrs
    quorum_runtime_plan = quorum_doc.quorum_runtime_plan
    quorum_timing = quorum_doc.quorum_timing
    quorum_my_node = quorum_doc.quorum_my_node

    # ── кворум: эпоха, обязательства и отданная точка на диске ──────────────
    _quorum_epoch_known = quorum_disk._quorum_epoch_known
    _quorum_epoch_sane = quorum_disk._quorum_epoch_sane
    _quorum_epoch_in = quorum_disk._quorum_epoch_in
    _quorum_epoch_settle = quorum_disk._quorum_epoch_settle
    _quorum_take_persist = quorum_disk._quorum_take_persist
    _quorum_take_unpersist = quorum_disk._quorum_take_unpersist
    _quorum_epoch_persist = quorum_disk._quorum_epoch_persist
    _quorum_word_without_voter = quorum_disk._quorum_word_without_voter
    _quorum_need_in = quorum_disk._quorum_need_in
    _pledge_store = quorum_disk._pledge_store
    _pledge_restore = quorum_disk._pledge_restore

    # ── кворум: свой взгляд, панель и снимок ────────────────────────────────
    quorum_own_view = quorum_view.quorum_own_view
    quorum_panel_view = quorum_view.quorum_panel_view
    quorum_snapshot = quorum_view.quorum_snapshot

    # ── кворум: подъём зондов, такт голосующего, ответы, слова кандидата ────
    quorum_probes_apply = quorum.quorum_probes_apply
    quorum_tick = quorum.quorum_tick
    quorum_reply_in = quorum.quorum_reply_in
    quorum_probe_unsent = quorum.quorum_probe_unsent
    _quorum_view_changed = quorum._quorum_view_changed
    quorum_guest_in = quorum.quorum_guest_in
    _quorum_asked = quorum._quorum_asked
    _quorum_qview_now = quorum._quorum_qview_now
    _quorum_guest_view = quorum._quorum_guest_view
    _quorum_le_changed = quorum._quorum_le_changed

    # ── факт записи у авторитетного сервера ─────────────────────────────────
    record_points_to = record.points_to

    # ── перерезолв аплинка ──────────────────────────────────────────────────
    uplink_resolve = uplink.resolve
    uplink_set_endpoint = uplink.set_endpoint
    uplink_reresolve_now = uplink.reresolve_now
    uplink_reresolve = uplink.reresolve
    _uplink_pins = uplink._pins
    _uplink_pins_save = uplink._pins_save
    _uplink_pin = uplink._pin
    _uplink_pinned = uplink._pinned
