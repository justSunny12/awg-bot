"""feeds.py — фиды локальной сети: скачивание на сервере, отпечаток, ответы шлюзов.

Тело — у модуля канала агента (`agent/slots/feeds/_feeds.py`); здесь прежние
имена методов и ключей и файл фидов: путь к нему и чтение (тесты подменяют путь
на классе и читают фиды у примеси без сервисов), порт `Host` модуля зовёт их
отсюда.
"""
from __future__ import annotations

from awgbot.agent.slots.chan import live
from awgbot.common import config
from awgbot.util import jsonfile

from .common import chan


class FeedsMixin:
    # ── списки локальной сети по каналу ──────────────────────────────────────
    _LAN_ITDOG = live.LAN_ITDOG
    _LAN_DOMAINS_URL = live.LAN_DOMAINS_URL
    _LAN_SERVICES = live.LAN_SERVICES
    _LAN_GOOG_URL = live.LAN_GOOG_URL
    _LAN_FEEDS_AT_KEY = "gwlink_lan_feeds_at"
    # момент последней удачной сверки с источниками — и когда фиды не изменились:
    # по нему канал заново подтверждает шлюзам «у тебя актуальные» (deliver_lists)
    _LAN_FEEDS_CHECKED_KEY = "gwlink_lan_feeds_checked"
    _LAN_FEEDS_MISS_KEY = "gwlink_lan_feeds_miss"      # неполных сборов подряд при прежнем фиде
    _LAN_FEEDS_MISS_MAX = live.FEEDS_MISS_MAX          # столько подряд — публикуем неполный: источник пропал надолго
    _GWLINK_LISTS_KEY = "gwlink_lists"

    def _lan_feeds_path(self):
        return config.DATA_DIR / "lan-feeds.json"

    def gwlink_lan_feeds(self) -> dict:
        """{'hash', 'domains', 'nets', 'fetched_at'} или пусто — фидов ещё нет."""
        data = jsonfile.read_dict(self._lan_feeds_path())
        return data if data.get("hash") else {}

    def gwlink_lan_feeds_digest(self) -> str:
        """Отпечаток текущих фидов без разбора всего файла на каждом такте."""
        return chan(self).feeds_digest()

    def gwlink_lan_feeds_update(self, force: bool = False) -> bool:
        """Скачать фиды локальной сети для шлюзов. True — фиды сменились."""
        return chan(self).feeds_update(force)

    def gwlink_lan_feeds_checked(self) -> str:
        """Когда сервер последний раз удачно сверил фиды с источниками (epoch);
        пусто — ещё не сверял с этой версии."""
        return chan(self).feeds_checked()

    def gwlink_lists_ack_in(self, slot_id: int, body: dict) -> None:
        chan(self).lists_ack_in(slot_id, body)

    def gwlink_lists(self, slot_id: int) -> dict:
        """Что шлюз ответил на последнюю доставку фидов: ok, hash, at, error."""
        return chan(self).lists(slot_id)
