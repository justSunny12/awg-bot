"""collect.py — часть пакета nftguard (см. __init__)."""
from __future__ import annotations

import ipaddress
import re
from pathlib import Path
from awgbot.agent.firewall.spec import resolve as _spec_resolve
from awgbot.core.iface.model import JOIN_STAMP  # noqa: F401 — прежнее имя: штамп пишет скрипт линка, разбирает служба хоста
from awgbot.common import config, settings
from awgbot.infra import nftguard as pkg       # имена пакета — через него: их подменяют тесты


# ── разбор вайтлиста: IP, CIDR, имя (DynDNS) ─────────────────────────────────
# Кэш, срок и потолок ожидания — у резолва модуля агента: кэш один на процесс,
# прежний путь и модуль видят одни ответы.
_resolve_cache = _spec_resolve.CACHE
_RESOLVE_TTL = _spec_resolve.TTL
_RESOLVE_TIMEOUT = _spec_resolve.TIMEOUT


def _getaddrinfo_timed(host: str):
    """getaddrinfo с потолком ожидания — общая реализация (util/nets)."""
    from awgbot.util.nets import getaddrinfo_timed
    return getaddrinfo_timed(host, timeout=pkg._RESOLVE_TIMEOUT)


def _resolve(host: str) -> list[str]:
    """Адреса имени с кэшем процесса (`agent/firewall/spec/resolve`); спрашивает
    прежний `_getaddrinfo_timed` — его подменяют тесты."""
    return _spec_resolve.resolve(host, via=pkg._getaddrinfo_timed)


def resolve_allow(entries) -> tuple[list[str], list[str], list[str]]:
    """Вайтлист из conf → (v4, v6, нерезолвящиеся имена). Порядок стабильный."""
    v4, v6, bad, _hosts = pkg.resolve_entries(entries)
    return sorted(set(v4), key=ipaddress.ip_network), sorted(set(v6), key=ipaddress.ip_network), bad


# ── сбор спецификации из conf и живого хоста ─────────────────────────────────

def _ports_from_conf(entries) -> list[int]:
    out: list[int] = []
    for p in entries or []:
        try:
            n = int(p)
        except (TypeError, ValueError):
            pkg.log.warning("firewall: порт %r не число — пропущен", p)
            continue
        if 1 <= n <= 65535 and n not in out:
            out.append(n)
    return out


def conf_heads() -> dict:
    """Открытое конфигов каталога AWG (имя → `ConfHead`: порт, `Table = off`, штамп
    сопряжения, строки `Address`) — у службы хоста, без ключей. Каталог root, а
    в конфигах закрытые ключи: сам процесс их не читает. Отказ — `GuardError`:
    таблица, собранная без портов непрочитанных конфигов, закрыла бы вход
    интерфейсам и линкам, а принятая остаётся, пока сборка не удалась."""
    from awgbot.infra import hostfiles
    try:
        return {str(h.name): h for h in hostfiles.heads()}
    except hostfiles.HostFilesRefused as e:
        raise pkg.GuardError(str(e)) from None


def _open_conf(iface: str) -> str | None:
    """Конфиг интерфейса без ключей у службы хоста; файла нет — `None`. Не
    прочитан или служба не ответила — `GuardError`, а не «конфига нет»."""
    from awgbot.infra import hostfiles
    try:
        return hostfiles.open_text(iface)
    except FileNotFoundError:
        return None
    except OSError as e:
        raise pkg.GuardError(f"конфиг {iface} не прочитан ({e.strerror or e})") from None
    except hostfiles.HostFilesRefused as e:
        raise pkg.GuardError(str(e)) from None


def listen_ports() -> list[int]:
    """ListenPort всех *.conf в каталоге awg: интерфейсы AWG сервера (в т.ч.
    переезда) и линк до шлюза. Плюс network.server_port из conf — порт сервера
    открыт и тогда, когда его конфига в каталоге нет."""
    ports: list[int] = []
    for head in pkg.conf_heads().values():
        if head.port is not None and head.port not in ports:
            ports.append(int(head.port))
    if config.SERVER_PORT and config.SERVER_PORT not in ports:
        ports.append(int(config.SERVER_PORT))
    return ports


