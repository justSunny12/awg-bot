"""rekey.py — смена ключей линка на ВПС: стадия, ответы шлюза, переключение, фиксация по hello новым ключом, сроки, возврат на старте.

Тело — у модуля слотов агента (`agent/slots/rekey/`); здесь прежние имена методов
и тело link_next: оно читает файлы .next линка (у службы хоста), его зовёт и
модуль — портом.
"""
from __future__ import annotations

from typing import Optional

from awgbot.agent.slots.rekey.live import _REKEY_LOCK, ASK_HOURS, DECLINED_HOURS, SWITCH_SECONDS  # noqa: F401
from awgbot.common import config
from awgbot.domain import gwcfg
from awgbot.domain.services.types import Notification
from awgbot.util import wgconf

from .common import log


class RekeyMixin:
    """Ключи линка меняются тем же устройством, каналом (подробно — у модуля
    слотов агента: `agent/slots/rekey/ops.py`)."""
    _REKEY_KEY = "gwlink_rekey"

    # ── состояние ────────────────────────────────────────────────────────────

    def gateway_rekey(self, slot_id: int) -> dict:
        return self.agent.rekey.state(slot_id)

    def _rekey_save(self, slot_id: int, st: dict) -> None:
        self.agent.rekey.save(slot_id, st)

    def gateway_rekey_active(self, slot_id: int) -> bool:
        return self.agent.rekey.active(slot_id)

    _REKEY_CANCEL_KEY = "gwlink_rekey_cancel"

    def gateway_rekey_cancel_peek(self, slot_id: int) -> str:
        """id отзыва, ждущий доставки, или пусто (очередь не трогается)."""
        return self.agent.rekey.cancel_peek(slot_id)

    def gateway_rekey_cancel_take(self, slot_id: int) -> str:
        """id отзыва из очереди — и снять его."""
        return self.agent.rekey.cancel_take(slot_id)

    def gateway_rekey_cancel_done(self, slot_id: int, rid: str) -> None:
        """Отзыв ушёл в сокет — снять из очереди, если там всё ещё он."""
        self.agent.rekey.cancel_done(slot_id, rid)

    def _rekey_paths(self, gw) -> tuple[str, str]:
        """(сторона ВПС .next, сторона шлюза .next)."""
        return f"{config.AWG_DIR}/{gw.link_if}.conf.next", f"/root/gw-{gw.link_if}.conf.next"

    def _rekey_env(self, gw, i1: str = "") -> dict:
        return self.agent.rekey.env(gw, i1)

    def _rekey_run(self, gw, mode: str, i1: str = "") -> Optional[str]:
        """Режим скрипта линка; отказ — причина словами, успех — None."""
        return self.agent.rekey.run(gw, mode, i1)

    # ── начало ───────────────────────────────────────────────────────────────

    def gateway_rekey_stage(self, slot_id: int, auto: str = "") -> dict:
        """«🔑 Сменить» (auto пусто) или смена без вопроса (auto: i1 | join):
        новые ключи в .next обеих сторон, живые не тронуты. Возвращает состояние."""
        return self.agent.rekey.stage(slot_id, auto)

    def _rekey_i1_for(self, gw, auto: str) -> str:
        return self.agent.rekey.i1_for(gw, auto)

    def gateway_rekey_next_body(self, slot_id: int, stage: bool = False) -> Optional[dict]:
        """Тело link_next: конфиг шлюзовой стороны с новыми ключами (чистый
        текст со штампом), отпечаток пары. Не staged/asked — None."""
        gw = self._gw_slot(slot_id)
        st = self.gateway_rekey(slot_id)
        if not stage and st.get("state") not in ("staged", "asked"):
            return None
        from awgbot.infra import hostfiles
        vps_next, gw_next = self._rekey_paths(gw)
        try:
            # новые ключи обеих сторон — у службы хоста: шлюзовой — целиком (она едет шлюзу),
            # сервера — без ключей (нужен только открытый ключ пира)
            gconf = wgconf.parse(hostfiles.text(gw_next))
            vconf = wgconf.parse(hostfiles.text(vps_next))
        except (OSError, hostfiles.HostFilesRefused, wgconf.WgConfError) as e:
            log.warning("ключи линка: слот %s, .next не прочитан: %s", slot_id, e)
            return None
        gconf.comments = []
        fp = gwcfg.key_fp(vconf.get("Peer", "PublicKey"), gconf.get("Peer", "PublicKey"))
        out = {"id": st.get("id", ""), "conf": wgconf.render(gconf, "link", stamp=gwcfg.LINK_CONTRACT), "fp": fp}
        # без вопроса в чате бота шлюза; сопряжение — агент 3.4.0 и новее
        # (join1) заведомо, а возможностей у сессии сопряжения нет
        if st.get("auto") == "join" or (st.get("auto") and "rekey2" in self.gwlink_agent_caps(slot_id)):
            out["auto"] = st["auto"]
        return out

    # ── ответы шлюза ─────────────────────────────────────────────────────────

    def gateway_rekey_ack_in(self, slot_id: int, body: dict) -> tuple[str, list[Notification]]:
        """link_ack: asked / ready ("go") / declined. (действие, уведомления)."""
        return self.agent.rekey.ack_in(slot_id, body)

    def gateway_rekey_go(self, slot_id: int) -> None:
        """link_go ушёл в сокет: дальше — переключение ВПС и срок 180 с."""
        self.agent.rekey.go(slot_id)

    def gateway_rekey_commit(self, slot_id: int) -> tuple[bool, list[Notification]]:
        """Через секунды после link_go: .next → живые, линк ВПС переподнят.
        (переключился ли, уведомления)."""
        return self.agent.rekey.commit(slot_id)

    def gateway_rekey_hello(self, slot_id: int, session_key: bytes | None = None) -> dict:
        """Сессия слота открылась: фиксация перехода по hello новым ключом.
        {"notes", "hold"}."""
        return self.agent.rekey.hello(slot_id, session_key)

    def gateway_rekey_done_in(self, slot_id: int, body: dict) -> None:
        """link_done — подтверждение шлюза для журнала: фиксирует hello."""
        self.agent.rekey.done_in(slot_id, body)

    # ── сроки и старт ────────────────────────────────────────────────────────

    def gateway_rekey_tick(self) -> tuple[list[tuple[int, str]], list[Notification]]:
        """Такт живости: ([(слот, id) для link_cancel], уведомления)."""
        return self.agent.rekey.tick()

    def gateway_rekey_startup(self) -> list[Notification]:
        """Старт бота посреди переключения: прежние ключи на место (раз за процесс)."""
        return self.agent.rekey.startup()

    def gateway_rekey_slots(self) -> list[tuple[int, str]]:
        """Шлюзы, которым смену ключей можно предложить каналом: [(слот, «имя (подпись)»)]."""
        return self.agent.rekey.slots()

    def _backup_event(self, slot_id: int, kind: str) -> None:
        """Отметка «нужна свежая копия»; отказ отметки событие не ломает."""
        self.agent.rekey.backup_event(slot_id, kind)

    def gateway_rekey_abort(self, gw) -> None:
        """Ключи линка слота меняются другим путём: переход, если шёл, снимается."""
        self.agent.rekey.abort(gw)
