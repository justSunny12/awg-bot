"""_state.py — состояние переезда, поколение AmneziaWG и подготовка второго интерфейса.

Прежде второй интерфейс заводили руками в настройках, и рычаг появлялся только после этого: о самой возможности
человек узнавал, лишь если уже знал. Теперь его заводит подготовка (`peers.iface_define`): интерфейс записан
строкой `peers`, модули узнают его чтением `peers.ifaces()` сразу — перезапуск службы для начала переезда не
нужен, своих настроек интерфейса у модуля нет.

Подготовку зовут кнопка и такт `migration.prepare` одним телом. Начатый подъём помнится одним словом — занятым
именем (`Store.prep`): исход `define` агент знать не может (ответ не пришёл, срок вышел, процесс перезапущен), поэтому
он не угадывается, а читается сверкой с фактами хоста (`settle`) в начале любой подготовки.

Переезд, затеянный сменой ядра, — окно, заведённое подготовкой, пока поставка несла поколение новее основного
интерфейса: цель записывает в файл поколения хоста сама подготовка, и только она. Включение цели не трогает: окно,
поднятое прежней поставкой, обновление на новое поколение не перенацеливает — интерфейс заведён скриптом прежней
поставки, и финал, поднявший бы поколение, соврал бы. Такой переезд нельзя ни подменить своим, ни отменить, ни
догнать следующим обновлением: двойники рождены под конкретное поколение, и цель у переезда одна.
"""
from __future__ import annotations

import logging
import re
from datetime import timedelta
from typing import Final, cast

from awgbot.agent.kernel.host import HostRefused, later
from awgbot.agent.kernel.host.errors import host_part, job_kind
from awgbot.agent.migration import _gen
from awgbot.agent.migration._ctx import PREPARING, RESTART, Ctx, busy
from awgbot.agent.migration._view import IF_CANDIDATES, failed, main, prefix_of, window_name
from awgbot.agent.migration.model import (BLOCKED, NO_NAME, PORT, SCRIPT, SUBNET, TIMEOUT, UNAVAILABLE, Blocker,
                                          Generation, MigrationState, Prepared, PreparePlan, Stage)
from awgbot.agent.peers.model import DOWN, Defined, Head
from awgbot.common import version
from awgbot.core.host.model import AwgGen
from awgbot.core.iface.model import DEFINE_S
from awgbot.proto.errors import ApiError, HostCode, HostRefusal
from awgbot.proto.types import IfName, Moment, Port, sys_text

log = logging.getLogger("awgbot.agent.migration")

_PREFIX: Final = re.compile(r"(\d{1,3})\.(\d{1,3})\.(\d{1,3})")
_STARTING: Final = ("activating", "reloading")            # юнит ещё поднимается — как идущее задание


# ── поколение ────────────────────────────────────────────────────────────────

def supply(c: Ctx) -> version.Supply:
    return version.supply(c.lock)


def generation(c: Ctx) -> Generation:
    g = c.host.awg_gen()
    s = supply(c)
    due = c.store.gen_due()
    # запись поколения после повышения не доведена (`_gen`): основной интерфейс уже этого поколения, отстаёт файл
    applied = due[0] if due is not None else int(g.applied)
    # цель окна — только пока окно заведено: залежалая цель без окна переезда не затевает
    aim = (int(g.target) if g.target is not None and int(g.target) > applied and window_name(c) is not None
           else None)
    return Generation(applied=applied, target=int(s.generation),
                      pending=bool(s.generation) and int(s.generation) > applied, aim=aim)


def driven_target(g: AwgGen) -> int | None:
    """Цель переезда, затеянного сменой ядра; `None` — переезд затеян кнопкой."""
    return int(g.target) if g.target is not None and int(g.target) > int(g.applied) else None


def running(c: Ctx) -> bool:
    """Окно — по имени, без службы хоста: этим читают переезд чтения устройств и проверки прав."""
    return c.store.running() and window_name(c) is not None


def driven(c: Ctx) -> int | None:
    """Идёт переезд, затеянный сменой ядра, — его цель; иначе `None` (файл поколения читается только тогда)."""
    if not running(c):
        return None
    return driven_target(c.host.awg_gen())


# ── состояние ────────────────────────────────────────────────────────────────

def blocked(c: Ctx) -> tuple[Blocker | None, int | None]:
    """Почему переезд по кнопке сейчас не затеять — кодом, и цель переезда сменой ядра. Ожидание перезапуска —
    первым: до него процесс считает основным прежний интерфейс."""
    if c.store.restart():
        return "restart", None
    target = driven(c)
    if target is not None:
        return "generation", target
    if running(c):
        return "running", None
    if window_name(c) is not None:
        return "prepared", None
    return None, None


