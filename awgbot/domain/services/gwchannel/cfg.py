"""cfg.py — документ конфигурации слота: желаемое, поколение, что доставить, ответ шлюза.

Тело — у модуля канала агента (`agent/slots/cfg/`); здесь прежние имена
методов и ключей и то, что читает хост для порта `Host` модуля: конфиги линка
(у службы хоста), собственный адрес сервера (`own_host`) и
имя хоста (`socket`) — порт зовёт их отсюда в момент вызова.
"""
from __future__ import annotations

import re
import socket

from awgbot.agent.slots.cfg import _desired
from awgbot.domain.services.selfhost import own_host

from .common import chan


def _link_source(link_if: str) -> str:
    """Шлюзовая сторона линка (`/root/gw-<линк>.conf`, читает служба хоста); не
    прочитана — `OSError` (служба хоста не ответила — тоже, с её словами)."""
    from awgbot.infra import hostfiles
    try:
        return hostfiles.side(link_if)
    except hostfiles.HostFilesRefused as e:
        raise hostfiles.as_os(e, hostfiles.side_path(link_if)) from None


def _live_port(gw) -> int:
    """Порт линка — факт из живого конфига сервера (у службы хоста, без ключей),
    как при сборке файла; не прочитан — порт строки слота (согласованный)."""
    from awgbot.infra import hostfiles
    try:
        m = re.search(r"^ListenPort\s*=\s*(\d+)", hostfiles.open_text(gw.link_if), re.M)
        if m:
            return int(m.group(1))
    except (OSError, hostfiles.HostFilesRefused):
        pass
    return int(gw.link_port)


def _own_host() -> str:
    return own_host()


def _hostname() -> str:
    return socket.gethostname()


class CfgMixin:
    """Сервер — источник желаемого: документ каждый раз вычисляется из тех же
    источников, из которых собирается файл первого применения. Второй схемы
    нет — расходиться ей не с чем."""
    _GWCFG_GEN_KEY = "gwcfg_gen"
    _GWCFG_HASH_KEY = "gwcfg_hash"
    _GWCFG_ACK_KEY = "gwcfg_ack"
    _GWCFG_LINK_ERR_KEY = "gwcfg_link_err"     # почему желаемый конфиг линка не собран (К5)
    _GWCFG_UPLINK_ERR_KEY = "gwcfg_uplink_err"  # почему раздел uplink не едет: не прошёл проверку агента
    _GWCFG_ENV_ERR_KEY = "gwcfg_env_err"        # раздел env не прошёл проверку — документа нет вовсе

    # ── желаемое ─────────────────────────────────────────────────────────────

    def gwcfg_env(self, gw) -> dict:
        """Раздел env — в именах документа."""
        return chan(self).cfg.env(gw)

    def gwcfg_link_conf(self, gw, env: dict) -> str:
        """Желаемый конфиг линка шлюзовой стороны; не собрался — пусто, причина —
        в gwcfg_link_error."""
        return chan(self).cfg.link_conf(gw, env)

    def _gwcfg_link_error_set(self, slot_id: int, text: str) -> None:
        chan(self).cfg.link_error_set(slot_id, text)

    def gwcfg_link_error(self, slot_id: int) -> str:
        return chan(self).cfg.link_error(slot_id)

    def gwcfg_uplink(self, gw) -> dict | None:
        """Раздел uplink: конфиг устройства-шлюза в форме для шлюза и ключи
        признания; нет устройства или конфиг не собран — None."""
        return chan(self).cfg.uplink(gw)

    def gwcfg_old_uplink(self) -> list[tuple[str, dict, int]]:
        """Финал переезда: слоты, чей шлюз ещё не поднимал аплинк двойника. [(имя, бот, слот)]."""
        return chan(self).cfg.old_uplink()

    def gwcfg_token(self, gw) -> dict | None:
        """Раздел token — только токен, введённый аварийной кнопкой."""
        return chan(self).cfg.token(gw)

    def gwcfg_mail(self) -> dict | None:
        return chan(self).cfg.mail()

    @staticmethod
    def gwcfg_server() -> dict | None:
        return _desired.server_named(_hostname)

    def gwcfg_desired(self, gw) -> dict:
        """Разделы документа слота: None — у сервера раздела нет."""
        return chan(self).cfg.desired(gw)

    @staticmethod
    def gwcfg_prints(sections: dict) -> dict:
        """Отпечатки разделов желаемого — пусто у отсутствующего раздела."""
        return _desired.prints(sections)

    # ── поколение и документ ─────────────────────────────────────────────────

    def gwcfg_doc(self, gw) -> dict:
        """Документ слота с поколением: {gen, hash, sections, prints}."""
        return chan(self).cfg.doc(gw)

    def gwcfg_ack(self, slot_id: int) -> dict:
        return chan(self).cfg.ack(slot_id)

    def gwcfg_ack_in(self, slot_id: int, body: dict) -> dict:
        """Ответ шлюза на документ — одним JSON в state."""
        return chan(self).cfg.ack_in(slot_id, body)

    def gwcfg_ack_take(self, slot_id: int, body: dict) -> tuple[dict, list]:
        """cfg_ack от слушателя: ответ сохранён и уведомления о нём."""
        return chan(self).cfg.ack_take(slot_id, body)

    def gwcfg_due(self, gw) -> dict | None:
        """Что отправить слоту сейчас, или None."""
        return chan(self).cfg.due(gw)

    def gwcfg_diff(self, gw, doc: dict, have: dict) -> list[str]:
        """Разделы, в которых желаемое расходится с отпечатками снимка."""
        return chan(self).cfg.diff(gw, doc, have)

    def gwcfg_card(self, gw, snap: dict) -> dict:
        """Что карточка слота знает о документе — только state."""
        return chan(self).cfg.card(gw, snap)

    # ── порт канала: смена без обрыва ─────────────────────────────────────────
    _CHPORT_CUR_KEY = "gw_chport_cur"
    _CHPORT_PREV_KEY = "gw_chport_prev"            # «порт|когда»: прежний порт слушаем ещё неделю
    CHPORT_PREV_DAYS = 7

    def gwcfg_channel_port_tick(self, cur: int | None = None) -> None:
        """Заметить смену routing.link_channel_port: прежний порт слушаем ещё неделю."""
        chan(self).cfg.channel_port_tick(cur)

    def gwcfg_channel_ports(self, cur: int | None = None) -> list[int]:
        """Порты канала для слушателя и файервола: текущий и прежний, пока тот
        не отслужил неделю."""
        return chan(self).cfg.channel_ports(cur)

    def gwcfg_forget(self, slot_id: int) -> None:
        """Состояние документа слота — по реестру slotkeys."""
        chan(self).cfg.forget(slot_id)
