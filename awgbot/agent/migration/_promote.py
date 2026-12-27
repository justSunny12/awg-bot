"""_promote.py — второй интерфейс становится основным, перезапуск службы, шаги старта после него.

Без смены основного переезд заканчивался бы наполовину: пиры жили бы на новом интерфейсе, а каждое новое
устройство рождалось бы на старом — на параметрах, ради ухода от которых всё затевалось (при смене поколения —
на ядре, которое вот-вот перестанет обслуживаться). Основной интерфейс называют настройки `peers`
(`iface_promote`), а читаются они на старте: службе нужен перезапуск — его назначает модуль сам своим тактом через
`RESTART_AFTER_S` (`unit.restart`). До перезапуска отметка «ждёт
перезапуска» держит выдачу устройств (`devices.Relocation`) и замер живости прежнего основного (`peers.Window`).

Сборки модуля ядра прежних тегов убираются при повышении и только при смене поколения (как в выпуске 4.2.0) — после
записи поколения в файл хоста (`_gen`). Первый
старт после перезапуска снимает отметку, гасит прежний основной (его роль у `peers` — `old`: сменой ролей он стал
таким при повышении; окном переезда он не считается) и говорит администратору, какой интерфейс стал основным. Любой старт процесса после
завершения — и есть перезапуск: настройки перечитаны.

Уборка прежнего основного идёт по порядку: настройки основного догнали строку `main` → адрес резолвера его подсети
снят → интерфейс погашен → записи на нём сняты → строка прочь. Настройки первыми: скрипты хоста читают их из файла, и
погашенный прежний при настройках, всё ещё называющих его основным, оставил бы хост без основного. Резолвер — до
гашения: погашенный интерфейс с адресом, который резолвер ещё слушает, может не дать ему подняться. Отказ снятия
адреса гашение не держит (как в выпуске 4.2.0): держит только записи и строку — по строке повтор найдёт прежний.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable, Final

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.migration import _gen, _state
from awgbot.agent.migration._ctx import Ctx
from awgbot.agent.migration._view import main, migratable, pairs, window
from awgbot.agent.migration.jobs import RESTART_JOB
from awgbot.agent.migration.model import RESTART_AFTER_S
from awgbot.agent.peers.model import Iface
from awgbot.core.host.model import AwgGen
from awgbot.proto import events as ev
from awgbot.proto import events_load
from awgbot.proto.errors import ApiError
from awgbot.proto.types import IfName, Moment

log = logging.getLogger("awgbot.agent.migration")

# Стойкий отказ гашения прежнего основного или снятия адреса резолвера его подсети (до починки руками) иначе
# повторял бы весь шаг каждым тактом наблюдения: гашение, чтения и правку резолвера, строки журнала. Первые повторы —
# тактом (сбой бывает мимолётным), дальше — не раньше срока, нарастающего до последнего; удача сбрасывает серию
OLD_RETRY_FREE: Final = 3                               # отказов подряд, после которых повтор — не каждым тактом
OLD_RETRY_GAP_S: Final = (60, 300, 900, 1800)


@dataclass(frozen=True)
class Promoted:
    iface: str
    restart_at: Moment
    generation_next: bool


@dataclass(frozen=True)
class Left:
    """Повышения нет: после закрытия пар на прежнем основном есть записи, которым двойник положен, — номера в
    форме `Finished.failed` (двойник незакрытой пары, запись без двойника)."""
    ids: list[int]


class _Unsettled(Exception):
    def __init__(self, ids: list[int]) -> None:
        super().__init__(ids)
        self.ids = ids


def _unsettled(c: Ctx, new: str) -> list[int]:
    """Записи без двойника на новом основном — по базе, в транзакции повышения: незакрытые пары (номер двойника) и
    записи, которым двойник положен, а его нет (номер записи). Рождение на основном в своей транзакции сверяет
    отметку ожидания перезапуска (`devices`), так что запись либо уже видна здесь, либо родиться не сможет."""
    p = pairs(c)
    twinless = [int(d.id) for d in migratable(c, p, new) if int(d.id) not in p.twins]
    return sorted(twinless) + [t for _, t in sorted(p.twins.items())]


def promote(c: Ctx, win: Iface) -> Promoted | Left | None:
    """Все пары закрыты: переезд выключается, окно — основным. Намерение — первым, одной транзакцией с выключением:
    отметка ожидания перезапуска (с этого коммита выдача устройств держится — окна, в которое устройство рождалось
    бы на уходящем интерфейсе без двойника, нет) и, при переезде сменой ядра, отметка недописанного поколения. В той
    же транзакции, после записи отметок (замок записи уже взят — рождение не встанет между сверкой и коммитом), —
    сверка по базе: запись, родившаяся на прежнем основном после плана завершения, без двойника на новом погасла бы
    вместе с ним; есть такие — транзакция откатывается, повышения нет, ответ — `Left` с их номерами. Затем
    `iface_promote`, перезапуск, хвост. Файл поколения не прочитан — повышения нет: «не узнать» — не «переезд
    кнопкой», а повышение без поколения оставило бы основным интерфейс, о котором файл хоста врёт. Отказ
    `iface_promote` снимает обе отметки. Интерфейс окна в обоих случаях остаётся поднятым. `None` — не повышен.
    Постороннее исключение `iface_promote` уходит наружу, но отметки сходятся с фактом `peers`: основным стал новый —
    перезапуск назначен (без него выдача устройств держалась бы до перезапуска руками), не стал — обе прочь."""
    old = str(main(c).name)
    new = str(win.name)
    s = _state.supply(c)
    try:
        g = c.host.awg_gen()
    except (ApiError, HostRefused) as e:
        with c.store.tx():
            _off(c)
        log.warning("переезд: файл поколения не прочитан — %s не стал основным: %s", new, e)
        return None
    target = _state.driven_target(g)
    at = c.clock.after(RESTART_AFTER_S)
    try:
        # замок записи — с первой строки: сверка ниже не должна зависеть от того, что первым в транзакции стоит запись
        with c.store.tx(immediate=True):
            _off(c)
            c.store.restart_put(new, str(at))
            if target is not None:
                c.store.gen_due_put(target, s.protocol_id or "")
            left = _unsettled(c, new)
            if left:
                raise _Unsettled(left)
    except _Unsettled as e:
        log.warning("переезд: на прежнем основном есть записи без двойника на %s — повышения нет, их доберёт "
                    "повтор завершения: %s", new, e.ids)
        return Left(e.ids)
    try:
        c.peers.iface_promote(IfName(new))
    except Exception as e:
        if _became_main(c, new):
            _restart_later(c, new, str(at))
            raise
        try:
            with c.store.tx():
                c.store.restart_put("", "")
                c.store.gen_due_put(None)
        except Exception:
            # отметки не сняты — без перезапуска выдача держалась бы до перезапуска руками; его разберёт шаг старта
            _restart_later(c, new, str(at))
            raise
        if not isinstance(e, (ApiError, HostRefused)):
            raise
        log.warning("переезд: %s не стал основным — основной интерфейс не меняется: %s", new, e)
        return None
    _restart_later(c, new, str(at))
    _tail(c, old, g, target)
    # следующий переезд ждёт поставка новее поколения, которым основной стал, — а не того, что успело лечь в файл
    applied = target if target is not None else int(g.applied)
    return Promoted(iface=new, restart_at=at, generation_next=bool(s.generation) and int(s.generation) > applied)


def _became_main(c: Ctx, new: str) -> bool:
    """Стал ли интерфейс основным у `peers` (без службы хоста). Не узнать — «может быть»: отметки остаются, а
    перезапуск разберёт оба исхода шагом старта."""
    try:
        names = c.peers.iface_names()
    except Exception as e:                                  # noqa: BLE001 — решает шаг старта после перезапуска
        log.warning("переезд: стал ли %s основным, не узнать — решит перезапуск: %s", new, e)
        return True
    return bool(names) and str(names[0]) == new


def _restart_later(c: Ctx, new: str, at: str) -> None:
    c.tail.old = True
    c.timer.after(RESTART_JOB, RESTART_AFTER_S)
    log.info("переезд: основным интерфейсом станет %s — перезапуск службы в %s", new, at)


def alone(what: str, fn: Callable[[], object]) -> None:
    """Шаг доводки сам по себе: отказ любого рода — строка журнала, следующие шаги идут (повышение уже
    состоялось, отказ одного шага не должен ни отменять другие, ни отдавать отказ завершения)."""
    try:
        fn()
    except Exception as e:                                  # noqa: BLE001 — шаг повторят старт или такт
        log.warning("переезд: %s — отказ, повтор позже: %s", what, e)


def _off(c: Ctx) -> None:
    c.store.running_put(False)
    c.store.cohort_drop()


def _tail(c: Ctx, old: str, g: AwgGen, target: int | None) -> None:
    """Хвост повышения — каждый шаг сам по себе, отказ любого рода — строка журнала: переезд к этому шагу уже
    состоялся, и завершение отвечает успехом."""
    # DNS пользователей: адрес двойников становится адресом всех, адрес подсети прежнего — с резолвера прочь
    # отказ бывает и после записи настроек (адрес подсети прежнего не снят) — «не переписан» было бы неправдой
    alone("перевод DNS пользователей не доведён", lambda: c.resolver.moving_promote(IfName(old)))
    if target is not None:
        # поколение основного — до цели, идентификатор протокола установки — до поколения поставки (он вморожен в
        # ссылки: такими рождаются все следующие устройства); не вышло — доведут старт, такт и подготовка
        alone("запись поколения", lambda: _gen.tail(c))
        return
    if g.target is not None:
        # залежалая цель у переезда кнопкой — прочь: поколение основного не меняется
        alone("залежалая цель поколения AmneziaWG не снята", lambda: c.host.awg_gen_put(int(g.applied), None))


def restart_tick(c: Ctx) -> None:
    """Такт `migration.restart`: приказ службе хоста. Не принят — повтор через срок."""
    if not c.store.restart():
        return
    try:
        c.host.restart()
    except HostRefused as e:
        log.warning("переезд: перезапуск службы не принят — повтор через %s с: %s", RESTART_AFTER_S, e)
        c.timer.after(RESTART_JOB, RESTART_AFTER_S)


def after_restart(c: Ctx) -> None:
    """Шаг старта: перезапуск после завершения состоялся — отметка прочь, администратору — какой интерфейс стал
    основным. Отметка стоит, а основной — не он (процесс остановился между отметками и `iface_promote`): обе отметки
    прочь, события нет — окно осталось подготовленным, следующие включение и завершение повысят его. Затем доводки:
    недописанное поколение (`_gen`), прежний основной гаснет и уходит с записями на нём (`retire_old`; не вышло —
    строка `old` у `peers` стоит, повторяют старт и такт наблюдения; окном переезда он не числится и до гашения)."""
    # доводки — первыми в памяти: сбой посреди шага не должен оставить такт без них на всю жизнь процесса (лишнее —
    # одно чтение отметки первым тактом, доводка флаг гасит)
    c.tail.gen = c.tail.old = c.tail.decide = True
    alone("исход завершения не разобран", lambda: decide(c))
    if c.tail.tell is not None:
        alone("слово о повышении", lambda: tell(c))
    alone("запись поколения", lambda: _gen.tail(c))
    alone("гашение прежнего основного", lambda: retire_old(c))


def decide(c: Ctx) -> None:
    """Разбор отметки ожидания перезапуска: основной — тот, что в ней, — слово о повышении (`tell`); не он — обе
    отметки прочь без слова. Сбой — повторяет такт наблюдения по памяти (`Tail.decide`), а не перезапуск: стойкий
    сбой дал бы петлю перезапусков, а отметка до разбора держит выдачу устройств."""
    iface = c.store.restart()
    if iface:
        names = c.peers.iface_names()                   # основной первым — без службы хоста
        if names and str(names[0]) == iface:
            got: list[str] = []

            def dns() -> None:
                users = c.resolver.users()
                if users.mode == "private" and users.dns1:
                    got.append(str(users.dns1))          # DNS пользователей — свой резолвер
            # адрес DNS — украшение слова: его отказ не должен держать отметку (выдача устройств ждёт её снятия)
            alone("резолвер пользователей не прочитан", dns)
            gone: list[str] = []

            def former() -> None:
                gone.extend(str(i.name) for i in c.peers.former() if str(i.name) != iface)
            # имя прежнего — тоже украшение слова: без него слово уходит без имени
            alone("прежний основной не прочитан", former)
            c.tail.tell = (iface, got[0] if got else "", gone[0] if gone else "")
        else:
            with c.store.tx():
                c.store.restart_put("", "")
                c.store.gen_due_put(None)
            log.warning("переезд: %s основным не стал (остановка посреди завершения) — окно остаётся, повысят "
                        "следующие включение и завершение", iface)
    c.tail.decide = False


def tell(c: Ctx) -> None:
    """«Интерфейс стал основным» и снятие ожидания перезапуска — одной транзакцией: слово одно, отметка уходит с ним.
    Транзакция не прошла — повторяет такт наблюдения по памяти (`Tail.tell`), а не перезапуск: стойкий сбой дал бы
    петлю перезапусков."""
    if c.tail.tell is None:
        return
    iface, dns, former = c.tail.tell
    fields: dict[str, object] = {"interface": iface}
    if dns:
        fields["dns"] = dns
    if former:
        fields["former"] = former
    with c.store.tx():
        c.store.restart_put("", "")
        c.events.emit(ev.evt_migration_promoted, "", fields)
    c.tail.tell = None


def retire_old(c: Ctx) -> None:
    """Прежний основной после повышения (строка `old` у `peers`), по порядку: настройки основного дописаны
    (`peers.main_settle`; не дописаны — прежний не трогается: скрипты хоста читают их из файла), адрес резолвера его
    подсети снят ещё раз (отказ снятия на финале иначе остался бы навсегда), интерфейс погашен (гашение повторяемо —
    и после обрыва дальше, и после отказа снятия с автозагрузки), записи, оставшиеся на нём, — `devices.forget` (пира
    нет — интерфейса нет), и последней — строка (`peers.iface_drop`). Снятие адреса отказало — гашение всё равно
    идёт, а записи и строка стоят: переезд не доведён, повтор тактом снимет адрес и доснимет их; гашение отказало —
    повтор тактом; обрыв или отказ на записях — строка стоит, повтор доснимет записи. До перезапуска (отметка
    ожидания стоит) не трогается — процесс ещё считает его основным. Осталось ли что доводить, помнит процесс
    (`Tail.old`): такт в покое сюда не заходит. Отказы подряд — серия: после `OLD_RETRY_FREE` повтор ждёт срока из
    `OLD_RETRY_GAP_S`, строка журнала — раз на серию для каждого шага (повторы — отладочной), удача сбрасывает
    серию. Погашенный этим процессом повтор не гасит заново (`Tail.old_gone`)."""
    if c.store.restart():
        return
    if c.tail.old_at and not c.clock.passed(c.tail.old_at):
        return
    former = c.peers.former()
    left = bool(former) and not _settled(c, former)
    for one in [] if left else former:
        left = _retire_one(c, one.name) or left
    c.tail.old = left
    if not left:
        c.tail.old_fails, c.tail.old_at = 0, ""
        c.tail.old_said.clear()
        return
    c.tail.old_fails += 1
    if c.tail.old_fails >= OLD_RETRY_FREE:
        gaps = OLD_RETRY_GAP_S
        c.tail.old_at = str(c.clock.after(gaps[min(c.tail.old_fails - OLD_RETRY_FREE, len(gaps) - 1)]))


def _settled(c: Ctx, former: list[Iface]) -> bool:
    """Настройки основного догнали строку `main`: без них погашенный прежний остался бы основным в файле настроек."""
    try:
        if c.peers.main_settle():
            return True
        why: object = "запись настроек не удалась"
    except (ApiError, HostRefused) as e:
        why = e
    _missed(c, "settings", "переезд: настройки основного интерфейса не дописаны — прежний %s не гасится (повтор "
                           "позже): %s", ", ".join(str(i.name) for i in former), why)
    return False


def _retire_one(c: Ctx, name: IfName) -> bool:
    """Шаги уборки одного прежнего основного после настроек; `True` — что-то осталось на повтор."""
    left = False
    try:
        # снятый этим процессом адрес не снимается заново, пока повтор ждёт гашения: каждое снятие читает состояние
        # резолвера у службы хоста, а вернуть адрес прежнего некому — он вышел из интерфейсов сервера
        if str(name) not in c.tail.old_dns:
            c.resolver.moving_promote(name)
            c.tail.old_dns.add(str(name))
    except (ApiError, HostRefused, OSError) as e:
        # DNS пользователей не переведён — переезд не доведён: строка прежнего стоит (резолвер находит его через
        # `peers.former`, и без строки повтор было бы не позвать), записи на нём не снимаются; гашение идёт
        _missed(c, f"dns {name}", "переезд: адрес резолвера прежнего интерфейса %s не снят (повтор позже): %s",
                name, e)
        left = True
    if str(name) not in c.tail.old_gone:
        try:
            # повторяемая: опущенный, но не снятый с автозагрузки интерфейс поднялся бы после перезагрузки
            c.peers.iface_retire(name)
        except (ApiError, HostRefused) as e:
            _missed(c, f"retire {name}", "переезд: прежний интерфейс %s не погашен (повтор позже): %s", name, e)
            return True
        c.tail.old_gone.add(str(name))
    if left:
        return True
    try:
        for d in c.devices.all():
            if str(d.iface) == str(name):
                c.devices.forget(d.id)
                log.info("переезд: запись устройства %s ушла с прежним интерфейсом %s", d.id, name)
        c.peers.iface_drop(name)
        # имя свободно: следующий переезд может вернуть его прежним основным, и того гасить заново
        c.tail.old_gone.discard(str(name))
        c.tail.old_dns.discard(str(name))
    except Exception as e:                                  # noqa: BLE001 — такт наблюдения идёт дальше
        _missed(c, f"records {name}", "переезд: записи прежнего интерфейса %s сняты не все (повтор позже): %s",
                name, e)
        return True
    return False


def _missed(c: Ctx, key: str, what: str, *args: object) -> None:
    """Отказ шага доводки прежнего основного: предупреждение — первый раз в серии, повторы — отладочной строкой."""
    if key in c.tail.old_said:
        log.debug(what, *args)
        return
    c.tail.old_said.add(key)
    log.warning(what, *args)


def needed(c: Ctx) -> None:
    """Шаг старта: поставка несёт поколение новее основного интерфейса, переезд не идёт, а второй интерфейс уже
    поднят — напомнить, что переезд можно начинать (на каждом старте, как в 4.2.0). Окна нет — молчит: его поднимает
    такт `migration.prepare`, он и скажет итог. Поставка уже не новее (сторож вернул прежний код, а окно осталось) —
    ждущее в очереди слово прежнего кода снимается: начать переезд эта поставка не даст."""
    if _state.running(c) or window(c) is None:
        return
    g = _state.generation(c)
    if g.pending:
        c.events.emit(ev.evt_migration_needed, "ready", {"generation": g.target, "applied": g.applied})
    else:
        c.events.withdraw(events_load.thread_key(ev.evt_migration_needed, "ready"))


__all__ = ["OLD_RETRY_FREE", "OLD_RETRY_GAP_S", "Left", "Promoted", "after_restart", "alone", "decide", "tell", "needed", "promote", "restart_tick"]