def state(c: Ctx) -> MigrationState:
    """Только своё знание агента: таблица интерфейсов `peers` (имена), ключи состояния и замок подготовки — службу
    хоста не спрашивает ни в одной стадии: состояние показывают на каждом экране, и молчащая служба хоста стоила бы
    каждому из них срок чтения. `preparing` — только пока этот процесс держит замок подготовки: занятое имя само
    ничего не блокирует."""
    win = window_name(c)
    on = c.store.running() and win is not None
    stage: Stage = "running" if on else "prepared" if win is not None else "preparing" if c.prep.busy() else "off"
    at, promoted = c.store.restart_at(), c.store.restart()
    return MigrationState(stage=stage, window=IfName(win) if win else None,
                          restart=IfName(promoted) if promoted else None, restart_at=Moment(at) if at else None)


def refuse_blocked(c: Ctx) -> None:
    why, target = blocked(c)
    if why == "restart":
        raise busy(RESTART)                     # пройдёт само — подождать и повторить, а не решать
    if why == "generation":
        raise failed(BLOCKED, blocked=why, generation=target)
    if why is not None:
        raise failed(BLOCKED, blocked=why)


# ── выбор имени, подсети и порта ─────────────────────────────────────────────

def _free_name(c: Ctx, heads: list[Head]) -> str:
    # прежний основной занимает имя, пока стоит его строка, — и после гашения, когда каталог его уже не называет
    busy = {str(main(c).name)} | {str(h.name) for h in heads} | {str(i.name) for i in c.peers.former()}
    return next((n for n in IF_CANDIDATES if n not in busy), "")


def _used(c: Ctx, heads: list[Head]) -> set[str]:
    """Префиксы подсетей, занятых конфигами каталога AWG и интерфейсами сервера — с прежним основным: его подсеть
    занята, пока его строка стоит, и после гашения (конфиг ушёл из каталога, а записи на нём ещё не сняты)."""
    out = {prefix_of(str(a)) for h in heads for a in h.addrs}
    return out | {prefix_of(str(i.subnet)) for i in [*c.peers.ifaces(), *c.peers.former()]}


def free_subnet(c: Ctx, heads: list[Head]) -> str:
    """Первые три октета подсети, которой нет ни в одном конфиге AWG: следующая после основной."""
    m = _PREFIX.fullmatch(prefix_of(str(main(c).subnet)))
    if m is None:
        return ""
    a, b, d = (int(x) for x in m.groups())
    used = _used(c, heads)
    for step in range(1, 10):
        if b + step > 255:
            break
        cand = f"{a}.{b + step}.{d}"
        if cand not in used:
            return cand
    return ""


def _prefix_ok(prefix: str) -> bool:
    m = _PREFIX.fullmatch(prefix)
    return m is not None and all(int(x) <= 255 for x in m.groups())


def _ports(heads: list[Head], c: Ctx) -> set[int]:
    m = main(c)
    out = {int(h.port) for h in heads if h.port is not None}
    return out | {int(p) for p in (m.port, m.declared) if p is not None}


def _listened(c: Ctx, port: int) -> bool:
    """Слушает ли порт кто-то на хосте; не узнать — «нет» (последнее слово — за подготовкой у службы хоста)."""
    if c.listeners is None:
        return False
    try:
        return c.listeners.port_busy(Port(port)) is not None
    except (HostRefused, ApiError) as e:
        log.info("подготовка второго интерфейса: занятость порта %s не узнана: %s", port, e)
        return False


def _port_taken(c: Ctx, heads: list[Head], port: int) -> bool:
    return not 1 <= port <= 65535 or port in _ports(heads, c) or _listened(c, port)


def _subnet(c: Ctx, heads: list[Head], subnet_prefix: str) -> str:
    """Подсеть подготовки: названная, если годна и свободна (иначе пусто — отказ `subnet`), а не названа — первая
    свободная."""
    if subnet_prefix:
        return subnet_prefix if _prefix_ok(subnet_prefix) and subnet_prefix not in _used(c, heads) else ""
    return free_subnet(c, heads)


def prepare_plan(c: Ctx, port: int | None, subnet_prefix: str) -> PreparePlan:
    """Тем же выбором, что подготовка (`_fresh`): иначе экран обещал бы одно имя, подсеть или свободный порт, а
    подготовка взяла бы другое или отказала. Негодная названная подсеть — первая свободная: подготовка её отвергнет,
    а экрану есть что предложить взамен."""
    heads = c.peers.heads()
    free = port is None or not _port_taken(c, heads, int(port))
    named = _subnet(c, heads, subnet_prefix)
    prefix = named or free_subnet(c, heads)
    name = _free_name(c, heads)
    return PreparePlan(interface=IfName(name) if name else None, port=None if port is None else Port(int(port)),
                       port_free=free, subnet_prefix=prefix or None, subnet_free=not subnet_prefix or bool(named))


