"""
backups.py — бэкап сервера AWG в сервисном слое: прежние имена над модулем
копий агента (`agent/backups/`: снятие копии, копия по событию, кто держит
копию, подпись копии с описью шлюзов, строки раздела «💾 Бэкапы» по слотам,
ожидание шлюзов после восстановления).

Модуль отвечает фактами (что сказать в подписи, кто вышел на связь, кто не
вышел за срок) — тексты, ссылки на экраны и уведомления строятся здесь прежними
функциями текста и с прежними событиями.
"""
from __future__ import annotations

import logging

from awgbot.agent.backups._events import EVENT_FILE_KEY, EVENT_KEY, EVENT_SETTLE_S
from awgbot.agent.backups._slots import BackupBusy
from awgbot.agent.backups._wait import WAIT_KEY
from awgbot.proto import events as ev
from awgbot.util import timeutil

log = logging.getLogger("awgbot.services")

__all__ = ["BackupBusy", "BackupsMixin", "EVENT_FILE_KEY", "EVENT_KEY", "EVENT_SETTLE_S"]


class BackupsMixin:
    # ── доставка копии на почту ──────────────────────────────────────────────

    def backup_channel(self) -> str:
        """telegram | email; email — только при настроенной почте, иначе Telegram."""
        return self.agent.backups.channel()

    def email_send_backup(self, paths, caption: str = "") -> None:
        """Файлы бэкапа — вложениями на сам ящик. Только шифрованные: в БД
        приватные ключи. Тема — заголовок подписи копии, тело — как
        восстановить и опись шлюзов."""
        from awgbot.domain.notices import backup as nb
        stamp = timeutil.fmt_dt_ui(timeutil.now(), year=True)   # «17.10.26 08:08 (UTC+5)»: письмо лежит годами
        text = nb.plain(caption) if caption else f"💾 Резервная копия сервера AWG от {stamp}"
        head, _, rest = text.partition("\n")
        self.agent.backups.email_send(list(paths), head, nb.MAIL_BODY + (f"\n\n{rest}" if rest else ""))

    def make_backup(self) -> list[str]:
        """Одна резервная копия — один шифрованный архив; без фразы —
        BackupKeyMissing. Разворачивается `awg-bot restore`."""
        return self.agent.backups.make()

    # ── смена ключей линка в работе: копия ждёт её конца ─────────────────────

    def backup_rekey_busy(self) -> BackupBusy | None:
        """Из-за кого копия ждёт факта — фиксации или возврата; None — никто."""
        return self.agent.backups.rekey_busy()

    # ── копия по событию ─────────────────────────────────────────────────────

    def backup_event_mark(self, kind: str, slot: int | None = None) -> None:
        """Событие, после которого нужна свежая копия. Без фразы и при
        выключенных автобэкапах — ничего."""
        self.agent.backups.event_mark(kind, slot)

    def backup_event_take(self) -> dict | None:
        """Отметка, по которой пора снимать копию; рано, нет или смена ключей
        идёт — None."""
        return self.agent.backups.event_take()

    def backup_event_done(self, at: str) -> None:
        """Копия по событию доставлена: отметка снимается, если за это время
        новых событий не было."""
        self.agent.backups.event_done(at)

    def backup_event_paths(self, due: dict) -> list[str]:
        """Файл копии по этой отметке: собранный, но не доставленный в прошлый
        такт, — тот же; иначе — новый."""
        return self.agent.backups.event_paths(due)

    def backup_event_covered(self, made_at: str) -> None:
        """Доставлена копия, снятая не раньше последнего события: отметка
        события закрыта."""
        self.agent.backups.event_covered(made_at)

    # ── подпись копии и раздел ───────────────────────────────────────────────

    def backup_caption(self, due: dict | None = None) -> str:
        """Подпись копии в чате и тело письма: дата, шлюзы, отклонения;
        копия по событию — с причиной в заголовке."""
        from awgbot.domain.notices import backup as nb
        facts = self.agent.backups.caption(due)
        bot = getattr(self, "bot_username", "") or ""
        refs, offline = [], []
        for g in facts.gateways:
            ref = nb.gw_ref(g.name, g.label, slot=g.slot, bot_username=bot)
            refs.append(ref)
            if g.offline is not None:
                offline.append((ref, *g.offline))
        why = [{"kind": w.kind, "ref": nb.gw_ref(w.name, w.label, slot=w.slot, bot_username=bot) if w.name else ""}
               for w in facts.why]
        return nb.backup_caption(timeutil.fmt_dt_ui(timeutil.now(), year=True), refs, offline,
                                 nb.event_tail(why), partial=facts.partial)

    def backup_slot_states(self) -> list[tuple]:
        """[(слот, «имя», подпись, состояние, seen, keep_at)] — строки раздела,
        только где есть что сказать."""
        return self.agent.backups.slot_states()

    # ── после восстановления: ждём выхода шлюзов на связь (факт, не отметка) ──

    WAIT_KEY = WAIT_KEY

    def restore_wait_start(self, report: dict) -> list:
        """Отчёт ушёл: по каждому слоту, к которому бэкап применён, ждём hello;
        слот, уже вышедший на связь в этом процессе, — сразу «на связи»."""
        return [self._wait_back(b) for b in self.agent.backups.restore_wait_start(report)]

    def _wait(self) -> dict:
        return self.agent.backups.restore_wait()

    def _wait_bot(self, slot: int) -> dict:
        """Бот шлюза слота — для ссылки на его чат; слота нет или бот неизвестен — пусто."""
        try:
            return self.gw_bot_identity(slot) if self.db.gateway(slot) is not None else {}
        except Exception:                                 # noqa: BLE001 — ссылка не обязательна
            return {}

    def _wait_no_bot(self, slot: int) -> bool:
        """У шлюза слота своего бота нет; слота нет или узнать нечем — как у шлюза с ботом."""
        try:
            return bool(self.db.gateway(slot) is not None and self.gateway_no_bot(slot))
        except Exception:                                 # noqa: BLE001 — вариант строки не обязателен
            return False

    def _wait_ref(self, slot: int, rec: dict) -> str:
        from awgbot.domain.notices import backup as nb
        gw = self.db.gateway(slot)
        name, label = (self._gw_name(gw), gw.label or "") if gw is not None else (rec.get("name", ""),
                                                                                 rec.get("label", ""))
        return nb.gw_ref(name, label, slot=slot if gw is not None else 0,
                         bot_username=getattr(self, "bot_username", "") or "")

    def _wait_back(self, back):
        from awgbot.common import config
        from awgbot.domain.notices import backup as nb
        from awgbot.domain.services.types import Notification
        return Notification(config.ADMIN_ID, nb.gateway_back(self._wait_ref(back.slot, back.rec)), silent=True,
                            kind=ev.evt_backup_gateway_back)

    def restore_wait_hello(self, slot_id: int) -> list:
        """Шлюз вышел на связь после восстановления — без звука, один раз."""
        back = self.agent.backups.restore_wait_hello(slot_id)
        return [] if back is None else [self._wait_back(back)]

    def restore_wait_tick(self) -> list:
        """Такт канала: кто не вышел за срок — одно уведомление на слот (без
        звука), дальше ожидание снимается."""
        from awgbot.common import config
        from awgbot.domain.notices import backup as nb
        from awgbot.domain.services.types import Notification
        late = self.agent.backups.restore_wait_tick()
        if late is None:
            return []
        return [Notification(config.ADMIN_ID,
                             nb.gateway_not_back(self._wait_ref(b.slot, b.rec), empty=late.empty,
                                                 link_if=str(b.rec.get("link_if") or ""),
                                                 bot=self._wait_bot(b.slot), no_bot=self._wait_no_bot(b.slot)),
                             silent=True,
                             kind=ev.evt_backup_gateway_not_back,
                             variant="empty_server" if late.empty else "same_link")
                for b in late.slots]
