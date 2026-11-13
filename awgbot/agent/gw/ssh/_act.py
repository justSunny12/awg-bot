"""_act.py — SSH-доступ шлюза: действия — порт, адреса снаружи, фильтр, наборы с динамикой.

Отказ — `failed{why}` (коды — `agent/gw/model.py`): слова к ним у прежней обёртки
(`domain/gwssh.py`) и у бота. Рестарт юнита обвязки — только через перевыставление
под замком применения без ожидания: отказ — словами, смена порта и включение
фильтра возвращают файл к прежнему значению; таймаут включения фильтра файл не
откатывает.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from awgbot.agent.gw._kit import log
from awgbot.agent.gw.model import (BAD_PORT, BUSY, EMPTY, FOREIGN_OWNER, GUARD, IPV6, NOT_ADDRESS, OLD_PLUMBING,
                                   REASSERT, SAME, SSHD, SSHD_DOWN, TIMEOUT)
from awgbot.agent.gw.ssh import _read
from awgbot.agent.gw.ssh._ports import Rec
from awgbot.agent.gw.ssh.keys import _SSH_PORT_SEEN_KEY, LOCK
from awgbot.proto.errors import ApiError

if TYPE_CHECKING:
    from awgbot.agent.gw.ssh.ops import Ssh


def port_change(s: "Ssh", port: int) -> int:
    """Перевести таблицу и sshd на порт; владелец конфига — бот. Порядок как
    на ВПС: сначала таблица (реассерт), потом sshd — к рестарту порт уже
    открыт из туннеля и локальной сети. Возвращает прежний порт."""
    g, sshd = s.p.guard, s.p.sshd
    port = int(port)
    if not sshd.valid_port(port):
        raise ApiError("failed", {"why": BAD_PORT})
    with LOCK:
        old, _ = _read.port_fact(s)
        try:
            owner = sshd.owner()                          # живьём, не из кэша
        except sshd.Error as e:                           # не узнать владельца — не менять
            raise ApiError("failed", {"why": SSHD, "detail": str(e)}) from None
        _read.invalidate_static(s)
        if owner:
            raise ApiError("failed", {"why": FOREIGN_OWNER, "kind": owner.kind, "where": owner.where,
                                      "port": owner.port, "detail": owner.detail, "files": list(owner.files),
                                      "listening": old})
        if old is None:
            raise ApiError("failed", {"why": SSHD_DOWN})
        if port == old:
            raise ApiError("failed", {"why": SAME, "port": port})
        busy = _read.port_busy(s, port)
        if busy:
            raise ApiError("failed", {"why": BUSY, "port": port, "by": busy})
        g.write_env(SSH_PORT=str(port))
        ok, err = s.p.hooks.reassert_guarded("порт SSH")
        if not ok:
            g.write_env(SSH_PORT=str(old))
            raise ApiError("failed", {"why": REASSERT, "detail": err})
        try:
            for line in sshd.set_port(port):
                log.info("sshd: %s", line)
        except sshd.Error as e:
            g.write_env(SSH_PORT=str(old))
            s.p.hooks.reassert_guarded("откат порта SSH")
            raise ApiError("failed", {"why": SSHD, "detail": str(e)}) from None
        s.p.db.set_state(_SSH_PORT_SEEN_KEY, str(port))
        return old


def allow_add(s: "Ssh", raw: str) -> list[str]:
    """Добавить адреса снаружи: IP, подсеть или имя, через пробел/запятую.
    Только IPv4 — таблица v4, за локальным роутером v6-проброса нет.
    Пересечения (адрес внутри подсети, подсеть поверх адресов) — nft не
    примет набор, и после ребута обвязки не будет — схлопываются: в списке
    остаётся покрывающая подсеть, вызывающий видит, что объединено."""
    entries: list[str] = []
    for tok in str(raw).replace(",", " ").split():
        try:
            kind, norm = s.p.nft.classify(tok)
        except ValueError:
            raise ApiError("failed", {"why": NOT_ADDRESS, "token": tok}) from None
        if kind == "6":
            raise ApiError("failed", {"why": IPV6, "token": tok})
        norm = _read.no32(norm)
        if norm not in entries:
            entries.append(norm)
    if not entries:
        raise ApiError("failed", {"why": EMPTY})
    with LOCK:
        cur = _read.allow_split(s.p.guard.read_env())
        cur += [e for e in entries if e not in cur]
        cur = _read.merge_nets(s, cur)
        s.p.guard.write_env(SSH_ALLOW=" ".join(cur))
        sync_sets(s)
    return cur


def allow_remove(s: "Ssh", entry: str) -> list[str]:
    with LOCK:
        cur = [v for v in _read.allow_split(s.p.guard.read_env()) if v != entry]
        s.p.guard.write_env(SSH_ALLOW=" ".join(cur))
        sync_sets(s)
    return cur


def filter_on(s: "Ssh") -> None:
    """Переход на ssh_in рендерит скрипт — включение через реассерт. На
    обвязке старого образца включать нечего: цепочки нет."""
    g = s.p.guard
    with LOCK:
        try:
            info = g.table_info()
        except g.Error as e:
            raise ApiError("failed", {"why": GUARD, "detail": str(e)}) from None
        if not info or "ssh_in" not in info["chains"]:
            raise ApiError("failed", {"why": OLD_PLUMBING})
        g.write_env(SSH_FILTER="1")
        asserted = s.p.hooks.reassert_guarded("фильтр SSH снаружи")
        ok, err = asserted
        if not ok and g.is_timeout(asserted):
            # юнит ещё работает и, скорее всего, поставит таблицу уже с
            # фильтром: откат файла оставил бы «фильтр выключен» в файле
            # при включённом в таблице
            raise ApiError("failed", {"why": TIMEOUT, "on": True})
        if not ok:
            g.write_env(SSH_FILTER="0")
            raise ApiError("failed", {"why": REASSERT, "detail": err})
        sync_sets(s)


def filter_off(s: "Ssh") -> None:
    g = s.p.guard
    with LOCK:
        g.write_env(SSH_FILTER="0")
        asserted = s.p.hooks.reassert_guarded("фильтр SSH снаружи выключен")
        ok, err = asserted
        if not ok and not g.is_timeout(asserted):
            # отказ (замок, activating, nft): таблица фильтрует по-прежнему —
            # файл возвращаем, иначе тумблер показал бы «выключен» при
            # включённом в таблице; по таймауту юнит доработает с файлом
            g.write_env(SSH_FILTER="1")
            raise ApiError("failed", {"why": REASSERT, "detail": err})
        if not ok:
            raise ApiError("failed", {"why": TIMEOUT, "on": False})


def sync_sets(s: "Ssh", info: Rec | None = None) -> Rec:
    """Наборы с динамикой: ssh_allow4 (IP + резолв имён), server4 (хост
    сервера), lan4 (подсети локального интерфейса). Резолв имён меняется —
    запомнить в firewall.env для следующей загрузки (скрипт кладёт
    SSH_ALLOW_RESOLVED в набор до первого тика); DNS молчит — файл не
    трогать, в наборе — прошлый адрес. Возвращает {'allow', 'server',
    'lan': bool, 'unresolved': [...]}."""
    g, nft = s.p.guard, s.p.nft
    env = g.read_env()
    allow = _read.allow_split(env)
    v4, bad, _held = _read.resolve(s, allow, env)
    literal = [a for a in allow if a[0].isdigit()]
    out: Rec = {"allow": False, "server": False, "lan": False, "unresolved": bad}
    if info is None:
        try:
            info = g.table_info()
        except g.Error:
            info = None
    if not bad:
        # только когда все имена ответили: иначе затёрли бы прошлый адрес
        resolved = [x for x in v4 if x not in literal and not g.overlaps(x, literal)]
        if " ".join(resolved) != env.get("SSH_ALLOW_RESOLVED", ""):
            g.write_env(SSH_ALLOW_RESOLVED=" ".join(resolved))
    try:
        out["allow"] = g.set_sync("ssh_allow4", set(v4), info)
        host = g.server_host()
        server_ips: set[str] = set()
        if host:
            try:
                kind, norm = nft.classify(host)
            except ValueError:
                kind, norm = "", ""
            if kind == "4":
                server_ips = {_read.no32(norm)}
            elif kind == "host":
                server_ips = {_read.no32(x) for x in nft.resolve_allow([norm])[0]}
        out["server"] = g.set_sync("server4", server_ips, info)
        lan = g.lan_nets()
        if lan:                                   # не определить — набор скрипта не трогаем
            out["lan"] = g.set_sync("lan4", set(lan), info)
    except g.Error as e:
        log.warning("gateway: наборы SSH не приведены: %s", e)
    return out