# ── цель поколения ───────────────────────────────────────────────────────────

def _gen_read(c: Ctx) -> AwgGen:
    """Файл поколения — до занятого имени: не прочитан — отказ как есть, начатого подъёма не остаётся. Читается и
    без манифеста: залежалая цель прежней подготовки иначе пережила бы новое окно, и включение переезда отказывало
    бы по ней без выхода."""
    return c.host.awg_gen()


def _aim(c: Ctx, g: AwgGen) -> None:
    """Цель поколения окна — до подъёма интерфейса: запись после подъёма при отказе оставила бы окно без цели. Цель
    задаётся целиком: поставка новее основного интерфейса — она, иначе цели нет (залежалую это снимает). Отказ
    подъёма цель не возвращает: цель без окна ничего не значит (переезд сменой ядра — только идущий), а возврат при
    неузнанном исходе дал бы доводке окно без цели при ждущем поколении."""
    s = supply(c)
    want = int(s.generation) if int(s.generation) > int(g.applied) else None
    if g.target == want:
        return
    c.host.awg_gen_put(int(g.applied), want)
    if want is not None:
        log.info("переезд: цель — поколение AmneziaWG %s (основной интерфейс — %s)", want, g.applied)


# ── отказы подъёма ───────────────────────────────────────────────────────────

def _refusal(d: dict[str, object]) -> HostRefusal:
    code, why = str(d.get("code") or "unavailable"), str(d.get("why") or "")
    return HostRefusal(op=str(d.get("op") or ""), code=cast(HostCode, code), why=why,
                       kind=job_kind(code, why, d.get("kind")))


def host_of(e: Exception) -> HostRefusal | None:
    """Отказ службы хоста в любой из двух форм: как есть (вызов внутри процесса) или переведённый на выходе к
    клиенту (`unavailable{via: core}`)."""
    if isinstance(e, HostRefused):
        return e.refusal
    if isinstance(e, ApiError) and e.name == "unavailable" and e.data.get("via") == "core":
        return _refusal(e.data)
    return None


def refused(e: ApiError) -> dict[str, object]:
    """Отказ соседа частью отказа модуля: имя отказа, его причина и текст системы."""
    why, detail = e.data.get("why"), e.data.get("detail")
    return {"name": e.name, "why": why if isinstance(why, str) else "",
            "detail": sys_text(detail) if isinstance(detail, str) and detail else ""}


def _part(e: Exception, key: str) -> dict[str, object] | None:
    """Вложенная часть отказа подъёма, уже переведённого в `failed{why: script}` (`_as_script`)."""
    if isinstance(e, ApiError) and e.name == "failed" and e.data.get("why") == SCRIPT:
        got = e.data.get(key)
        return got if isinstance(got, dict) else None
    return None


def _scripted(e: Exception) -> HostRefusal | None:
    """Отказ службы хоста, уже переведённый в `failed{why: script, host}` (`_as_script`), — та же причина."""
    got = _part(e, "host")
    return None if got is None else _refusal(got)


def quiet(e: Exception) -> bool:
    """Служба хоста не ответила: временный отказ (правило ядра `later`), срок ожидания провода, обрыв соединения
    посреди вызова или systemd не сказал о юните ни слова. Исход не узнан — повтор имеет смысл, человеку сказать
    нечего. Обрыв (`io`) правило ядра не повторяет: оно про действия, а здесь повторяется сверка — чтения и
    доводка готового конфига, которые повтор не задваивает. Срез `systemctl` над юнитом (`timeout{why: unit}`
    гашения интерфейса) — не молчание: служба хоста ответила, что systemd не закончил в её срок, — это отказ
    гашения, как любой другой: имя остаётся занятым, гашение повторит сверка, человеку — слово."""
    r = host_of(e) or _scripted(e)
    if r is None:
        return False
    return (later(r) or (r.code == "timeout" and r.why != "unit") or (r.code == "unavailable" and r.why == "io")
            or (r.op == "unit.iface_state" and r.code == "unavailable"))


def preparing(e: Exception) -> bool:
    return isinstance(e, ApiError) and e.name == "busy" and e.data.get("why") == PREPARING