def tunnel_nets() -> list[str]:
    nets = [f"{config.SUBNET_PREFIX}.0/24"]
    if config.MIGRATION_INTERFACE and config.MIGRATION_SUBNET_PREFIX:
        m = f"{config.MIGRATION_SUBNET_PREFIX}.0/24"
        if m not in nets:
            nets.append(m)
    return nets


def build_spec(admin_ips, channel_extra=(), transit_links=(), *, ssh_allow=None, filter=None) -> pkg.GuardSpec:
    """Спецификация таблицы. admin_ips — адреса устройств админа, transit_links —
    линки слотов с VPN-транзитом (между ними открыт форвардинг линк ↔ линк):
    оба списка — из БД вызывающего; без БД (CLI до старта бота) — пусто, то
    есть транзит между линками закрыт.

    `ssh_allow` и `filter` — значения вместо настроек: так собирается таблица,
    которую только пробуют (вайтлист и «фильтр включён» ещё не записаны —
    запишутся после подтверждения), и форма без фильтра при его снятии."""
    links = pkg.link_ifaces()
    allow = pkg.ssh_allow(list(ssh_allow) if ssh_allow is not None
                          else settings.get("app.firewall.ssh_allow", []) or [])
    v4, v6, bad = allow["v4"], allow["v6"], allow["bad"]
    ssh_open = not v4 and not v6
    admin = sorted({str(ipaddress.ip_address(a)) for a in (admin_ips or [])
                    if pkg._is_v4(a)}, key=ipaddress.ip_address)
    return pkg.GuardSpec(
        ssh_port=int(settings.get_int("app.network.ssh_port", config.SSH_PORT)),
        ssh_allow4=v4, ssh_allow6=v6, ssh_open=ssh_open,
        tunnel_nets4=pkg.tunnel_nets(), tunnel_admin4=admin,
        tunnel_ifs=pkg._tunnel_ifs(),
        udp_ports=pkg.listen_ports() + zone_link_ports(),
        open_tcp=pkg._ports_from_conf(settings.get("app.firewall.open_tcp", [])),
        open_udp=pkg._ports_from_conf(settings.get("app.firewall.open_udp", [])),
        unresolved=bad, ssh_hosts=allow["hosts"], ssh_held=allow["held"],
        nat_exclude_ifs=pkg._nat_exclude_ifs(),
        filter=pkg.enabled() if filter is None else bool(filter),
        peer_link_ifs=pkg._peer_link_ifs(links, transit_links),
        peer_link_block=links if len(links) >= 2 else [],
        link_peers4=pkg.link_peer_addrs(),
        link_ifs=links,
        link_channel_port=pkg.link_channel_port(),
        # прежний порт канала после смены — неделю открыт тоже (gwcfg_channel_ports)
        link_channel_extra=[int(p) for p in channel_extra if int(p) and int(p) != pkg.link_channel_port()],
        admin_dns4=_admin_dns_addr(),
        lan_space4=_lan_space(),
        wan_ifs=pkg.wan_ifaces(),
        quarantine_ifs=pkg.quarantine_ifaces(links),
        quarantine_pairs=quarantine_pairs(pkg.quarantine_ifaces(links)),
        **pair_link(),
        **rfpeer(),
        **guest_zone(),
        **zone_tg(),
        **quorum_probe(),
    )


def quorum_probe() -> dict:
    """Ответчик кворума — из конфига интерфейса AWG, без БД: второй адрес из блока
    зондов (util/probenet) отдельной строкой `Address`; его нет — полей нет."""
    from awgbot.util import probenet
    head = pkg.conf_heads().get(config.AWG_INTERFACE)
    if head is None:
        return {}
    for a in probenet.values(list(head.addrs)):
        if probenet.is_probe(a):
            try:
                iface = ipaddress.ip_interface(a)
            except ValueError:
                continue
            try:
                from awgbot.infra import quoprobe
                port = quoprobe.port()
            except Exception:                              # noqa: BLE001
                from awgbot.util.quorum.timing import DEFAULT_PORT
                port = DEFAULT_PORT
            return {"probe_if": config.AWG_INTERFACE, "probe_net4": str(iface.network), "probe_resp4": str(iface.ip),
                    "probe_port": int(port)}
    return {}


