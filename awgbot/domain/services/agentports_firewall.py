"""
agentports_firewall.py — порты модуля файервола агента над прежним слоем.

Служба хоста — её клиент (`infra.coreclient`): отказ уходит модулю исключением
порта с видом отказа, причиной и её словами (команда и хвост вывода). Факты
для сборки таблицы — прежние источники пакета `infra.nftguard` (их имена
подменяют тесты — подмены доходят и до модуля). Настройки файервола пишутся
под отметкой «своя правка»: наблюдатель настроек планировщика вторую
постановку за модулем не делает. Имена списка входа разрешает прежний резолв
пакета — с его кэшем процесса.

Отказ службы хоста модуль отдаёт кодом с её операцией (`op`); прежний слой
говорит о нём словами «что не вышло: почему» (`guard_error`, слова — одни на
весь файервол). Постановка, снявшая идущую пробу не подтверждением, оставляет
строку в журнале — как прежде, у того, кто ставил. Что отвечала служба хоста
внутри вызова модуля, порт записывает (`watch`): прежний слой по этому пишет
свои строки журнала.

Гостевой экземпляр файерволом хоста не управляет: его сборка модуль не собирает.
"""
from __future__ import annotations

import contextlib
import contextvars
from typing import Callable, ContextManager, Iterable, Iterator, Mapping, Sequence, TypeVar

from awgbot.agent.firewall._trial import CONFIRMING
from awgbot.agent.firewall.model import NOT_ACCEPTED
from awgbot.agent.firewall.ops import Around, Conf, Ports, Refused
from awgbot.agent.firewall.store import Store
from awgbot.common import config, settings
from awgbot.core.fw.host import render as core_render
from awgbot.core.fw.model import HostPut, HostSpec, HostState, SetLive
from awgbot.domain.notices.firewall import ARGUMENT, core_refusal
from awgbot.infra import awg, coreclient, nftguard
from awgbot.infra.nftguard.apply import GUEST_REFUSED
from awgbot.infra.nftguard.sources import Sources
from awgbot.proto.errors import RemoteError

T = TypeVar("T")

_ALLOW = "app.firewall.ssh_allow"
_ENABLED = "app.firewall.enabled"
_OPEN_TCP = "app.firewall.open_tcp"
_OPEN_UDP = "app.firewall.open_udp"
GUEST = "guest"                                          # причина отказа порта у гостевого экземпляра

# операция службы хоста → что не вышло (прежними словами)
WHAT = {
    "host_put": "таблица файервола",
    "host_try": "пробная таблица файервола",
    "host_try_end": "снятие пробы файервола",
    "host_state": "состояние файервола",
    "host_set": f"набор {nftguard.SET_TUNNEL_ADMIN}",    # читает только набор устройств администратора
}

_seen: contextvars.ContextVar[list[tuple[str, object]] | None] = contextvars.ContextVar(
    "awgbot_fw_calls", default=None)


@contextlib.contextmanager
def watch() -> Iterator[list[tuple[str, object]]]:
    """Операции службы хоста внутри — (операция, ответ или отказ `Refused`) по порядку."""
    got: list[tuple[str, object]] = []
    token = _seen.set(got)
    try:
        yield got
    finally:
        _seen.reset(token)


def _note(op: str, outcome: object) -> None:
    seen = _seen.get()
    if seen is not None:
        seen.append((op, outcome))


def refused(calls: list[tuple[str, object]]) -> Refused | None:
    """Последний отказ среди записанных операций."""
    for _op, outcome in reversed(calls):
        if isinstance(outcome, Refused):
            return outcome
    return None


def changed(calls: list[tuple[str, object]]) -> bool:
    """Хоть одна постановка среди записанных сменила таблицу."""
    return any(op == "host_put" and isinstance(got, HostPut) and got.changed for op, got in calls)


