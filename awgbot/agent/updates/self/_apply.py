"""_apply.py — ступень обновления, итог после перезапуска, перезапуск своей
службы, уборка снимка данных прежней версии, заглушка уведомлений и окна в чате.

Перед запуском установщика пишется `update_pending`: на следующем старте
итог сверит фактическую версию. Порядок ступени — отказы действий над хостом,
поколение, архив, пауза кворума, отметка ожидания, установка; установщик не
запустился — отметка снимается. Установщик запустился и отказал до остановки
службы (метка `update-first-failed` в каталоге данных) — отметка снимается на
следующем старте без итога: его неудачу назвал процесс, ждавший ступень.

Снимок данных прежней версии: обновление через версию совместимости снимает
его; после фиксации он держится 7 дней, срок считает и снимок убирает
установщик (`awg-bot __prev_data_sweep` у службы хоста). Не узнать — строка в
журнал: следующий такт спросит снова.
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Callable, Optional

from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.updates.fleet._common import ReserveRefused
from awgbot.agent.updates.github.release import UpdateError, parse_version
from awgbot.agent.updates.model import AWAY, HOSTING, WAITING, PrevSwept
from awgbot.agent.updates.self import _target
from awgbot.agent.updates.self._common import (DEFAULT_NOTE, MUTE_KEY, PENDING_KEY, REPORTS_KEY, REPORTS_MAX,
                                               RESTART_WAIT_KEY, SCHEDULE_KEY, BlockedError, Confirmed, log)
from awgbot.agent.updates.self._ports import GitHub, SettingsWriteFailed
from awgbot.proto import events as ev

if TYPE_CHECKING:
    from awgbot.agent.updates.self.ops import SelfUpdate

Install = Callable[..., None]


# ── заглушка уведомлений и расписание ────────────────────────────────────────

def muted(su: SelfUpdate) -> bool:
    return su.kv.get_state(MUTE_KEY) == "1"


def mute(su: SelfUpdate) -> None:
    """Выключить автоуведомления и стартовую проверку об обновлениях.
    Ручная проверка продолжает работать."""
    su.kv.set_state(MUTE_KEY, "1")


def unmute(su: SelfUpdate) -> None:
    su.kv.set_state(MUTE_KEY, "0")


def normalize_schedule(su: SelfUpdate) -> bool:
    """Расписания «никогда» нет ни у одной роли — проверка идёт всегда ради
    строки «доступна». Прежнее never (старый conf, правка руками) → «месяц» и
    выключенные уведомления. Одно место на старт обеих ролей и на открытие
    раздела; планировщик never не знает вовсе. Была ли перезапись."""
    if str(su.p.settings.get(SCHEDULE_KEY, "day")).lower() != "never":
        return False
    try:
        su.p.settings.set_value(SCHEDULE_KEY, "month")
    except SettingsWriteFailed as e:
        log.warning("updates.poll_schedule=never не переписано: %s", e)
    mute(su)
    return True


# ── ступень ──────────────────────────────────────────────────────────────────

def clear_pending(su: SelfUpdate) -> None:
    """Обновление не взлетело до апдейтера — снять флаг, иначе следующий
    старт принесёт ложное «не применилось»."""
    su.kv.set_state(PENDING_KEY, "")


def refuse_host(su: SelfUpdate) -> None:
    """Отказы действий над хостом со стороны пары серверов — `ReserveRefused`: код
    того отказчика, что сработал (данные договора), и его отказ словами — текстом
    исключения, как прежде."""
    r = su.p.reserve
    try:
        r.refuse_if_away()
    except ServiceError as e:
        raise ReserveRefused({"why": AWAY if r.away() else HOSTING, "peer": r.peer()}, e) from None
    try:
        r.refuse_if_waiting()                  # ждём правки бота на резерве или свой хвост
    except ServiceError as e:
        raise ReserveRefused({"why": WAITING, "wait": "tail" if r.tail_blocks() else "journal", "peer": r.peer()},
                             e) from None


def apply_update(su: SelfUpdate, release: Any, *, hold: object = "") -> None:
    """Скачать ассет, сверить sha256 и запустить апдейтер (он остановит и
    заменит сервис); `UpdateError` пробрасывается — сервис остаётся жив.
    Поколение — кодом (`BlockedError` с `Blocked`), слова строит прежний слой."""
    refuse_host(su)
    blocked = _target.blocked(su, release)
    if blocked is not None:
        raise BlockedError(blocked)
    install_step(su, release, hold=hold, install=su.p.github.apply)


def install_step(su: SelfUpdate, release: Any, *, hold: object, install: Install) -> None:
    """Архив, пауза кворума, отметка ожидания, установка; не запустилась —
    отметка прочь. `hold` — шаг набора: прежние код и окружение держатся до
    фиксации или отката всего набора; значение — id хода или команды."""
    blob = su.p.github.download_asset(release)
    # кворум: плановая пауза лидера — после скачивания ассета, за секунды до остановки:
    # пауза, объявленная до скачивания, тянулась всё время скачивания при живом ответчике
    su.p.reserve.pause_sync()
    su.kv.set_state(PENDING_KEY, release.tag)
    # sha256 ассета — апдейтеру: совпал с архивом — версия и digest в
    # installed-digest, бот на старте перенесёт их в базу (метки установки)
    try:
        # архив и его подпись — службе хоста: она проверяет и запускает апдейтер
        install(blob, hold=hold, sha256=str(getattr(release, "sha256", "") or ""), sig=getattr(blob, "sig", b""))
    except BaseException:
        # апдейтер не запустился (архив не принят, sha256, отказ юнита) — флаг
        # снять: иначе следующий перезапуск по любой причине принёс бы
        # администратору ложное «не обновился до X»
        clear_pending(su)
        raise


# ── итог после перезапуска ───────────────────────────────────────────────────

def confirm(su: SelfUpdate) -> Optional[Confirmed]:
    """Стартовая сверка результата: было ли запущено обновление
    (`update_pending`) — итог один раз, флаг стирается; иначе None. Сравнение
    семантическое (v1.1.1 == 1.1.1). Свой итог роли (шаг набора) — по её
    ответу; список изменений установленного — только для обычного итога."""
    db = su.kv
    pending = db.get_state(PENDING_KEY)
    # метка установщика, отказавшего до остановки службы, — снимается на каждом старте
    early = su.p.marks.first_failed_take()
    if not pending:
        return None
    db.set_state(PENDING_KEY, "")
    if early is not None:
        # Отметка ожидания итога — о том установщике: служба тогда не
        # перезапускалась, и неудачу ступени уже назвал процесс, который её ждал
        # (шаг набора, ответ шлюза серверу). Этот старт — по другой причине, и
        # «не обновился до …» через дни был бы вторым и запоздалым итогом.
        log.info("обновление до %s не встало: установщик отказал до остановки службы (v%s) — итог назван тогда же",
                 pending, early or "?")
        return None
    want = parse_version(pending)
    have = parse_version(su.p.conf.installed())
    ok = want is not None and want == have
    note = su.p.hooks.applied_note(pending, ok)
    if note is not DEFAULT_NOTE:
        return Confirmed(pending=pending, ok=ok, note=note, changes="")
    return Confirmed(pending=pending, ok=ok, note=DEFAULT_NOTE,
                     changes=su.p.github.release_body(pending) if ok else "")


# ── уборка снимка данных прежней версии ──────────────────────────────────────

def sweep(github: GitHub, events: Emitter | None = None) -> PrevSwept:
    """Такт уборки: убран ли снимок этим вызовом. Убран — событие администратору
    в `events` (без звука: команды возврата больше нет; версия данных снимка — без
    буквы v, как её пишет каталог; не записана — без неё). Отказ службы хоста
    гасится здесь (журнал)."""
    try:
        got = github.prev_sweep()
    except UpdateError as e:
        log.warning("снимок данных прежней версии: уборка по сроку не прошла — повтор следующим тактом: %s", e)
        return PrevSwept(dropped=False, version="")
    if got.state != "dropped":
        return PrevSwept(dropped=False, version="")
    log.info("снимок данных прежней версии %s убран по сроку", got.version or "(версия не записана)")
    if events is not None:
        version = str(got.version or "").strip().removeprefix("v")
        events.emit(ev.evt_softwareUpdate_prev_data_dropped, "", {"version": version} if version else {})
    return PrevSwept(dropped=True, version=got.version)


# ── окна в чате за бота ──────────────────────────────────────────────────────
# Окна обновления с кнопкой «В меню» — история, а не один id. Финишеров в
# цепочке ступеней несколько, между ними бывают «не применилось» и «не
# удалось» с той же кнопкой. Снимать по одному предыдущему id значит оставлять
# живые кнопки на всём, что выпало из цепочки; снимаем у всех.

def reports_put(su: SelfUpdate, chat_id: int, message_id: int) -> None:
    db = su.kv
    ids = db.get_list(REPORTS_KEY)
    ids = [x for x in ids if x != [chat_id, message_id]]
    ids = (ids + [[chat_id, message_id]])[-REPORTS_MAX:]
    db.set_state(REPORTS_KEY, json.dumps(ids))


def reports_pop(su: SelfUpdate) -> list[tuple[Any, ...]]:
    """[(chat_id, message_id), …] всех запомненных окон; история очищается."""
    db = su.kv
    ids = db.get_list(REPORTS_KEY)
    db.set_state(REPORTS_KEY, "[]")
    return [tuple(x) for x in ids if isinstance(x, list) and len(x) == 2]


def restart_wait_put(su: SelfUpdate, chat_id: int, message_id: int) -> None:
    """Сообщение «бот перезапускается»: новый процесс подменит его панелью. Без
    этого обещание «вернётся через несколько секунд» исполнить было некому."""
    su.kv.set_state(RESTART_WAIT_KEY, f"{chat_id}:{message_id}")


def restart_wait_peek(su: SelfUpdate) -> bool:
    """Обещание «бот перезапускается» стоит — без снятия (перезапуск уже в пути).
    Признак — любое непустое значение, как его спрашивал прежний слой прямым чтением:
    разобрать обещание и снять его — дело нового процесса (restart_wait_pop)."""
    return bool(su.kv.get_state(RESTART_WAIT_KEY))


def restart_wait_pop(su: SelfUpdate) -> Optional[tuple[int, int]]:
    """(chat_id, message_id) обещания или None. Одноразово: повторный старт
    не должен переписывать давно отработавшее сообщение."""
    db = su.kv
    raw = db.get_state(RESTART_WAIT_KEY)
    if not raw:
        return None
    db.set_state(RESTART_WAIT_KEY, "")
    try:
        chat_s, msg_s = raw.split(":", 1)
        return int(chat_s), int(msg_s)
    except ValueError:
        return None