def zone_tg() -> dict:
    """Выход агентов шлюзов основы из зоны в Telegram: veth awggx стоит с оболочкой
    (state.json: tg=up), не только в переезде; его нет — полей нет."""
    from awgbot.infra import rsvzone
    st = rsvzone.state()
    if str(st.get("tg") or "") != "up":
        return {}
    try:
        net = ipaddress.ip_network(str(st.get("zone_tg_cidr") or "169.254.77.8/30"), strict=False)
    except ValueError:
        return {}
    return {"zone_tg_if": "awggx-h", "zone_tg_net4": str(net), "tg_out4": list(pkg.TG_OUT4)}


def zone_link_ports() -> list[int]:
    """UDP-порты сторон постоянных линков шлюзов основы (конфиги в
    `reserve/links/`, сокеты у хоста) — открыть во входе хоста."""
    out: list[int] = []
    try:
        from awgbot.infra import rsvzone
        for path in sorted(rsvzone.links_dir(config.DATA_DIR).glob("awglink*.conf")):   # тот же каталог, что пишет zonelinks
            m = re.search(r"(?m)^\s*ListenPort\s*=\s*(\d+)", path.read_text(encoding="utf-8"))
            if m and 0 < int(m.group(1)) < 65536:
                out.append(int(m.group(1)))
    except OSError:
        pass
    return out


def guest_zone() -> dict:
    """Гостевая зона резерва — из состояния зоны (state.json, без БД): порт
    клона, veth, адрес зоны, порт вебхука, пересылка хвоста, пул Telegram.
    Зоны нет или она пуста (idle) — полей нет."""
    from awgbot.infra import rsvzone
    st = rsvzone.state()
    phase = str(st.get("phase") or "idle")
    if phase not in ("taking", "serving", "relay"):
        return {}
    out: dict = {"guest_phase": phase}
    try:
        port = int(st.get("port") or 0)
    except (TypeError, ValueError):
        port = 0
    ports = [int(p) for p in str(st.get("ports") or "").split() if p.isdigit() and 0 < int(p) < 65536] or ([port] if port else [])
    cidr = str(st.get("zone_cidr") or "169.254.77.0/30")
    try:
        net = ipaddress.ip_network(cidr, strict=False)
        hosts = list(net.hosts())
        zone4 = str(hosts[1]) if len(hosts) >= 2 else ""
        net4 = str(net)
    except ValueError:
        zone4, net4 = "", ""
    if phase in ("taking", "serving"):
        out.update(guest_udp_port=port, guest_udp_ports=ports, guest_veth_if="awggv-h", guest_zone4=zone4, guest_zone_net4=net4)
        pool = []
        for pair in str(st.get("netmap") or "").split():   # «подсеть=блок»: устройства основы — адресами блока
            try:
                pool.append(str(ipaddress.ip_network(pair.partition("=")[2], strict=False)))
            except ValueError:
                continue
        if pool:
            out["guest_pool4"] = pool
        try:
            rf_hosts = list(ipaddress.ip_network(str(st.get("zone_rf_cidr") or "169.254.77.4/30"), strict=False).hosts())
            if len(rf_hosts) >= 2:
                out.update(guest_rf_if="awggr-h", guest_rf_zone4=str(rf_hosts[1]))
        except ValueError:
            pass
    if phase == "serving":
        try:
            out["guest_webhook_port"] = int(st.get("webhook_port") or 0)
        except (TypeError, ValueError):
            out["guest_webhook_port"] = 0
        out["tg_pool4"] = tg_pool()
    if phase == "relay":
        to = str(st.get("relay_to") or "")
        if to and ":" in to and port:
            out.update(relay_to=to, relay_udp_port=port, relay_udp_ports=ports)
    return out


def tg_pool() -> list[str]:
    """Пул адресов Telegram для порта вебхука: файл бота резерва
    (`reserve/tg_pool.json` в каталоге данных) поверх ядра; негодные
    строки — прочь."""
    from awgbot.util import jsonfile
    pool = list(pkg.DEFAULT_TG_POOL)
    learned = jsonfile.read_dict(Path(config.DATA_DIR) / "reserve" / "tg_pool.json").get("pool")
    pool.extend(str(item) for item in (learned if isinstance(learned, list) else ()))
    out: list[str] = []
    for item in pool:
        try:
            n = str(ipaddress.ip_network(item, strict=False))
        except ValueError:
            continue
        if n not in out:
            out.append(n)
    # выученный анонс бывает шире сети ядра или прежней выученной — набор без пересечений
    return pkg.noverlap(out)


