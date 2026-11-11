"""
privatedns.py — свой DNS-резолвер пользователей: прежние имена `Services` поверх
модуля агента `resolver`. Подмешивается в Services.

Адрес резолвера — собственный адрес сервера в туннеле, <подсеть>.1; на нём
слушает dnsmasq (install/awg-resolver-setup.sh). Свежая установка получает его
в оба поля DNS сразу. Живой установке с публичным адресом бот предлагает
перейти: адрес DNS вшит в каждую выданную ссылку, поэтому переход идёт через
переезд профилей — «сейчас», «при следующем переезде» или «не нужно».
Решение хранит модуль; переезд читает его на включении рычага, финал стирает.

Здесь — только перевод: ответы модуля в прежние словари и уведомления с
прежними текстами, отказ службы хоста на старте переезда — в прежний
`ResolverError` (его слова идут в отказ переезда). Имена, которые зовёт
переезд (`domain/migration/*`), прежние.

Гостевой экземпляр модуля не собирает: чтения и решение у него отказывают
прежним отказом гостя, шаги выхода из переезда и такт старта ничего не делают.
"""
from __future__ import annotations

import logging

from awgbot.common import config
from awgbot.infra import resolver
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError

log = logging.getLogger(__name__)


class PrivateDnsMixin:

    def _resolver(self):
        """Модуль резолвера; у гостевого экземпляра его нет — прежний отказ гостя."""
        got = self.agent.resolver
        if got is None:
            from awgbot.domain.services.reserve.guest import GUEST_REFUSED
            from awgbot.domain.services.types import ServiceError
            raise ServiceError(GUEST_REFUSED)
        return got

    # ── состояние ────────────────────────────────────────────────────────────

    def private_dns_decision(self) -> str:
        return self._resolver().info().decision

    def set_private_dns_decision(self, value: str) -> None:
        if value not in ("", "pending", "dismissed"):
            raise ValueError(value)
        self._resolver().decision_put(value)

    def private_dns_info(self) -> dict:
        """Для экрана сервера и инфобокса.

        mode: private — оба поля на этом хосте (резолвер стоит);
              public  — хотя бы одно поле публичное, можно перейти.
        """
        info = self._resolver().info()
        return {"dns1": info.dns1, "dns2": info.dns2, "target": info.target, "mode": info.mode,
                "decision": info.decision, "installed": info.installed}

    def private_dns_offer_due(self) -> bool:
        """Показывать инфобокс при старте: адрес публичный, решения ещё нет."""
        return self._resolver().offer_due()

    def private_dns_for_migration(self) -> bool:
        """Двойники переезда получают свой резолвер: адрес уже приватный (он
        умрёт со старым интерфейсом — новый обязателен) либо админ решил
        перейти («сейчас» и «при следующем переезде» оба пишут pending)."""
        return self._resolver().for_migration()

    # ── связка с переездом ───────────────────────────────────────────────────

    def private_dns_on_migration_start(self, new_prefix: str) -> str:
        """Перед рождением двойников: резолвер слушает <новая подсеть>.1, адрес
        записан в app.awg.migration_dns. Возвращает адрес или "" (не нужно).
        ResolverError — наверх: рождать двойников с мёртвым DNS нельзя."""
        try:
            addr = self._resolver().on_migration_start(new_prefix)
        except ApiError as e:
            if e.name == "unavailable":
                raise resolver.ResolverError(str(e.data.get("detail") or "")) from None
            raise
        return addr or ""

    def private_dns_on_promote(self, old_prefix: str) -> str:
        """Финал: dns1/dns2 = адрес двойников, старый адрес снят с резолвера,
        решение стёрто. Возвращает новый адрес или "" (переезд без DNS)."""
        mod = self.agent.resolver
        addr = mod.on_promote(old_prefix) if mod is not None else None
        if not addr:
            return ""
        # резолвер админа отдаёт остальное резолверу пользователей — на новый адрес
        # сразу, не при следующем старте бота (у устройств админа иначе нет DNS)
        ensure = getattr(self, "admin_dns_ensure", None)
        if ensure is not None:
            try:
                ensure()
            except Exception as e:                        # noqa: BLE001
                log.warning("финал переезда: резолвер админа не подтянут: %s", e)
        return addr

    def private_dns_on_cancel(self) -> None:
        """Отмена переезда: адрес двойников с резолвера снимается, ключ
        очищается; решение админа остаётся — следующий переезд его исполнит."""
        mod = self.agent.resolver
        if mod is not None:
            mod.on_cancel()

    # ── здоровье резолвера (тик монитора) ────────────────────────────────────

    def resolver_ensure_dropin(self) -> None:
        """Override юнита dnsmasq — к версии из поставки (см. resolver.ensure_dropin).
        Резолвера нет — скрипт сам ничего не делает."""
        mod = self.agent.resolver
        if mod is not None:
            mod.ensure_dropin()

    def resolver_health_tick(self) -> list:
        """Приватный DNS у пользователей — значит резолвер обязан отвечать. Проба
        UDP-запросом с хоста, с повторами (resolver.probe). Отказ — тревога, только
        если молчал и прошлый тик: одна неудачная проба людей без DNS не оставляет,
        а критичная тревога будит админа. Отказ — одно уведомление, восстановление — одно."""
        from awgbot.domain.services import Notification
        note = self._resolver().tick()
        if note is None:
            return []
        shown = ", ".join(f"<code>{a}</code>" for a in note.addrs)
        if note.what == "restored":
            return [Notification(config.ADMIN_ID, f"🟢 Резолвер пользователей снова отвечает ({shown})",
                                 kind=ev.evt_dns_resolver_restored)]
        hint = ("юнит dnsmasq не активен — <code>journalctl -u dnsmasq -o short-iso -e</code>"
                if note.hint == "unit_inactive" else
                "юнит жив, но на адресе не отвечает — <code>awg-bot resolver status</code>")
        return [Notification(config.ADMIN_ID,
                             f"🔴 <b>Резолвер пользователей не отвечает</b> ({shown}): у людей нет DNS. {hint}",
                             force_sound=True, critical=True, kind=ev.evt_dns_resolver_down,
                             variant=note.hint or "no_answer")]
