"""_script.py — скрипт линка слота: режим у службы хоста, окружение слота, переезд
юнита первого линка, принятие линков на старте, ручной порт линка, перерисовка
файервола сервера."""
from __future__ import annotations

import ipaddress
import re
from typing import TYPE_CHECKING, Any

from awgbot.agent.kernel.transit import Notification, ServiceError
from awgbot.agent.slots.link._ports import Rec, ScriptError, log
from awgbot.proto import events as ev

if TYPE_CHECKING:
    from awgbot.agent.slots.link.ops import Link

_LINK_IF = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,14}")     # имя интерфейса линка — как его принимает скрипт


def run_link_script(m: Link, mode: str, env: Rec | None = None) -> None:
    """Режим скрипта линка слота (`install/routing-link-setup.sh`) — у службы
    хоста: параметры слота окружением по её перечню, окружение бота скрипту
    не достаётся. Отказ скрипта, срок, отказ службы — ServiceError словами."""
    try:
        m.p.host.link_script(mode, env)
    except ScriptError as e:
        raise ServiceError(str(e)) from None


def units_migrate(m: Link) -> bool:
    """Юнит первого линка — на шаблон awg-link@, а шаблон прежней версии — на текущий. Сам по себе переезд
    случился бы на первом ребуте ВПС (реассерт зовёт юнит); ждать его
    незачем — зовём --reassert явно один раз. Возвращает, был ли переезд."""
    if not m.p.setup.gw_interface() or not m.p.h.link_units_stale():
        return False
    first = m.p.h.gateway_first_slot()
    env = m.p.h.slot_env(first) if first is not None else {"LINK_IF": m.p.setup.gw_interface()}
    m.p.h.run_link_script("--reassert", env)
    return True


def links_adopt(m: Link) -> list[str]:
    """Слоты с конфигом линка, чей интерфейс не поднят (бэкап восстановлен
    на пустом сервере, --adopt в restore не прошёл): --adopt — шаблон,
    экземпляр, подъём; идемпотентен, повторяется на каждом старте, пока
    линк не встанет. Возвращает принятые линки."""
    done = []
    for g in m.p.rows.gateways():
        if not m.p.host.link_conf_exists(g.link_if):
            continue
        if m.p.host.link_up(g.link_if):
            continue
        try:
            m.p.h.run_link_script("--adopt", m.p.h.slot_env(g))
            done.append(g.link_if)
        except ServiceError as e:
            log.warning("линк %s не принят: %s", g.link_if, e)
    return done


def sync_link_ports(m: Link) -> list[Notification]:
    """Порт линка слота — по живому конфигу на ВПС. Порт меняют руками
    (ListenPort в awglink.conf, перезапуск линка): конфиг линка ведёт бот,
    ручная смена порта не поддерживается — слот держит согласованный порт
    (его знают шлюз и документ конфигурации), просим вернуть его (по разу
    на каждый ручной порт; вернули — молча)."""
    if not m.p.setup.gw_interface():
        return []
    notes = []
    for g in m.p.rows.gateways():
        if not m.p.host.link_conf_exists(g.link_if):
            continue
        port, _cidr = m.p.host.link_conf_params(g.link_if)
        hand_key = m.slot_key("gw_link_port_hand", g.id)
        if port == g.link_port:
            if m.store.get(hand_key):
                m.store.put(hand_key, "")                 # порт вернули — молча
            continue
        if (m.store.get(hand_key) or "") == str(port):
            continue
        m.store.put(hand_key, str(port))
        log.info("gateway: порт линка слота %s изменён руками на %s (согласован %s)", g.id, port, g.link_port)
        notes.append(Notification(
            m.p.setup.admin_id(),
            f"🛰 {m.p.h.gw_link(g)}: порт линка изменён руками на <code>{port}</code> "
            f"(был <code>{g.link_port}</code>) — шлюз о нём не узнает, линк не поднимется. "
            "Конфиг линка ведёт бот, ручная правка не поддерживается: "
            f"верни <code>ListenPort = {g.link_port}</code> в <code>{g.link_if}.conf</code>",
            kind=ev.evt_gateway_link_port_changed_outside))
    return notes


def firewall_refresh(m: Link, strict: bool = False) -> None:
    """Порт нового линка (и снятие старого) и карантин сопряжения — в
    таблицу хоста сразу, а не при следующей плановой перерисовке: иначе
    второй шлюз не достучится до ВПС до неё. Фильтр выключен — таблица в
    форме NAT-only, карантин рисуется и в ней (reconcile). strict — отказ
    поднимается (выпуск команды подключения без карантина не идёт)."""
    try:
        if m.p.host.nft_enabled():
            m.p.nb.firewall_apply()
        else:
            m.p.nb.fw_sync()
    except Exception as e:                            # noqa: BLE001
        log.warning("gateway: файервол хоста не перерисован: %s", e)
        if strict:
            raise ServiceError(f"таблица файервола сервера не перерисована: {e}") from None


def slot_env(m: Link, gw: Any) -> Rec:
    """Окружение скрипта линка для слота: имя интерфейса, порт, /30, хост
    Endpoint из настроек (network.self_host, иначе server_host), если задан (без него скрипт
    берёт первый глобальный адрес интерфейса — за 1:1 NAT это приватный), и
    keepalive линка."""
    # Значения слота — из базы, а скрипт линка работает от root и пишет их в
    # конфиги AWG обеих сторон: строка не по форме (перевод строки в подсети
    # дал бы конфигу лишнюю строку, а PostUp исполняет awg-quick) до скрипта не
    # доходит. База — не только свои записи: её правят и реплика, и журнал резерва.
    link_if, link_cidr = str(gw.link_if or ""), str(gw.link_cidr or "")
    try:
        net = ipaddress.IPv4Network(link_cidr)
        port = int(gw.link_port)
    except (ValueError, TypeError):
        raise ServiceError("слот шлюза в базе не по форме (подсеть или порт линка) — скрипт линка не запущен") from None
    if str(net) != link_cidr or not 1 <= port <= 65535 or not _LINK_IF.fullmatch(link_if):
        raise ServiceError("слот шлюза в базе не по форме (имя, подсеть или порт линка) — скрипт линка не запущен")
    env = {"LINK_IF": link_if, "LINK_PORT": str(port), "LINK_CIDR": link_cidr}
    # живое значение, как у ссылок пользователей: после «✏️ Домен» файл шлюза
    # не должен нести прежний хост до рестарта бота; собственный адрес
    # (network.self_host) главнее адреса для пользователей
    host = m.p.setup.own_host()
    if host:
        env["ENDPOINT_HOST"] = host
    # keepalive линка — тем же значением, что у пиров устройств: бот читает
    # YAML целиком, а скрипт линка — только awk-ом по строке в двойных
    # кавычках, и `keepalive_seconds: 25` без них у него пропадал бы в «25-35»
    env["LINK_KEEPALIVE"] = m.p.setup.keepalive()
    return env