PAIR_IF = "awgpair"


def pair_link() -> dict:
    """Линк пары серверов (резерв) — из его конфига, без БД: интерфейс, адрес
    второй стороны в /30 (AllowedIPs пира), порт канала пары из настроек.
    Конфига нет — полей нет; не прочитан — `GuardError`. В линки слотов он не
    входит: у него нет `Table = off`."""
    text = _open_conf(PAIR_IF)
    if text is None:
        return {}
    m = re.search(r"(?m)^\s*AllowedIPs\s*=\s*([0-9.]+)", text)
    if not m:
        return {}
    try:
        peer = str(ipaddress.ip_address(m.group(1)))
    except ValueError:
        return {}
    port = int(settings.get_int("reserve.pair_channel_port", 8788) or 8788)
    return {"pair_if": PAIR_IF, "pair_peer4": peer, "pair_port": port}


def rfpeer() -> dict:
    """РФ-доступ через второй сервер — из файла согласия бота (`reserve/rfpeer.json`,
    без БД) и адресов линка пары: `offer` — я даю шлюзы (адрес второй стороны),
    `slot` — у меня стоит слот «шлюзы второго» (свой адрес). Нет файла — полей нет."""
    from awgbot.infra import hostfiles
    from awgbot.infra.routing import rfpeer as rfp
    st = rfp.read()
    if not st:
        return {}
    try:
        conf = rfp.pair_conf(strict=True)
    except OSError as e:
        raise pkg.GuardError(f"конфиг {PAIR_IF} не прочитан ({e.strerror or e})") from None
    except hostfiles.HostFilesRefused as e:
        raise pkg.GuardError(str(e)) from None
    out: dict = {}
    if st.get("offer") and conf.get("peer4"):
        out["rfp_offer4"] = str(conf["peer4"])
    if st.get("slot") and conf.get("self4"):
        out["rfp_self4"] = str(conf["self4"])
    return out


_ADDR_CIDR = re.compile(r"([0-9.]+/\d+)")


def quarantine_pairs(names: list[str]) -> list[tuple[str, str, str]]:
    """(линк, адрес ВПС, адрес шлюза) линков сопряжения — по Address стороны
    ВПС в /30 (шлюз — следующий адрес): канал открыт только этой паре."""
    out = []
    heads = pkg.conf_heads() if names else {}
    for name in names:
        head = heads.get(name)
        if head is None or not head.addrs:
            continue
        try:
            iface = ipaddress.ip_interface(head.addrs[0].split(",")[0].strip())
        except ValueError:
            continue
        if iface.version != 4:
            continue
        out.append((name, str(iface.ip), str(iface.ip + 1)))
    return out


def quarantine_ifaces(links: list[str]) -> list[str]:
    """Линки сопряжения — по штампу в их конфиге (routing-link-setup.sh
    --join-stage), без БД: смена ключей после кода пишет обычный конфиг, и
    карантин снят по построению."""
    heads = pkg.conf_heads() if links else {}
    return [name for name in links if name in heads and heads[name].joining]


def _lan_space() -> str:
    """Служебное пространство адресов в туннеле локальных сетей шлюзов: в него
    из туннеля — только устройствам админа. Из conf, без БД."""
    from awgbot.util import lanspace
    return str(lanspace.space())


def _admin_dns_addr() -> str:
    """Адрес резолвера админа, если он поставлен: его :53 — только устройствам
    админа (имена SMB локальных сетей шлюзов прочие пользователи видеть не должны)."""
    from awgbot.infra import admindns
    return admindns.addr() if admindns.installed() else ""


def _peer_link_ifs(links: list[str], transit) -> list[str]:
    """Линки, между которыми открыт форвардинг линк ↔ линк: линки слотов с
    VPN-транзитом (связь подсетей — его часть), которые есть на хосте, — только
    при двух и больше. Без наборов подсетей: что едет, ограничивает AllowedIPs
    на стороне шлюза."""
    want = [str(t) for t in (transit or ()) if str(t) in links]
    out = list(dict.fromkeys(want))
    return out if len(out) >= 2 else []


