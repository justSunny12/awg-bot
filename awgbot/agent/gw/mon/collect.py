"""collect.py — замер шлюза: обход обвязки и шаги модулей области, железо, выход наружу, сводные проверки.

Такт (`tick`) и «обновить сейчас» (`refresh`) идут подряд, под замком замера процесса, но без общей транзакции базы:
обход обвязки (`gw.host.probe`) и факты такта (`gw.host.observed`) → SSH-доступ следует за портом
(`gw.sshaccess.follow`; до сбора проверок, чтобы замер не называл «не прошло» то, что ещё не пробовали) → VPN-транзит
(`gw.lan.observe`) → сервисы (`gw.svc.observe`) → свои списки (`gw.own.observe`) → железо и выход наружу → запись
монитора. Ресурсы хоста (`health.taken`) такт читает после обхода, одним чтением с температурой платы, и пишет
(`health.observed` — замер, серии процессора, памяти и диска) одной транзакцией с фактами обхода: на карту памяти —
одна запись за такт. От исхода обхода этот замер не зависит: обход или запись его фактов сорвались — ресурсы пишутся
своей записью. «Обновить сейчас» и живой замер ресурсов не пишут и серий не двигают.

Соседи получают обход целиком (таблица, строки юнита, пир линка, обвязка) — своих чтений тех же фактов в
такте у них нет; режим VPN-транзита обхода уходит шагу своих списков после такта (`Walk.lan_mode`). Каждый сосед пишет свои
факты своей короткой транзакцией, и следующий шаг видит их уже записанными (SSH-доступ берёт подсети локальной сети
из фактов этого же обхода). Общей транзакции нет намеренно: шаги ждут службу хоста и сеть — перевыставление обвязки
до 90 с, задания помощников, разрешение имён, — и замок записи базы, взятый первой же записью, держался бы всё это
время: записи других потоков (слова канала, действия бота, журнал транзакций обвязки) через `BUSY_TIMEOUT_MS`
получали бы «база занята».

Запись самого монитора — проверки (только при изменении чем-то кроме момента), серии тревог и их события — одной
транзакцией в конце; железо и проба выхода наружу сняты до неё: внутри неё нет обращений к службе хоста и сети.
Замер целиком (с моментом, пояснением выхода наружу и железом) процесс помнит после того, как транзакция прошла.
Сбой посреди замера (кроме отказа шага соседа) — запись монитора не делается вовсе: серии не засчитывают полтакта,
память процесса — прежняя.

Шаг соседа, которому не ответила служба хоста или который отказал, — строка журнала: замер идёт дальше без его
проверок, а серия, которую он кормит (VPN-транзит), стоит — «не узнать» не значит «в порядке».

Неудача выхода наружу из кэша — не новый замер: серия тревоги стоит (одна неудачная проба — один шаг серии, а пробует
заново уже следующий такт, см. `egress`). Успех из кэша и по трафику серию двигает.

Счётчики линка не прочитаны (`Link.handshake == "unknown"`: служба хоста не ответила, нули — не счётчики) — улики
выхода наружу не трогаются: вердикт — прежний, а прежнего нет — живая проба.

Живой замер без сохранения (`state(live)` по устаревшему замеру) обходит обвязку и пробует выход наружу заново, а
проверки групп, которые снимают шаги соседей с записью (SSH, VPN-транзит, сервисы, свои списки), берёт из
последнего замера процесса, а процесс ещё не мерил — из записи: чтение ничего не пишет.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import Final

from awgbot.agent.gw.host.model import Link, Probe, Stale
from awgbot.agent.gw.lan.model import Transit
from awgbot.agent.gw.mon import hw, rule, series
from awgbot.agent.gw.mon.ctx import Ctx
from awgbot.agent.gw.model import Check, Group, Note
from awgbot.agent.gw.mon.model import PUSH_JOB, EgressBy, Health
from awgbot.agent.health.model import Taken as HostTaken
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.gw.mon")

NEIGHBOUR_GROUPS: Final[frozenset[Group]] = frozenset({"ssh", "lan", "svc", "own"})


@dataclass(frozen=True)
class Taken:
    health: Health
    stale: Stale


@dataclass
class Walk:
    """Что увидел обход этого замера, даже если замер потом сорвался: лечению обвязки после такта (`None` — обхода
    не было, лечить нечего)."""
    stale: Stale | None = None
    lan_mode: bool | None = None        # режим VPN-транзита по строкам юнита обхода (`None` — не прочитаны)


def _egress_check(ok: bool, ms: float | None, by: EgressBy) -> Check:
    if by == "traffic":
        return Check("egress", ok, note=Note("by_traffic"))
    if ok and ms is not None:
        return Check("egress", ok, note=Note("by_probe", number=int(round(ms))))
    return Check("egress", ok)


def _measure_egress(ctx: Ctx, link: Link) -> tuple[bool, float | None, EgressBy]:
    if link.handshake == "unknown":
        # счётчики линка не прочитаны: нули — не улика (следующий такт счёл бы рост от нуля трафиком пользователей)
        return ctx.egress.blind()
    try:
        own = ctx.near.channel.traffic()
        own_rx, own_tx = int(own.rx), int(own.tx)
    except (HostRefused, ApiError) as e:
        log.warning("шлюз: собственные байты канала не прочитаны: %s", e)
        own_rx = own_tx = 0

    def minus(rx: int, tx: int) -> tuple[int, int]:
        # ответ канала серверу иначе сошёл бы за ответы из интернета, ушедшие пользователям
        return rx - own_rx, tx - own_tx

    return ctx.egress.verdict(int(link.rx), int(link.tx), minus)


def _ordered(host: tuple[Check, ...], ssh: tuple[Check, ...]) -> list[Check]:
    """Проверки обвязки, затем SSH-доступа, затем линк — порядок строк «🩺 Здоровье» и тревоги обвязки."""
    link = [c for c in host if c.code == "link"]
    return [c for c in host if c.code != "link"] + list(ssh) + link


def _health(ctx: Ctx, checks: list[Check], ok: bool, ms: float | None, by: EgressBy) -> Health:
    checks.append(_egress_check(ok, ms, by))
    return Health(fresh=True, checks=tuple(checks), egress_ok=ok, problems=rule.problems(checks),
                  at=ctx.clock.moment())


def _step(what: str, e: Exception) -> None:
    log.warning("шлюз: %s в замере не прошёл: %s", what, e)


def _host_taken(ctx: Ctx) -> HostTaken | None:
    """Чтение ресурсов хоста; служба хоста не ответила — замера нет: прежний остаётся, серии стоят."""
    try:
        return ctx.near.health.taken()
    except (HostRefused, ApiError) as e:
        log.info("шлюз: ресурсы хоста не сняты: %s", e)
        return None


def _host_put(ctx: Ctx, got: HostTaken) -> None:
    """Ресурсы хоста своей записью — там, где писать их не с чем; отказ базы — строка журнала."""
    try:
        ctx.near.health.observed(got)
    except Exception as e:                       # noqa: BLE001 — причину срыва обхода не заслоняет
        log.warning("шлюз: замер ресурсов хоста не записан: %s", e)


def resources(ctx: Ctx) -> None:
    """Замер ресурсов хоста сам по себе: обхода нет (первый такт ждёт обвязку) или он сорвался."""
    got = _host_taken(ctx)
    if got is not None:
        _host_put(ctx, got)


def _facts(ctx: Ctx, probe: Probe, got: HostTaken | None) -> Link:
    """Факты обхода и ресурсы хоста — одной транзакцией: обращений к службе хоста внутри нет. Замок записи — с первой
    строки: его просит запись фактов обхода, а внутри уже идущей транзакции её просьба ничего не значит."""
    near = ctx.near
    if got is None:
        return near.gwhost.observed(probe)
    try:
        with ctx.store.tx(immediate=True):
            link = near.gwhost.observed(probe)
            near.health.observed(got)
    except Exception:
        _host_put(ctx, got)                      # откат снял и этот замер
        raise
    return link


def take(ctx: Ctx, *, alerts: bool, walk: Walk | None = None) -> Taken:
    """Замер с сохранением фактов всех модулей шлюза; `alerts` — двигать серии тревог (такт); `walk` — куда отметить
    обход, пока замер не кончился."""
    near = ctx.near
    try:
        with ctx.mem.lock:
            try:
                probe: Probe = near.gwhost.probe()
            except Exception:
                if alerts:
                    resources(ctx)
                raise
            if walk is not None:
                walk.stale = probe.stale
                walk.lan_mode = None if probe.env is None else probe.env.lan_mode
            taken = _host_taken(ctx) if alerts else None
            link = _facts(ctx, probe, taken)
            try:
                _followed, ssh = near.sshaccess.follow(probe)
            except (HostRefused, ApiError) as e:
                _step("SSH-доступ", e)
                ssh = ()
            checks = _ordered(probe.checks, ssh)
            transit: Transit | None = None
            lan_read = True
            lan: tuple[Check, ...] = ()
            try:
                transit, lan = near.lan.observe(probe)
            except (HostRefused, ApiError) as e:
                _step("VPN за шлюзом", e)
                lan_read = False
            svc: tuple[Check, ...] = ()
            try:
                _smb, svc = near.svc.observe(probe)
            except (HostRefused, ApiError) as e:
                _step("сервисы соседних сетей", e)
            own: tuple[Check, ...] = ()
            try:
                _own, own = near.own.observe(probe)
            except (HostRefused, ApiError) as e:
                _step("свои списки", e)
            got = hw.read(near.health, ctx.static, hostname=ctx.hostname(), at=ctx.clock.moment(), taken=taken)
            checks += [hw.module_check(got), *lan, *svc, *own]
            ok, ms, by = _measure_egress(ctx, link)
            # прежняя неудача — не новый замер, как и любой прежний вердикт при непрочитанных счётчиках: серия стоит
            old = by == "cache" and (not ok or link.handshake == "unknown")
            health = _health(ctx, checks, ok, ms, by)
            # запись монитора — последней и одной транзакцией: все чтения службы хоста и сети уже позади
            with ctx.store.tx():
                ctx.store.health_put(health)
                # шлюз ещё не подключён: обвязки и не должно быть, а тревога дождалась бы подключения в очереди
                if alerts and near.identity.admin() is not None:
                    series.run(ctx, series.Seen(checks=health.checks, egress_ok=None if old else ok, hw=got, transit=transit,
                                                lan_read=lan_read, unit=probe.plumbing.unit))
            # память — после фиксации: откаченный замер не отдаётся `state()` свежим
            ctx.mem.last, ctx.mem.hw = health, got.shown
    finally:
        ctx.timer.wake(PUSH_JOB)         # снимок — после замера (`health` уже в базе) и при любом его исходе
    return Taken(health=health, stale=probe.stale)


def live(ctx: Ctx) -> Health:
    """Живой замер без сохранения (см. шапку)."""
    near = ctx.near
    with ctx.mem.lock:
        probe = near.gwhost.probe()
        stored = ctx.mem.last if ctx.mem.last is not None else ctx.store.health()
        # проверки, которые даёт сам обход (маскарад к роутеру — группы `svc`), — живые, сохранённые не повторяются
        mine = {c.code for c in probe.checks}
        kept = tuple(c for c in (stored.checks if stored is not None else ())
                     if c.group in NEIGHBOUR_GROUPS and c.code not in mine)
        checks = _ordered(probe.checks, tuple(c for c in kept if c.group == "ssh"))
        got = hw.read(near.health, ctx.static, hostname=ctx.hostname(), at=ctx.clock.moment())
        checks += [hw.module_check(got),
                   *(c for c in kept if c.group in ("lan", "svc", "own"))]
        ok, ms, by = _measure_egress(ctx, probe.link)
        return _health(ctx, checks, ok, ms, by)


def fresh(h: Health, fresh_now: bool) -> Health:
    return replace(h, fresh=fresh_now)


__all__ = ["NEIGHBOUR_GROUPS", "Taken", "Walk", "fresh", "live", "resources", "take"]
