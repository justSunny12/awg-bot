"""issue.py — часть пакета gwjoin (см. __init__): команда подключения.

Тело — у модуля сопряжения агента (`agent/slots/join/_issue.py`); здесь прежние
имена методов и то, что читает хост для порта модуля: токен из конфигов линка
на ключах токена и адрес сервера. Тесты подменяют `open` этого модуля, `_new_id`
и `_gwjoin_host` на классе — порты модуля зовут их отсюда в момент вызова.
"""
from __future__ import annotations

from typing import Optional

from awgbot.agent.slots.join._issue import JOIN_FLEET_BUSY  # noqa: F401  — прежнее имя (тесты, тексты)
from awgbot.agent.slots.join.live import new_id as _new_id  # noqa: F401  — id сопряжения; подменяют тесты экранов
from awgbot.common import config
from awgbot.domain.services.selfhost import own_host
from awgbot.domain.services.types import ServiceError, ServiceErrorHtml
from awgbot.util import gwlink, jointoken, timeutil, wgconf


class GwJoinIssueMixin:
    """Выпуск команды подключения."""

    def _gwjoin_next_slot(self) -> tuple[int, str, int, str]:
        """(номер, интерфейс, порт, /30) нового слота мимо слотов других живых сопряжений."""
        return self.agent.join.next_slot()

    def _gwjoin_version(self) -> str:
        return self.agent.join.version()

    def _gwjoin_kit(self) -> bool:
        return self.agent.join.kit()

    def gwjoin_command(self, token: str) -> str:
        return self.agent.join.command(token)

    def gwjoin_issue(self, *, device_id: Optional[int] = None, slot_id: Optional[int] = None,
                     same: bool = False, no_bot: bool = False) -> dict:
        """«🛰 Подключить шлюз» (slot_id нет: новый слот; device_id — своё
        устройство, None — новое «Шлюз N») или замена в слоте slot_id
        (device_id — своё / None — новое; same — «🔁 Настроить заново»: то же
        устройство). {"state", "token", "command", "stale": сообщение прежней
        команды слота или None}."""
        return self.agent.join.issue(device_id=device_id, slot_id=slot_id, same=same, no_bot=no_bot)

    def gwjoin_peek_slot(self) -> int:
        """Номер слота, который получит следующая команда «🛰 Подключить шлюз»."""
        return self.agent.join.peek_slot()

    def gwjoin_command_for(self, st: dict) -> str:
        """Та же команда для сообщения подключения; не собралась — пусто."""
        return self.agent.join.command_for(st)

    def _gwjoin_token(self, slot, jid: str, *, version: str = "", expires: str = "") -> str:
        """Токен из конфигов линка на ключах токена: закрытый ключ и Jc…H4 —
        из шлюзовой стороны (/root/gw-<линк>.conf), открытый ключ ВПС — оттуда
        же (пир), порт линка — из живого ListenPort стороны ВПС."""
        import base64
        try:
            with open(f"/root/gw-{slot.link_if}.conf", encoding="utf-8") as f:
                gconf = wgconf.parse(f.read())
            with open(f"{config.AWG_DIR}/{slot.link_if}.conf", encoding="utf-8") as f:
                vconf = wgconf.parse(f.read())
        except (OSError, wgconf.WgConfError) as e:
            raise ServiceError(f"Конфиги линка на ключах токена не прочитаны: {e}")
        obf = {k: gconf.get("Interface", k) for k in ("Jc", "Jmin", "Jmax", "S1", "S2", "S3", "S4",
                                                     "H1", "H2", "H3", "H4")}
        try:
            h = tuple(tuple(int(x) for x in str(obf[f"H{i}"]).split("-", 1)) for i in range(1, 5))
            h = tuple(x if len(x) == 2 else (x[0], x[0]) for x in h)
            tok = jointoken.JoinToken(
                slot=int(slot.id), version=version or self._gwjoin_version(), join_id=jid,
                expires=int(timeutil.parse_iso(expires).timestamp()) if expires else 0,
                host=self._gwjoin_host(), link_port=int(vconf.get("Interface", "ListenPort") or slot.link_port),
                channel_port=int(gwlink.channel_port()), gw_addr=gwlink.link_hosts(slot.link_cidr)[1],
                vps_pub=base64.b64decode(gconf.get("Peer", "PublicKey")),
                gw_priv=base64.b64decode(gconf.get("Interface", "PrivateKey")),
                jc=int(obf["Jc"]), jmin=int(obf["Jmin"]), jmax=int(obf["Jmax"]),
                s=tuple(int(obf[f"S{i}"]) for i in range(1, 5)), h=h)
            return jointoken.encode(tok)
        except (ValueError, TypeError, KeyError, jointoken.TokenError) as e:
            raise ServiceError(f"Токен подключения не собрался: {e}")

    @staticmethod
    def _gwjoin_host() -> str:
        host = own_host()      # собственный адрес, если задан, иначе адрес для пользователей
        if not host:
            raise ServiceErrorHtml("Не задан адрес сервера AWG (<code>network.server_host</code>) — шлюзу некуда подключаться")
        return host