def words(op: str, code: str, why: str = "", detail: str = "") -> str:
    """Отказ службы хоста прежними словами: «что не вышло: почему»; гостю — прежний отказ гостя."""
    if why == GUEST:
        return GUEST_REFUSED
    return core_refusal(WHAT.get(op, WHAT["host_put"]), code, why, detail)


def is_refusal(e: Exception) -> bool:
    """Ответ модуля — отказ службы хоста: она не ответила или (в подтверждении) не приняла таблицу."""
    data: Mapping[str, object] = getattr(e, "data", None) or {}
    name = getattr(e, "name", "")
    return (name == "unavailable" and data.get("via") == "core") or (name == "failed"
                                                                      and data.get("why") == NOT_ACCEPTED)


def guard_error(e: Exception) -> nftguard.GuardError:
    """Отказ службы хоста из ответа модуля — прежним `GuardError` словами."""
    data: Mapping[str, object] = getattr(e, "data", None) or {}
    why = data.get("host_why") if getattr(e, "name", "") == "failed" else data.get("why")
    return nftguard.GuardError(words(str(data.get("op") or ""), str(data.get("code") or ""), str(why or ""),
                                     str(data.get("detail") or "")))


def _call(op: str, fn: Callable[[], T]) -> T:
    try:
        try:
            got = fn()
        except RemoteError as e:
            data = getattr(e, "data", {}) or {}
            cmd, tail = data.get("cmd"), data.get("tail")
            detail = (str(cmd) + (f": {tail}" if tail else "")) if cmd else ""
            raise Refused(e.name, str(data.get("why") or ""), detail, op) from None
        except ValueError as e:                          # аргумент не по договору — до службы хоста не дошёл
            raise Refused("invalid", ARGUMENT, str(e), op) from None
    except Refused as r:
        _note(op, r)
        raise
    _note(op, got)
    return got


def _guest(op: str) -> Refused:
    """Гостевой экземпляр службу хоста о файерволе не спрашивает (его сборка модуль и не собирает)."""
    r = Refused("unavailable", GUEST, "", op)
    _note(op, r)
    return r


def _never() -> bool:
    return False


class _Core:
    """`confirming` — идёт ли подтверждение пробы: снятая им проба — итог, а не обрыв."""

    def __init__(self, confirming: Callable[[], bool] = _never) -> None:
        self._confirming = confirming

    def host_put(self, spec: HostSpec) -> HostPut:
        if config.GUEST:
            raise _guest("host_put")
        got = _call("host_put", lambda: coreclient.fw().host_put(spec))
        if got.try_ended and not self._confirming():
            nftguard.log.warning("файервол: проверка входа прервана — принятая таблица сменилась")
        return got

    def host_try(self, spec: HostSpec, seconds: int) -> None:
        if config.GUEST:
            raise _guest("host_try")
        _call("host_try", lambda: coreclient.fw().host_try(spec, int(seconds)))

    def host_try_end(self) -> bool:
        if config.GUEST:
            raise _guest("host_try_end")
        return bool(_call("host_try_end", lambda: coreclient.fw().host_try_end()))

    def host_state(self) -> HostState:
        if config.GUEST:
            raise _guest("host_state")
        return _call("host_state", lambda: coreclient.fw().host_state())

    def host_set(self, name: str) -> SetLive:
        if config.GUEST:
            raise _guest("host_set")
        return _call("host_set", lambda: coreclient.fw().host_set(name))


class _Settings:
    """`own_change` — отметка «своя правка» прежнего слоя на время записи."""

    def __init__(self, own_change: Callable[[], ContextManager[object]]) -> None:
        self._own = own_change

    def allow(self) -> list[str]:
        return [str(x) for x in settings.get(_ALLOW, []) or []]

    def enabled(self) -> bool:
        return bool(nftguard.enabled())

    def put(self, *, allow: Sequence[str] | None = None, enabled: bool | None = None,
            open_tcp: Sequence[int] | None = None, open_udp: Sequence[int] | None = None) -> None:
        with self._own():                                # таблицу ставит модуль: наблюдателю второй раз не нужно
            if allow is not None:
                settings.set_value(_ALLOW, list(allow))
            if enabled is not None:
                settings.set_value(_ENABLED, bool(enabled))
        # прочие порты — без отметки «своя правка»: по ним модуль таблицу не ставит, её переставляет
        # наблюдатель настроек, как когда эти ключи писала команда терминала сама
        if open_tcp is not None:
            settings.set_value(_OPEN_TCP, [int(p) for p in open_tcp])
        if open_udp is not None:
            settings.set_value(_OPEN_UDP, [int(p) for p in open_udp])