_IFNAME_RE = re.compile(r"[A-Za-z0-9_.-]{1,15}")


def wan_ifaces() -> list[str]:
    """Внешние интерфейсы хоста — устройства маршрутов по умолчанию основной
    таблицы (`route.default_devs` у службы хоста), кроме awg-интерфейсов и
    линков. В них частным адресам из туннеля не место (render: «частное — не
    в WAN»). Маршрутов нет (сеть не поднята) или программа их не прочитала —
    пусто, правила нет, как и при своём запуске `ip`. Служба хоста не ответила
    вовсе — отказ сборки: таблица, молча собранная без внешних интерфейсов,
    заменила бы принятую, вернись служба к постановке. Гость её не спрашивает."""
    if config.GUEST:
        return []
    from awgbot.infra import coreclient, corewords
    from awgbot.proto.errors import RemoteError
    try:
        found = [str(d) for d in coreclient.route().default_devs()]
    except RemoteError as e:
        if e.name in ("unavailable", "timeout", "busy", "denied") and not e.data.get("cmd"):
            raise pkg.GuardError(corewords.refusal("внешние интерфейсы хоста", e)) from None
        pkg.log.warning("файервол: маршруты по умолчанию не прочитаны (%s %r) — внешних интерфейсов нет", e.name, e.data)
        return []
    skip = set(pkg._nat_exclude_ifs())
    return [d for d in dict.fromkeys(found) if d not in skip and _IFNAME_RE.fullmatch(d)]


def _tunnel_ifs() -> list[str]:
    from awgbot.infra.awg import gated_ifaces
    return [i for i in gated_ifaces() if i]


def link_ifaces() -> list[str]:
    """Линки до шлюзов: интерфейс из конфига плюс
    все конфиги в каталоге awg с `Table = off` — так выглядит только линк,
    у интерфейсов AWG сервера таблицу ведёт awg-quick. Без БД: этот модуль
    зовётся и из CLI `awg-bot firewall`, где бота нет."""
    out: list[str] = []
    if config.ROUTING_GW_INTERFACE:
        out.append(config.ROUTING_GW_INTERFACE)
    for name, head in pkg.conf_heads().items():
        if head.table_off and name not in out:
            out.append(name)
    return out


def link_peer_addrs() -> list[str]:
    """Адреса шлюзов в /30 линков — из конфигов линков, без БД и без exec.

    Адрес ВПС в конфиге есть всегда (`Address = …/30`), а второй хост /30
    вычисляется однозначно: адресов там ровно два. Конфиг, а не ядро, потому
    что таблицу собирает и CLI, и делает это до подъёма интерфейсов —
    fail-closed с загрузки важнее свежести.
    """
    out: list[str] = []
    links = pkg.link_ifaces()
    heads = pkg.conf_heads() if links else {}
    for name in links:
        head = heads.get(name)
        if head is None:
            continue
        m = next((m for m in (_ADDR_CIDR.match(a) for a in head.addrs) if m), None)
        if not m:
            continue
        try:
            iface = ipaddress.ip_interface(m.group(1))
        except ValueError:
            continue
        if iface.network.prefixlen != 30:
            continue
        for host in iface.network.hosts():
            if host != iface.ip and str(host) not in out:
                out.append(str(host))
    return out


def link_channel_port() -> int:
    """Порт канала; 0 — канала нет вовсе (ни одного линка)."""
    if not pkg.link_ifaces():
        return 0
    from awgbot.util import gwlink
    return gwlink.channel_port()


def _nat_exclude_ifs() -> list[str]:
    """Интерфейсы, в которые трафик пользователей уходит БЕЗ маскарада: интерфейсы
    AWG сервера (пир → пир), линки до шлюзов (шлюз маскарадит сам и должен видеть
    настоящий адрес пользователя для исключений). Наружу (WAN) — всё остальное."""
    out = list(pkg._tunnel_ifs())
    for name in pkg.link_ifaces():
        if name not in out:
            out.append(name)
    return out


def _is_v4(a) -> bool:
    try:
        return ipaddress.ip_address(str(a)).version == 4
    except ValueError:
        return False

