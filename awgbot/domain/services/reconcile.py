"""
reconcile.py — сверка состава пиров (вотчдог), реконсиляция блокировок и
SSH-фильтра после рестарта, детект рестарта сервиса. Пиры-зонды кворума
резерва (блок util/probenet) сверка не трогает: они не устройства.
"""
from __future__ import annotations

import logging
import sqlite3

from awgbot.common import config
from awgbot.proto import events as ev
from awgbot.infra import awg
from awgbot.infra import routing
from awgbot.util import probenet
from awgbot.domain.services.base import _e
from awgbot.domain.services.types import Notification


log = logging.getLogger("awgbot.services")


# Пир, которого нет в БД. Создавать пиры больше некому, кроме бота, — значит это
# либо ручная правка конфига, либо чужое вмешательство. Тревога, а не находка.
_TXT_UNKNOWN_PEER = ("🚨 Чужой пир в конфиге сервера: <code>{ip}</code> — в карантине. Пиры создаёт "
                     "только бот: это ручная правка конфига или чужое вмешательство")
# Пир исчез из конфига, а запись в БД осталась: сам бот так не удаляет —
# он снимает пира и строку разом. Значит конфиг правили мимо бота.
_TXT_PEER_GONE = ("Устройство «{name}» профиля {client} пропало из конфига сервера — бот его "
                  "не удалял. Запись убрана, чтобы база сошлась с сервером")

_TXT_FRIEND_DEVICE_GONE = ("🗑 Устройство, которым ты пользовался, удалено владельцем — "
                           "VPN на нём больше не работает")


