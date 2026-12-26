"""linkback.py — журнал постановки конфига линка с сервера и возврат, который доводит такт.

Канал к серверу идёт по этому же линку: не поднявшийся конфиг сервер уже не поправит. Транзакция env + link возвращает
прежнее сама, пока жив агент и отвечает служба хоста; агент, перезапущенный посреди пробы, неизвестный исход и прежний
конфиг, не вернувшийся в откате, оставляют журнал — прежний конфиг линка и прежние строки юнита (второй рубеж сверяет
конфиг с окружением юнита, порознь они не встанут). Журнал несёт ключи линка — секрет, живёт до известного исхода.
"""
from __future__ import annotations

import dataclasses
import logging
from typing import Callable, Final, Sequence

from awgbot.agent.gw.host import lock as lk
from awgbot.agent.gw.host._host import Ifaces, Rig
from awgbot.agent.gw.host.lock import Reasserter
from awgbot.agent.gw.host.model import LINK_PROBE_S, ApplyBack
from awgbot.agent.gw.host.probe import Prober, reads
from awgbot.agent.gw.host.store import LinkJournal, Store, WriteFailed
from awgbot.agent.gw.host.txn import envmap
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import prints, wgconf
from awgbot.agent.wire.gwchan.doc import LINK_CONTRACT, EnvKey, EnvPut
from awgbot.core.link.model import Conf, GwEnv, GwEnvPut
from awgbot.proto.types import Net4

log = logging.getLogger("awgbot.gateway")

LINK_LOST: Final = frozenset({"link_restore", "unit_link_restore"})     # откат не вернул прежний конфиг линка

Rollback = Callable[[GwEnvPut | None, Conf | None, tuple[Net4, ...]], ApplyBack]


def stamped(conf: Conf) -> Conf:
    """Конфиг со штампом контракта линка: второй рубеж скрипта принимает только его (прежний мог стоять без)."""
    return conf if conf.stamp else dataclasses.replace(conf, stamp=LINK_CONTRACT)


def conf_print(text: str) -> str | None:
    """Отпечаток раздела `link` конфига, каким его ставит транзакция (со штампом, строками службы хоста), — тем
    же правилом, что обход считает по прочитанному с хоста: иначе отпечаток дребезжал бы между транзакцией и тактом.
    Не разбирается — `None`."""
    try:
        return prints.link_print(wgconf.from_lines(stamped(wgconf.to_lines(text, "link"))))
    except wgconf.WgConfError:
        return None


def _priv(text: str) -> str:
    try:
        return str(wgconf.parse(text).get("Interface", "PrivateKey") or "")
    except wgconf.WgConfError:
        return ""


def env_before(now: GwEnv, put: EnvPut, keys: Sequence[EnvKey]) -> GwEnvPut | None:
    """Прежние строки юнита той же правкой, какой их вернёт откат; не менялись или правка не по форме (транзакция
    откажет до записи) — `None`."""
    if not keys:
        return None
    try:
        patch, drop = envmap.patch_of(put, tuple(keys))
    except ValueError:
        return None
    named = [f.name for f in dataclasses.fields(patch) if getattr(patch, f.name) is not None] + list(drop)
    prev = {n: getattr(now, n) for n in named}
    return GwEnvPut(changed=True, prev=GwEnv(**{n: v for n, v in prev.items() if v is not None}),
                    dropped=tuple(n for n in named if prev[n] is None))      # type: ignore[misc]


class LinkBack:
    def __init__(self, *, rig: Rig, ifaces: Ifaces, store: Store, reasserter: Reasserter, prober: Prober, clock: Clock,
                 monotonic: Callable[[], float]) -> None:
        self._rig: Final = rig
        self._ifaces: Final = ifaces
        self._store: Final = store
        self._rs: Final = reasserter
        self._prober: Final = prober
        self._clock: Final = clock
        self._monotonic: Final = monotonic
        self._dead: tuple[str, float] | None = None      # журнал и первый «линк мёртв» этого процесса

    def keep(self, prev: Conf | None, now: GwEnv, put: EnvPut, keys: Sequence[EnvKey]) -> None:
        """Журнал — до первой записи на хосте; не прошёл в базу — `WriteFailed`. Прежнего конфига нет или он не
        прочитан — возвращать нечего."""
        if prev is not None:
            self._store.link_journal_put(LinkJournal(prev=wgconf.from_lines(stamped(prev)),
                                                     env=env_before(now, put, keys), at=str(self._clock.moment())))

    def settled(self) -> None:
        """Исход известен: журнал не нужен. Не стёрся — такт сотрёт по живому рукопожатию."""
        self._dead = None
        if self._store.link_journal() is None:
            return
        try:
            self._store.link_journal_drop()
        except WriteFailed as e:
            log.warning("gateway: журнал постановки конфига линка не стёрт: %s", e)

    def recover(self, rollback: Rollback, nets: Callable[[], tuple[Net4, ...]],
                printed: Callable[[str | None], None]) -> bool:
        """Линк жив или стоят уже другие ключи (новая команда подключения, смена ключей) — журнал прочь; мёртв дольше
        срока пробы — прежние строки юнита и прежний конфиг линка назад; не встали — следующим тактом. Идёт другое
        применение или обвязка запускается — ждать. Ответ — вернул ли этот вызов."""
        if self._store.link_journal() is None or not self._rs.lock.acquire(blocking=False):
            return False
        try:
            j = self._store.link_journal()
            if j is None or self._rs.settled(0) in lk.HOLD:
                return False
            # «жив» — порогом монитора: рукопожатие живого линка обновляется раз в пару минут
            hs, _age = reads.handshake(self._ifaces, reads.link_if(reads.env(self._rig)), self._clock,
                                       self._prober.max_age())
            if hs == "unknown":
                return False
            if hs == "fresh" or not self._ours(j.prev):
                self.settled()
                return False
            now = self._monotonic()
            if self._dead is None or self._dead[0] != j.at:
                self._dead = (j.at, now)                    # срок — с первого «мёртв» этого процесса: после
            if now - self._dead[1] <= LINK_PROBE_S:         # перезагрузки линку тоже нужно время подняться
                return False
            log.warning("gateway: линк на конфиге с сервера не поднялся, а его постановка осталась без исхода — "
                        "возвращаю прежний")
            back = rollback(j.env, stamped(wgconf.to_lines(j.prev, "link")), nets())
            lost = back in LINK_LOST
            printed(None if lost else conf_print(j.prev))
            if lost:
                return False
            self.settled()
            return True
        except (HostRefused, wgconf.WgConfError) as e:
            log.warning("gateway: возврат прежнего конфига линка отложен: %s", e)
            return False
        finally:
            self._rs.lock.release()

    def _ours(self, prev: str) -> bool:
        """Стоящий конфиг — с тем же закрытым ключом, что прежний: документ ключей не меняет, и другой ключ — линк
        поставлен заново. Конфига нет — тоже наш: постановка сняла прежний и не довела новый."""
        now = self._rig.gw_link_get("link")
        if now is None:
            return True
        return bool(_priv(prev)) and _priv(wgconf.from_lines(now)) == _priv(prev)


__all__ = ["LINK_LOST", "LinkBack", "conf_print", "env_before", "stamped"]