def _job_busy(e: Exception) -> bool:
    r = host_of(e)
    return r is not None and r.code == "busy" and r.why == "job"


def _down(e: Exception) -> str | None:
    """Конфиг есть, а юнит не поднят (`peers`: строка пишется только поднятому интерфейсу) — слово systemd."""
    if isinstance(e, ApiError) and e.name == "failed" and e.data.get("why") == DOWN:
        return str(e.data.get("active") or "")
    return None


def _timed_out(e: Exception) -> bool:
    """Исполнитель снят службой хоста по сроку: запущенное им задание systemd может поднять интерфейс позже."""
    return (isinstance(e, ApiError) and e.name == "failed" and e.data.get("why") == SCRIPT
            and e.data.get("end") == "timeout")


def _as_script(e: Exception) -> Exception:
    """Отказ подъёма кнопке — одной формой, начат ли подъём этим вызовом или досверяется: отказ службы хоста —
    `host`, исход исполнителя (у `peers` он плоский: `end`, `ran_why`, `detail`) — `ran`."""
    r = host_of(e)
    if r is not None:
        return failed(SCRIPT, host=host_part(r))
    if (isinstance(e, ApiError) and e.name == "failed" and e.data.get("why") == SCRIPT
            and "ran" not in e.data and "host" not in e.data):
        return failed(SCRIPT, ran={"end": e.data.get("end", ""), "why": e.data.get("ran_why", ""),
                                   "detail": e.data.get("detail", "")})
    return e


def reason(e: Exception) -> str:
    """Почему второй интерфейс не поднялся — кодом события. «Не отвечает» — только молчание: служба хоста, которая
    ответила отказом (файл не прочитан, предел), не завела интерфейс, а не промолчала."""
    if isinstance(e, ApiError) and e.name == "failed":
        why = e.data.get("why")
        if why in (NO_NAME, SUBNET):
            return str(why)
        ran, host = _part(e, "ran") or {}, _part(e, "host") or {}
        if why == SCRIPT and "timeout" in (e.data.get("end"), ran.get("end"), host.get("code")):
            return TIMEOUT
    return UNAVAILABLE if quiet(e) else SCRIPT


# ── занятое имя ──────────────────────────────────────────────────────────────

def _preparing() -> ApiError:
    return busy(PREPARING)


def _drop(c: Ctx) -> None:
    c.store.prep_put("")
    c.prep.rising = None


def _put_out(c: Ctx, name: str) -> None:
    """Погасить конфиг под занятым именем и снять имя: имя сгорает, следующий подъём берёт следующее. Не погашен —
    имя остаётся (отказ как есть), сверка повторит."""
    c.peers.iface_retire(IfName(name))
    _drop(c)
    log.info("переезд: начатый подъём %s погашен", name)


def _stuck(c: Ctx, name: str) -> bool:
    """Юнит «поднимается», а задания подъёма нет: у юнита такого вида systemd срока запуска не ставит, и без своего
    предела имя держалось бы, а кнопка отказывала бы «поднимается», бесконечно. Предел — срок задания подъёма с
    первого наблюдения; счёт в памяти процесса — после перезапуска он начинается заново, что лишь продлевает
    ожидание."""
    now = c.clock.now()
    seen = c.prep.rising
    if seen is None or seen[0] != name:
        c.prep.rising = (name, now)
        return False
    return now - seen[1] >= timedelta(seconds=DEFINE_S)


def _retire_cut(c: Ctx, name: str) -> None:
    c.store.prep_put(name, retire=True)
    try:
        _put_out(c, name)
    except (ApiError, HostRefused) as e:
        log.warning("переезд: подъём %s снят по сроку и не погашен — повтор сверкой: %s", name, e)


def _prepared(name: str, prefix: str, made: Defined, port: int | None) -> Prepared:
    """Порт окна — названный (аргумент, порт готового конфига), иначе итог задания подъёма: `peers` отдаёт его в
    ответе, и окно, поднятое на хосте, отказа не даёт."""
    got = port if port is not None else made.port
    log.info("переезд: поднят %s (%s.0/24, порт %s)", name, prefix, got)
    return Prepared(interface=IfName(name), port=Port(int(got)), subnet_prefix=prefix)