class _Host:
    def table(self, spec: HostSpec) -> str:
        return core_render.render(spec)

    def in_file(self, spec: HostSpec) -> bool:
        try:
            return bool(nftguard.read_file() == core_render.render(spec))
        except ValueError:
            return False

    def ufw(self) -> bool:
        return bool(nftguard.ufw_active())

    def firewalld(self) -> bool:
        return bool(nftguard.firewalld_active())

    def gate_retire(self) -> bool:
        try:
            return bool(awg.remove_legacy_ssh_gate())
        except awg.AwgError as e:
            raise Refused("failed", "", str(e), "gate") from None


class _Around:
    """Соседи действий фильтра — прежним слоем: отметка «своя правка», доставка
    каналом шлюзам и «SMB в туннеле». Оба соседа отказ гасят сами строкой журнала;
    зовутся мимо актора действия, как их звала прежняя обёртка — после него."""

    def __init__(self, services) -> None:
        self._s = services

    def own(self) -> ContextManager[object]:
        return self._s._own_settings_change()

    def admin_ips(self) -> None:
        from awgbot.domain.services import agentwire
        with agentwire.acting(None):
            self._s._channel_touch()

    def filter_moved(self) -> None:
        from awgbot.domain.services import agentwire
        with agentwire.acting(None):
            self._s._smb_tunnel_follow()


def conf() -> Conf:
    return Conf(trial_seconds=int(nftguard.ROLLBACK_SECONDS))


def _resolve(name: str) -> Sequence[str]:
    return nftguard._resolve(name)                       # имя пакета — при каждом вызове: его подменяют тесты


def _none() -> tuple[()]:
    return ()


def core(store: Store | None = None) -> _Core:
    """Порт службы хоста. `store` — хранилище записи пробы: по её отметке
    подтверждения постановка, снявшая пробу, не пишет «прервана»; без него —
    пишет всегда."""
    if store is None:
        return _Core()

    def confirming() -> bool:
        rec = store.trial()
        return rec is not None and rec.get("phase") == CONFIRMING
    return _Core(confirming)


def ports_for(db, *, admin: Callable[[], Iterable[str]] = _none, transit: Callable[[], Iterable[str]] = _none,
              channel_extra: Callable[[], Iterable[int]] = _none,
              own_change: Callable[[], ContextManager[object]] = contextlib.nullcontext,
              around: Around | None = None) -> Ports:
    """Порты над базой `db` (`None` — базы ещё нет: запись пробы не читается). Что
    из базы (устройства администратора, линки с VPN-транзитом, прежние порты
    канала) — функциями: их зовут при каждой сборке. `own_change` — отметка
    «своя правка» на время записи настроек (команде терминала не нужна:
    наблюдатель настроек живёт в процессе бота). `around` — соседи действий
    (не названы — без соседей)."""
    sources = Sources(admin=admin, transit=transit, channel_extra=channel_extra)
    return Ports(core=core(None if db is None else Store(db._kernel)), sources=sources,
                 settings=_Settings(own_change), host=_Host(), conf=conf, resolve=_resolve, around=around)


def ports(services) -> Ports:
    return ports_for(services.db, admin=lambda: services.db.admin_device_addresses(config.ADMIN_ID),
                     transit=lambda: services.gateway_transit_links(),
                     channel_extra=lambda: services.gwcfg_channel_ports()[1:],
                     own_change=lambda: services._own_settings_change(), around=_Around(services))