class ReconcileMixin:
    # ── Реконсиляция состава пиров (вотчдог) ─────────────────────────────────

    def _migration_ifaces(self) -> list[str]:
        """Интерфейсы, которые бот обязан обходить: те, на которых реально живут
        устройства, плюс заданный конфигом интерфейс переезда.

        Второй нужен отдельно: между поднятием интерфейса и рождением первого
        двойника устройств на нём ещё нет, а карантин на нём уже должен
        работать — иначе чужой пир, заведённый руками в этом окне, останется
        незамеченным.

        Возвращаем СЫРЫЕ значения (пустая строка = дефолт), разрешает их
        awg.iface_of: дефолтный интерфейс может смениться, и держать в списке
        одновременно '' и 'awg0' значило бы обойти один конфиг дважды.
        """
        raw = set(self.db.distinct_ifaces())
        raw.add("")                                   # дефолтный обходим всегда
        if config.MIGRATION_INTERFACE:
            names = {awg.iface_of(x) for x in raw}
            if config.MIGRATION_INTERFACE not in names:
                raw.add(config.MIGRATION_INTERFACE)
        return sorted(raw)

    def _peers_with_ip(self, addrs: list[str], peers: list[dict]) -> dict[str, str]:
        """pubkey → ip по виду конфига интерфейса (`awg.conf_view`: адреса
        интерфейса и пиры со строками AllowedIPs). Пиры-зонды кворума (все
        AllowedIPs в блоке util/probenet) — не устройства: в результат не
        попадают, о каждом ключе — строка журнала при первой встрече (в 4.1.0
        законных зондов нет: такой пир — ручная правка, и след ему нужен);
        пир с адресом блока и ещё чем-то — попадает (сторож «чужой пир»)."""
        rule = probenet.rule_on(probenet.user_nets(addrs))   # один раз на интерфейс
        told: set = self.__dict__.setdefault("_probe_peers_told", set())
        result: dict[str, str] = {}
        for p in peers:
            if not p["pubkey"]:
                continue
            allowed = list(p["allowed"])
            ip = allowed[-1].strip().split("/")[0] if allowed else None
            if not ip:
                continue
            if rule and probenet.in_block(allowed):
                if p["pubkey"] not in told:
                    told.add(p["pubkey"])
                    log.info("сверка: пир %s… (%s) в блоке зондов кворума — не устройство, пропущен",
                             p["pubkey"][:8], ", ".join(probenet.values(allowed)))
                continue
            result[p["pubkey"]] = ip
        return result

    def reconcile_peers(self) -> list[Notification]:
        """Сверка живого конфига с БД (модуль агента peers, `sweep`). Пропавшие
        пиры → грациозный детект удаления (MISSING_SWEEPS_THRESHOLD сверок
        подряд). Неизвестные → карантин на служебном профиле + ТРЕВОГА админу.

        Раньше неизвестный пир считался находкой: приложение Amnezia могло
        завести его в обход бота, и сверка молча его усыновляла. Приложение с
        серверной стороны снято, создавать пиры больше некому, кроме нас, —
        значит пир, которого нет в базе, это ручная правка конфига или чужое
        вмешательство. Принять его молча означало бы узаконить чужой доступ.

        Порядок проходов, сверка по своему интерфейсу у каждого устройства и
        пропуск нечитаемого конфига — у модуля. Здесь — уведомления: о снятом
        устройстве — админу (кроме служебного профиля) и держателю, о чужом
        пире — админу со звуком.
        """
        swept = self.agent.peers.sweep()
        notifications: list[Notification] = []
        for gone in swept.gone:
            client = self.db.get_client(gone.profile)
            if client and not client.is_service:
                notifications.append(Notification(
                    config.ADMIN_ID,
                    _TXT_PEER_GONE.format(name=_e(gone.name), client=self.cl_link(client)),
                    kind=ev.evt_interface_config_changed_outside, variant="peer_gone"))
            holder = self.db.get_client(gone.holder) if gone.holder is not None else None
            if holder is not None and holder.tg_id:
                notifications.append(Notification(holder.tg_id, _TXT_FRIEND_DEVICE_GONE,
                                                  kind=ev.evt_interface_config_changed_outside, variant="peer_gone"))
        for unknown in swept.unknown:
            # force_sound: это событие безопасности, а не информационная строка.
            # Тихие часы для него — не та цена, которую стоит платить за сон.
            notifications.append(Notification(
                config.ADMIN_ID, _TXT_UNKNOWN_PEER.format(ip=unknown.address), force_sound=True,
                action=("unassigned", 0), kind=ev.evt_interface_foreign_peer_found))
        return notifications

    def _peer_quarantine(self, public_key: str, preshared_key: str, address: str, iface: str) -> int | None:
        """Чужой пир — запись на служебном профиле без закрытого ключа (порт
        устройств сверки пиров). Имя записи — «Неизвестный пир <адрес>»: его
        видит админ в списке устройств без профиля. None — запись не принята."""
        name = f"Неизвестный пир {address}"
        try:
            return self.db.create_device(self.db.get_service_client_id(), name, public_key, preshared_key,
                                         address, private_key=None, iface=iface)
        except sqlite3.IntegrityError as e:
            if self.reserve_refusal(e) if hasattr(self, "reserve_refusal") else None:
                log.info("reconcile_peers: следование — пир %s (%s) не заводится", name, address)
                return None
            # Адрес ещё за уходящей записью (порог MISSING_SWEEPS_THRESHOLD
            # не выбран). Пропускаем ЭТОТ пир, а не всю сверку: он попадёт в
            # карантин на сверке, где прежний владелец адреса удалится.
            log.warning("reconcile_peers: пир %s (%s) пока не в карантине: %s", name, address, e)
            return None

    # ── Реконсиляция блокировок после перезагрузки хоста ─────────────────────

    def reconcile_blocks(self, prune: bool = False) -> int:
        """Блокировки в ядре сверяются с базой (модуль агента peers,
        `blocks_sync`): заблокирован каждый, у кого block_reason != 0 (любая
        причина); в следовании — адреса держателя данных. С prune — и обратно:
        блокировка у устройства без причины снимается (разовый отказ при
        разблокировке иначе держал бы продлённого до рестарта). Блокировки не
        наших адресов (карантин неизвестных пиров) не трогаем. Возвращает число
        исправлений."""
        return self.agent.peers.blocks_sync(prune)

    def reconcile_ssh_access(self) -> None:
        """SSH-к-хосту из туннеля — только устройствам админа. Единственная
        точка: nft-таблица awg_bot_guard (infra/nftguard). Бот держит в ней set
        адресов админских устройств и сверяет его с желаемым в тех же точках,
        что и блокировки (старт, рестарт, тик монитора) плюс сразу при
        создании/удалении админского устройства: удаление устройства или
        переиспользование его IP другим профилем закрывается в пределах тика.

        Пока firewall.enabled=false (таблицу ещё не включали через
        `awg-bot firewall setup`), фильтр не ставим — включение файервола
        делается человеком с таймером отката, не ботом. Но NAT пользователей в
        host-режиме таблица держит всегда (nftguard: форма NAT-only)."""
        from awgbot.infra import nftguard
        try:
            admin_ips = self.db.admin_device_addresses(config.ADMIN_ID)
            res = nftguard.reconcile(admin_ips, channel_extra=self.gwcfg_channel_ports()[1:],
                                     transit_links=self.gateway_transit_links())
        except nftguard.GuardError as e:
            log.warning("firewall: %s", e)
            return
        if res != "ok":
            log.info("firewall: таблица awg_bot_guard — %s", res)

    # ── Детект рестарта сервиса ──────────────────────────────────────────────

    def detect_and_handle_restart(self) -> bool:
        """Сверяет метку старта сервиса с сохранённой. Изменилась (был рестарт) —
        реконсиляция блокировок. Возвращает True, если был рестарт.

        Метка — awg.service_started_at: время загрузки системы."""
        current = awg.service_started_at()
        if not current:
            return False
        stored = self.db.get_state("service_started_at")
        if current != stored:
            self.db.set_state("service_started_at", current)
            if stored is not None:                        # не первый запуск
                self.reconcile_blocks()
                self.reconcile_ssh_access()               # SSH-фильтр тоже слетел
                routing.invalidate_self_check()           # обвязка могла подняться/лечь
                return True
        return False
