"""smbtunnel.py — «SMB в туннеле»: имена SMB-серверов локальных сетей шлюзов для устройств админа через резолвер админа.

Тело — у модуля канала агента (`agent/slots/smb/`); здесь прежние имена
методов и констант. Паузу после отказа файла записей модуль читает отсюда в
момент вызова: тесты сжимают её на этом модуле.
"""
from __future__ import annotations

from awgbot.agent.slots.chan import live
from awgbot.domain.services.types import Notification

from .common import chan

SETTING = live.SMB_SETTING
_APPLIED_KEY = "smb_tunnel_applied"        # отпечаток поставленного файла записей
_ALERT_KEY = "admin_dns_alert"             # «резолвер админа не отвечает» уже сказано
_FAIL_KEY = "admin_dns_failed_once"        # прошлый тик резолвер админа молчал, тревоги ещё не было
_FAIL_PAUSE_S = 10 * 60                    # файл записей не встал — тот же файл не пробуется каждый такт


class SmbTunnelMixin:
    """Агенты шлюзов присылают каналом SMB-серверы своих сетей; при включённом
    тумблере сервер собирает из них файл записей резолвера администратора."""

    # ── доступность и тумблер ────────────────────────────────────────────────

    def smb_tunnel_on(self) -> bool:
        return chan(self).smb.on()

    def smb_tunnel_unavailable(self) -> str:
        """Почему тумблер нельзя включить; пусто — можно."""
        return chan(self).smb.unavailable()

    def smb_tunnel_set(self, on: bool) -> bool:
        """Тумблер «SMB в туннеле»: включить можно только при доступности;
        файл записей — сразу. False — тумблер переставлен, а записи поставить
        или снять не вышло."""
        return chan(self).smb.put(on)

    # ── файл записей ─────────────────────────────────────────────────────────

    def smb_tunnel_items(self) -> list[dict]:
        """SMB всех слотов на связи — в адресах в туннеле его сети."""
        return chan(self).smb.items()

    def smb_tunnel_nets(self) -> list[str]:
        """Подсети обратных зон для доменов обзора устройств администратора."""
        return chan(self).smb.nets()

    def smb_tunnel_sync(self, force: bool = False) -> bool:
        """Поставить записи резолвера админа через службу хоста, если они изменились.
        True — поставлено (или нечего ставить)."""
        return chan(self).smb.sync(force)

    def smb_tunnel_slot(self, gw) -> bool:
        """SMB этого слота сейчас в резолвере админа."""
        return chan(self).smb.slot(gw)

    # ── резолвер админа: старт и здоровье ────────────────────────────────────

    def admin_dns_ensure(self) -> None:
        """Старт бота: резолвер админа и файл записей."""
        chan(self).smb.dns_ensure()

    def admin_dns_health_tick(self) -> list[Notification]:
        """Резолвер админа поставлен — обязан отвечать; заодно — файл записей."""
        return chan(self).smb.dns_health_tick()
