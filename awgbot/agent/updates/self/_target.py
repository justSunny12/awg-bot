"""_target.py — цель обновления, проверка, уведомление один раз на версию,
почему нельзя, условие на версию другой роли и пропущенные выпуски.

Цель — последний выпуск для роли с учётом обязательных ступеней, потолка
поколения при идущем переезде и метаданных выпусков. У роли с набором
(сервер AWG) цель — выпуск набора для любой роли, выбор и запись результата —
под замком (`_cache`). Сетевые ошибки гасятся в None — фоновая задача и кнопка
от них не падают; признак сбоя — в потоке вызова, а не общим атрибутом.

Условие на версию другой роли (`roles.main.needs_gw`, `roles.gw.needs_main` в
метаданных) — правило порядка набора: ступень сервера считается с условием
«участники хода не ниже», агент проверяет `needs_main` сам по версии сервера.
Здесь — только проверка по списку версий и пропущенные выпуски для раздела.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, Iterable, Optional

from awgbot.agent.updates.github.release import Release, UpdateError, parse_version
from awgbot.agent.updates.model import GENERATION, Blocked
from awgbot.agent.updates.self import _cache
from awgbot.agent.updates.self._common import AVAILABLE_KEY, LOCK, NOTIFIED_KEY, SCHEDULE_KEY, UpdatePeer

if TYPE_CHECKING:
    from awgbot.agent.updates.self.ops import SelfUpdate

# ход набора к цели откатился: его итог с «повторить» уже в чате
_RUN_ROLLED = ("rolled_back", "rollback_failed")


def generation_ceiling(su: SelfUpdate) -> Optional[int]:
    """Потолок поколения для цели обновления: идёт переезд — не дальше его
    цели; иначе потолка нет. Роль без переезда — потолка нет."""
    try:
        running = bool(su.p.hooks.migration_running())
    except Exception:                                 # noqa: BLE001
        return None                                   # роль без переезда
    return su.p.generation.target_generation() if running else None


def next_target(su: SelfUpdate) -> Optional[Release]:
    """Цель обновления или None; признак сбоя сети — потоку вызова и экземпляру
    прежнего слоя (`update_scan_failed`)."""
    tl = su.p.live.tl
    tl.decided, tl.failed = False, False
    kw: dict[str, Any] = {"max_generation": su.p.hooks.generation_ceiling()}
    if su.p.hooks.gated():
        tl.meta_cache = _cache.meta_cache(su)
        kw.update(meta_cache=tl.meta_cache, decide=su.decide)
    try:
        rel = su.p.github.next_release(**kw)
    except UpdateError:
        tl.failed = True
        su.p.hooks.scan_failed_set(True)
        return None
    su.p.hooks.scan_failed_set(False)
    return rel


def check(su: SelfUpdate) -> tuple[Any, bool]:
    """(цель, сбой сети) — цель с признаком сбоя этого вызова. Для кнопки и
    раздела: их обработчик читает итог в другом потоке, чем шла проверка, и
    общий атрибут мог бы принадлежать чужой проверке."""
    tl = su.p.live.tl
    tl.failed = None
    nxt = su.p.hooks.update_next()
    failed = tl.failed if tl.failed is not None else bool(su.p.hooks.scan_failed())
    return nxt, bool(failed)


def scan_checked(su: SelfUpdate) -> tuple[Any, bool]:
    """(цель, сбой сети) — периодическая проверка с признаком сбоя этого вызова."""
    tl = su.p.live.tl
    tl.failed = None
    nxt = su.p.hooks.update_scan()
    failed = tl.failed if tl.failed is not None else bool(su.p.hooks.scan_failed())
    return nxt, bool(failed)


def scan(su: SelfUpdate) -> Any:
    """Периодическая проверка: запомнить цель обновления (тег или пусто)
    независимо от того, включены ли уведомления, — шапка панели читает
    ключ без сетевого запроса. Сетевой сбой прежний тег не стирает:
    «актуальна» и «не проверилось» — разное. У роли с набором тег записан
    уже при выборе, под замком."""
    su.p.hooks.scan_failed_set(False)
    tl = su.p.live.tl
    tl.decided = False
    tl.failed = None
    nxt = su.p.hooks.update_next()
    failed = tl.failed if tl.failed is not None else su.p.hooks.scan_failed()
    if failed:                                        # сеть: прежний тег не трогаем
        return None
    if not getattr(tl, "decided", False):
        # выбора под замком не было: роль без другой стороны или нерелизная
        # сборка (её сохранённый список не затирается) — тег по итогу
        with LOCK:
            su.kv.set_state(AVAILABLE_KEY, nxt.tag if nxt is not None else "")
    return nxt


def available_tag(su: SelfUpdate) -> str:
    """Тег последней найденной версии; пусто — обновляться не на что, ещё не
    проверяли или тег не новее установленной версии (у набора — выпуска
    набора): записан до обновления, проверка ещё не прошла."""
    tag = su.kv.get_state(AVAILABLE_KEY) or ""
    base = su.p.hooks.fleet_release()
    have = parse_version(base or su.p.conf.installed())
    want = parse_version(tag)
    if tag and have is not None and want is not None and want <= have:
        return ""
    return tag


def to_notify(su: SelfUpdate, scanned: Any = ...) -> Any:
    """Выпуск, о котором НАДО уведомить, — с отметкой «уведомлён»; None, если
    уведомления заглушены, расписание «никогда», обновлять не на что или эту
    версию (или новее) уже объявляли. Уведомляем только о цели НОВЕЕ уже
    объявленной: цель, опустившаяся по условию и вернувшаяся, второй раз не
    объявляется. Проверка «никогда» здесь, а не только в экране, — инвариант
    держится и при ручной правке conf/updates.yaml. Помечаем ДО отправки — «не
    более одного раза» важнее, чем «гарантированно доставить» (миссы закрывает
    ручная кнопка). `scanned` — итог уже сделанной проверки, чтобы за такт не
    ходить к списку выпусков дважды. Проверка и отметка — под замком выбора:
    два пересчёта подряд уведомят один раз, а итог проверки, который пересчёт
    уже сменил, не объявляется вовсе."""
    if str(su.p.settings.get(SCHEDULE_KEY, "day")).lower() == "never":
        return None
    if su.p.hooks.updates_muted():
        return None
    nxt = su.p.hooks.update_scan() if scanned is ... else scanned   # планировщик уже сходил
    if nxt is None:
        return None
    db = su.kv
    with LOCK:
        if (db.get_state(AVAILABLE_KEY) or "") != str(nxt.tag):
            return None                           # пока решали, цель пересчитали — объявит пересчёт
        done = parse_version(db.get_state(NOTIFIED_KEY) or "")
        want = parse_version(str(nxt.tag))
        if done is not None and (want is None or want <= done):
            return None
        if blocked(su, nxt) is not None:
            # Поставка ждёт конца переезда. Молчим и НЕ помечаем уведомлённой:
            # иначе единственное уведомление о ней сгорело бы на кнопке, которая
            # сейчас ведёт в отказ, и после финала переезда о нём никто не
            # напомнил бы. Экран «Обновления» причину показывает.
            return None
        run = su.p.hooks.fleet_run()
        if str(run.get("tag") or "") == str(nxt.tag) and run.get("state") in _RUN_ROLLED:
            # ход к этой же цели откатился: его итог с «🔁 Повторить» уже в чате
            # и он и есть предложение — второе (и снятие кнопки с итога) не нужно
            db.set_state(NOTIFIED_KEY, nxt.tag)
            return None
        db.set_state(NOTIFIED_KEY, nxt.tag)
        return nxt


def blocked(su: SelfUpdate, release: Any = None) -> Optional[Blocked]:
    """Почему обновляться нельзя прямо сейчас, или None.

    Единственная причина: переезд ИДЁТ, а поставка привезла поколение
    AmneziaWG дальше его цели. Разреши — и профили размажутся по трём
    интерфейсам, а мигрировать такое нечем. Поколение поставки читается из
    метаданных или тела выпуска, то есть ДО скачивания.

    Без аргумента — про экран «Обновления»: цель под потолком есть → ничего
    не блокировано (она и предлагается); нет — но выше потолка что-то лежит
    → причина, почему до него не дотянуться."""
    if release is None:
        if su.p.hooks.update_next() is not None:
            return None
        kw: dict[str, Any] = {}
        if su.p.hooks.gated():                        # кэш метаданных — тот же, сеть — ноль лишних
            kw = {"meta_cache": _cache.meta_cache(su)}
        try:                                          # без потолка
            release = su.p.github.next_release(**kw)
        except UpdateError:
            return None
    if release is None:
        return None
    running = False
    try:
        running = bool(su.p.hooks.migration_running())
    except Exception:                                 # noqa: BLE001
        running = False                               # роль без переезда
    if not running:
        return None                                   # переезда нет — ничто не блокирует (поколение не читаем)
    if not su.p.generation.blocks_update(release.awg_generation(), running):
        return None
    return Blocked(why=GENERATION, tag=release.tag, generation=su.p.generation.target_generation(),
                   release_generation=release.awg_generation())


def gate(peers: Optional[Iterable[UpdatePeer]] = None) -> Optional[Callable[[tuple[int, ...]], bool]]:
    """peer(need) для выбора ступени или None — условий нет: все из peers,
    кто держит (fresh), не ниже need."""
    if peers is None:
        return None
    hard = [p for p in peers if p.fresh]
    return lambda need: all(p.meets(need) for p in hard)


def skipped(su: SelfUpdate) -> list[tuple[str, str]]:
    """[(тег, причина)] выпусков новее установленного, которые не
    рассматриваются: метаданные не прочитаны. По сохранённому списку
    последней проверки, без сети."""
    releases = _cache.cached_releases(su)
    installed = parse_version(su.p.conf.installed())
    if releases is None or installed is None:
        return []
    return [(r.tag, r.skip_reason()) for r in su.p.github.skipped(installed, releases)]