def settle(c: Ctx) -> Prepared | bool | None:
    """Сверка занятого имени с фактами хоста — первой в любой подготовке. `None` — начатого нет; `False` — начатое
    снято без окна (его нет на хосте или оно погашено); `Prepared` — окно поднято доводкой готового конфига (порт и
    подсеть — его, цель поколения не трогается: её записала подготовка, создавшая конфиг). Идёт задание подъёма
    или юнит ещё поднимается — `blocked: preparing`; юнит поднимается без задания дольше срока подъёма — гасится,
    как полподъёма. Доводка, о которой служба хоста или systemd молчат, повторяется тем же сроком, дальше — как
    полподъёма. Чтение не удалось — отказ как есть, ничего не меняется; отказ доводки — формой свежего подъёма."""
    name, retire = c.store.prep()
    if not name:
        return None
    if any(str(i.name) == name for i in [*c.peers.ifaces(), *c.peers.former()]):
        _drop(c)
        return False
    if c.host.defining():
        c.prep.rising = None
        raise _preparing()
    head = next((h for h in c.peers.heads() if str(h.name) == name), None)
    if head is None:
        _drop(c)
        return False
    prefix = next((p for p in (prefix_of(str(a)) for a in head.addrs) if _prefix_ok(p)), "")
    if retire or not prefix:
        # снятый по сроку подъём доводить нельзя (его гасят), а без адреса строку окна не записать
        _put_out(c, name)
        return False
    try:
        made = c.peers.iface_define(IfName(name), prefix, None)
    except (ApiError, HostRefused) as e:
        down = _down(e)
        if _job_busy(e):
            c.prep.rising = None
            raise _preparing() from None
        if down in _STARTING:
            if not _stuck(c, name):
                raise _preparing() from None
            _put_out(c, name)
            c.prep.why = TIMEOUT                 # исход скажет такт; кнопка, разобравшая имя сама, причину снимет
            log.warning("переезд: %s поднимался дольше срока без задания подъёма — погашен", name)
            return False
        if down is not None:
            _put_out(c, name)
            return False
        if quiet(e):
            if not _stuck(c, name):
                raise _as_script(e) from None
            # без предела доводка шла бы раз в минуту вечно; отметка «гасить» держит имя, пока гашение не пройдёт,
            # и следующая сверка доводку уже не зовёт
            c.store.prep_put(name, retire=True)
            log.warning("переезд: о доводке %s дольше срока подъёма нет ответа — гашу: %s", name, e)
            _put_out(c, name)
            return False
        raise _as_script(e) from None
    _drop(c)
    return _prepared(name, prefix, made, None if head.port is None else int(head.port))


# ── подготовка ───────────────────────────────────────────────────────────────

def _tried(c: Ctx, e: ApiError) -> ApiError:
    """Отказ по хосту до имени (нет имени, нет свободной подсети) — попытка этой жизни: от ввода он не зависит, и
    такт, повторив его, сказал бы о том же исходе второй раз после экрана."""
    c.prep.tried = True
    return e


def _fresh(c: Ctx, port: int | None, subnet_prefix: str) -> Prepared:
    refuse_blocked(c)
    # цель нового окна считается от файла поколения: недописанный после повышения файл дал бы устаревшую
    _gen.settle(c)
    got = settle(c)
    if got is not None:
        c.prep.why = ""                         # начатое разобрано этим вызовом: прежняя причина — уже не исход
    if isinstance(got, Prepared):
        return got
    heads = c.peers.heads()
    if port is not None and _port_taken(c, heads, int(port)):
        raise failed(PORT)
    name = _free_name(c, heads)
    if not name:
        raise _tried(c, failed(NO_NAME))
    prefix = _subnet(c, heads, subnet_prefix)
    if not prefix:
        raise failed(SUBNET) if subnet_prefix else _tried(c, failed(SUBNET))
    g = _gen_read(c)
    c.prep.tried = True                         # подъём кнопкой — тоже попытка этой жизни: такт его не повторит
    c.store.prep_put(name)
    _aim(c, g)
    try:
        made = c.peers.iface_define(IfName(name), prefix, None if port is None else Port(int(port)))
    except (ApiError, HostRefused) as e:
        if _job_busy(e):
            raise _preparing() from None
        if _timed_out(e):
            _retire_cut(c, name)
        raise _as_script(e) from None
    _drop(c)
    return _prepared(name, prefix, made, None if port is None else int(port))


def held(c: Ctx, port: int | None, subnet_prefix: str) -> Prepared:
    """Тело подготовки под уже взятым замком — одно для кнопки и такта."""
    return _fresh(c, port, subnet_prefix)


def prepare(c: Ctx, port: int | None, subnet_prefix: str) -> Prepared:
    with c.prep():
        return held(c, port, subnet_prefix)


__all__ = ["blocked", "driven", "driven_target", "free_subnet", "generation", "held", "host_of", "prepare",
           "prepare_plan", "preparing", "quiet", "reason", "refuse_blocked", "refused", "running", "settle", "state",
           "supply"]
