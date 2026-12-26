"""ctx.py — общее исполнителей модуля gw.sshaccess: файл `firewall.env`, порт как факт, владелец конфига sshd с
памятью, цепочки таблицы последнего обхода, разрешение имён списка с удержанием прежних адресов, подсети туннеля, хост
сервера, перевыставление. Подсети туннеля, хост сервера и обвязку (`Around`) такт берёт из обхода `gw.host`
(`around_of`), вне такта они читаются живьём (`Ctx.around`).

Такт монитора и действия из чата и терминала идут в разных потоках — всё, что пишет файл или таблицу, идёт под
одним замком модуля (`lock`); факт порта такт снимает под ним же: снятый до замка факт при смене порта из чата в
тот же момент вернул бы порт назад.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from typing import Callable, Sequence

from awgbot.agent.gw.host import api as gwhost_api
from awgbot.agent.gw.host.model import Link, LinkPeer, Plumbing, Probe, Reasserted, ReassertWhy, Table
from awgbot.agent.gw.sshaccess import nets
from awgbot.agent.gw.sshaccess._host import Host
from awgbot.agent.gw.sshaccess.model import OWNER_CACHE_S, PlumbingKind
from awgbot.agent.gw.sshaccess.names import Remembered
from awgbot.agent.gw.sshaccess.store import Store
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.host import HostRefused, api_error
from awgbot.agent.sshaccess.model import OwnerKind
from awgbot.core.fw.model import GwLocal
from awgbot.core.host.model import SshdOwner
from awgbot.proto.errors import ApiError, HostCode, HostRefusal
from awgbot.proto.types import IfAddr4, Net4

log = logging.getLogger("awgbot.agent.gw.sshaccess")

DEFAULT_PORT = 22                                # порт таблицы, пока в файле его нет


def owner_kind(kind: str) -> OwnerKind:
    """Владелец конфига словом договора: пусто у службы хоста — «никто»."""
    return "omv" if kind == "omv" else "generator" if kind == "generator" else "none"


def table_port(local: GwLocal) -> int:
    """Порт, который держит таблица обвязки, — записанный в файле (его рендерит скрипт обвязки)."""
    return int(local.ssh_port) if local.ssh_port else DEFAULT_PORT


_TOLD: set[str] = set()                 # записи IPv6 списка, о которых журнал уже сказал (за процесс)


def allow_of(local: GwLocal) -> list[str]:
    """Список входа из `firewall.env`. Записи IPv6 (вписанные руками) в список не входят: по IPv6 к SSH не пускается
    никто, и ближайшая запись списка их не сохраняет; строка журнала — одна на запись."""
    out: list[str] = []
    for e in local.ssh_allow or ():
        if nets.is_literal(str(e)) and not nets.v4([str(e)]):
            if str(e) not in _TOLD:
                _TOLD.add(str(e))
                log.warning("шлюз: запись IPv6 в списке входа не принимается и отброшена: %s", e)
            continue
        out.append(str(e))
    return out


def held_port(listening: Sequence[int], local: GwLocal) -> int:
    """Порт sshd, который держит таблица: sshd на нескольких портах — тот, что уже в файле, иначе меньший
    (порядок слушателей не договор, прыгать между тактами нельзя). `listening` непуст."""
    cur = local.ssh_port
    if cur is not None and int(cur) in listening:
        return int(cur)
    return min(int(p) for p in listening)


@dataclass(frozen=True)
class Resolution:
    """Список входа адресами: `v4` — записи и адреса IPv4 имён (с удержанными); `bad` — имена, что не
    разрешились; `held` — прежние адреса, которыми они стоят (из `firewall.env`); `fresh` — адреса имён, если
    разрешились все (иначе `None`: запомнить в файле нечего)."""
    v4: list[str]
    bad: list[str]
    held: list[str]
    fresh: list[str] | None


@dataclass
class Ctx:
    host: Host
    gwhost: gwhost_api.Api
    store: Store
    events: Emitter
    names: Remembered
    monotonic: Callable[[], float]
    lock: threading.RLock = field(default_factory=threading.RLock)
    owner_memo: tuple[float, SshdOwner, int] | None = None
    last_reassert: float = float("-inf")
    plumbing: PlumbingKind | None = None               # вид обвязки по таблице последнего обхода; `None` — не узнать

    # ── владелец конфига sshd ────────────────────────────────────────────────
    def owner_static(self) -> tuple[SshdOwner | None, int]:
        """(владелец, правил файервола OMV) с памятью на `OWNER_CACHE_S`: меняются руками и редко. Не узнать —
        `None` и в память не кладётся: следующий экран спросит снова, а смена порта читает владельца живьём."""
        memo = self.owner_memo
        now = self.monotonic()
        if memo is not None and now - memo[0] < OWNER_CACHE_S:
            return memo[1], memo[2]
        try:
            owner = self.host.owner()
            rules = self.host.omv_rules() if owner.kind == "omv" else 0
        except HostRefused as e:
            log.warning("шлюз: владелец конфига sshd не прочитан: %s", e)
            return None, 0
        self.owner_memo = (now, owner, rules)
        return owner, rules

    def owner_forget(self) -> None:
        self.owner_memo = None

    # ── таблица последнего обхода ────────────────────────────────────────────
    def seen_table(self, table: Table | None) -> None:
        """Таблица, которую снял такт монитора, — вид обвязки для экрана и включения фильтра. Не прочиталась —
        «не узнать», а не «старого образца»; прочиталась и её нет — «обвязки нет», а не «старого образца»."""
        if table is None:
            self.plumbing = None
        elif not table.present:
            self.plumbing = "none"
        else:
            self.plumbing = "new" if "ssh_in" in table.chains else "old"

    def plumbing_kind(self) -> PlumbingKind:
        """Вид обвязки по таблице последнего обхода (`PlumbingKind`). Таблицу последний такт не прочитал (или такта ещё
        не было: первый такт после загрузки ждёт обвязку, а включение фильтра приходит и раньше) — одно живое чтение
        таблицы (`gw.host.table()`, без обхода); прочитана — запоминается до следующего такта, в том числе «таблицы
        нет» (следующий показ к хосту не идёт). Не прочиталась и живьём — отказ общей формы службы хоста с операцией
        `fw.gw_table`: «не узнать» не становится ни «старого образца», ни «обвязки нет»."""
        if self.plumbing is None:
            self._table_live()
        if self.plumbing is None:
            raise api_error(HostRefusal(op="fw.gw_table", code="unavailable"))
        return self.plumbing

    def _table_live(self) -> None:
        try:
            table = self.gwhost.table()
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: таблица обвязки живьём не прочитана: %s", e)
            return
        self.seen_table(table)

    # ── имена списка ─────────────────────────────────────────────────────────
    def resolve(self, allow: Sequence[str], local: GwLocal) -> Resolution:
        """Записи и адреса имён. DNS молчит — держим прежний адрес: из памяти ответов, а после перезапуска агента —
        из `SSH_ALLOW_RESOLVED` файла (не пусто: список из одних имён не должен открыть или закрыть вход)."""
        literal: list[str] = []
        resolved: list[str] = []
        bad: list[str] = []
        for e in allow:
            if nets.is_literal(e) and not nets.v4([e]):
                continue                             # IPv6 к SSH не пускается никто
            if nets.is_literal(e):
                literal.append(nets.bare(e))
                continue
            # только A: ответ AAAA не адрес входа
            got = nets.v4(a for a in self.names.resolve(e) if nets.is_literal(a))
            if got:
                resolved += [a for a in got if a not in resolved]
            else:
                bad.append(e)
        held: list[str] = []
        if bad:
            prev = nets.v4(str(x) for x in (local.ssh_allow_resolved or ()))
            held = [p for p in prev if p not in resolved and not nets.overlaps(p, literal)]
        addrs = literal + [a for a in resolved + held if a not in literal]
        fresh = None if bad else [a for a in resolved if a not in literal and not nets.overlaps(a, literal)]
        return Resolution(v4=nets.v4(addrs), bad=bad, held=held, fresh=fresh)

    # ── туннель и сервер ─────────────────────────────────────────────────────
    def tunnel_nets(self) -> list[str] | None:
        """Подсети туннеля шлюза живьём: подсеть пользователей сервера (юнит обвязки) и /30 линка. Не узнать — `None`
        (туннельные записи тогда не пересчитываются)."""
        try:
            env = self.gwhost.env()
            link = self.gwhost.link()
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: строки юнита обвязки не прочитаны: %s", e)
            return None
        return tunnel_known(env.client_subnet, link)

    def server_host(self) -> str:
        """Хост сервера снаружи живьём: адрес второй стороны линка в ядре, запас — хост `Endpoint` стоящего конфига
        линка по последнему обходу (`gw.host.plumbing().link_host`: несекретное поле, конфиг с ключами ради хоста не
        читается). Адрес или имя; пусто — не узнать (обход конфиг не прочитал) или конфига, строки `Endpoint` нет."""
        try:
            peer = self.gwhost.link_peer()
        except (HostRefused, ApiError):
            peer = None                                    # пир не узнать — запас: Endpoint конфига линка
        if peer is not None and peer.addr:
            return str(peer.addr)
        try:
            host = self.gwhost.plumbing().link_host
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: адрес сервера не прочитан: %s", e)
            return ""
        return server_of(None, host)

    def around(self) -> Around:
        """Факты вокруг модуля для наборов — живьём (включение и выключение фильтра, правка списка вне такта)."""
        tunnel = self.tunnel_nets()
        server = self.server_host()
        try:
            plumbing: Plumbing | None = self.gwhost.plumbing()
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: обвязка не прочитана: %s", e)
            plumbing = None
        return Around(tunnel=tunnel, server=server, plumbing=plumbing)

    def server4(self, host: str) -> list[str] | None:
        """Адреса IPv4 сервера для набора `server4`; хост не узнать или имя не разрешилось — `None` (набор не
        трогается: молчащий DNS закрыл бы серверу вход снаружи)."""
        if not host:
            return None
        if nets.is_literal(host):
            return nets.v4([host])
        return nets.v4(self.names.resolve(host.lower())) or None

    # ── перевыставление обвязки ──────────────────────────────────────────────
    def reassert(self, why: ReassertWhy, *, throttled: bool = False) -> Reasserted:
        """Перевыставить обвязку (`gw.host.reassert`); занято — отказ `busy` как есть (ничего не тронуто)."""
        got = self.gwhost.reassert(why, throttled)
        if not throttled:
            self.last_reassert = self.monotonic()
        return got


@dataclass(frozen=True)
class Around:
    """Что наборам с динамикой нужно знать вне файла модуля: подсети туннеля (`None` — не узнать), хост сервера
    (пусто — не узнать), обвязка — подсети локальной сети (`None` — не прочитана)."""
    tunnel: list[str] | None
    server: str
    plumbing: Plumbing | None


def tunnel_of(client_subnet: Net4 | None, addr: IfAddr4 | None) -> list[str] | None:
    """Подсеть пользователей сервера и /30 линка; ни той, ни другой — `None`."""
    out: list[str] = []
    if client_subnet:
        out.append(str(client_subnet))
    link = nets.net_of(str(addr)) if addr else None
    if link and link not in out:
        out.append(link)
    return out or None


def tunnel_known(client_subnet: Net4 | None, link: Link) -> list[str] | None:
    """`tunnel_of` по линку обхода: линк (`handshake == "unknown"`) или его адрес (`addr_unread`) не прочитан —
    `None`, «не узнать», а не «/30 линка нет»: иначе набор туннеля потерял бы адреса /30 до следующего обхода."""
    if link.handshake == "unknown" or link.addr_unread:
        log.warning("шлюз: адрес линка обходом не прочитан")
        return None
    return tunnel_of(client_subnet, link.addr)


def server_of(peer: LinkPeer | None, link_host: str | None) -> str:
    """Адрес второй стороны линка, запас — хост `Endpoint` конфига линка; конфиг обход не прочитал — пусто."""
    if peer is not None and peer.addr:
        return str(peer.addr)
    if link_host is None:
        log.warning("шлюз: адрес сервера не прочитан: конфиг линка последний обход не прочитал")
        return ""
    return str(link_host)


def around_of(probe: Probe) -> Around:
    """Факты вокруг модуля для наборов — из обхода такта: строки юнита, линк, его пир и обвязка того же обхода, без
    своих чтений. Строки юнита или адрес линка обход не прочитал — подсети туннеля «не узнать» (набор не трогается),
    а не «нет»: без /30 линка набор потерял бы его адреса до следующего такта."""
    env = probe.env
    if env is None:
        log.warning("шлюз: строки юнита обвязки обходом такта не прочитаны")
        tunnel = None
    else:
        tunnel = tunnel_known(env.client_subnet, probe.link)
    return Around(tunnel=tunnel, server=server_of(probe.peer, probe.plumbing.link_host), plumbing=probe.plumbing)


def reassert_refusal(got: Reasserted) -> ApiError:
    """Перевыставление обвязки не прошло — отказ общей формы службы хоста (операция `link.gw_reassert`): причина —
    код обвязки, текст системы — отдельно."""
    code: HostCode = "timeout" if got.state == "timeout" else "failed"
    return api_error(HostRefusal(op="link.gw_reassert", code=code, why=got.why, detail=got.detail))


__all__ = ["Around", "Ctx", "DEFAULT_PORT", "Resolution", "allow_of", "around_of", "held_port", "owner_kind",
           "reassert_refusal", "server_of", "table_port", "tunnel_known", "tunnel_of"]
