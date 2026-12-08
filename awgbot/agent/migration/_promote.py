"""_promote.py — второй интерфейс становится основным, перезапуск службы, шаги старта после него.

Без смены основного переезд заканчивался бы наполовину: пиры жили бы на новом интерфейсе, а каждое новое
устройство рождалось бы на старом — на параметрах, ради ухода от которых всё затевалось (при смене поколения —
на ядре, которое вот-вот перестанет обслуживаться). Основной интерфейс называют настройки `peers`
(`iface_promote`), а читаются они на старте: службе нужен перезапуск — его назначает модуль сам своим тактом через
`RESTART_AFTER_S` (`unit.restart`). До перезапуска отметка «ждёт
перезапуска» держит выдачу устройств (`devices.Relocation`) и замер живости прежнего основного (`peers.Window`).

Сборки модуля ядра прежних тегов убираются при повышении и только при смене поколения (как в выпуске 4.2.0). Первый
старт после перезапуска снимает отметку, гасит прежний основной (его роль у `peers` — `old`: сменой ролей он стал
таким при повышении; окном переезда он не считается) и говорит администратору, какой интерфейс стал основным. Любой старт процесса после
завершения — и есть перезапуск: настройки перечитаны.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.migration import _state
from awgbot.agent.migration._ctx import Ctx
from awgbot.agent.migration._view import main, window
from awgbot.agent.migration.jobs import RESTART_JOB
from awgbot.agent.migration.model import RESTART_AFTER_S
from awgbot.agent.peers.model import Iface
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import IfName, Moment

log = logging.getLogger("awgbot.agent.migration")


@dataclass(frozen=True)
class Promoted:
    iface: str
    restart_at: Moment
    generation_next: bool


def promote(c: Ctx, win: Iface) -> Promoted | None:
    """Все пары закрыты, переезд выключен: окно — основным. Порт нового интерфейса не прочитан (отказ `peers`) —
    основной не меняется, интерфейс окна остаётся поднятым. `None` — не повышен."""
    old = str(main(c).name)
    new = str(win.name)
    try:
        c.peers.iface_promote(IfName(new))
    except (ApiError, HostRefused) as e:
        log.warning("переезд: %s не стал основным — основной интерфейс не меняется: %s", new, e)
        return None
    # DNS пользователей: адрес двойников становится адресом всех, адрес подсети прежнего — с резолвера прочь
    try:
        c.resolver.moving_promote(IfName(old))
    except (ApiError, HostRefused) as e:
        log.warning("переезд: DNS пользователей не переписан: %s", e)
    next_gen = _generation(c)
    at = c.clock.after(RESTART_AFTER_S)
    with c.store.tx():
        c.store.restart_put(new, str(at))
    c.timer.after(RESTART_JOB, RESTART_AFTER_S)
    log.info("переезд: основным интерфейсом станет %s — перезапуск службы в %s", new, at)
    return Promoted(iface=new, restart_at=at, generation_next=next_gen)


def _generation(c: Ctx) -> bool:
    """Переезд сменой ядра — применённое поколение поднимается до цели, идентификатор протокола установки — до
    поколения поставки (он вморожен в ссылки: такими рождаются все следующие устройства); цель снимается, сборки
    модуля ядра прежних тегов убираются (их держали, пока старый интерфейс обслуживал людей; без смены поколения
    убирать нечего). Ответ — ядро ещё более нового поколения ждёт следующего переезда. Отказ службы хоста — строка
    журнала: переезд к этому шагу уже состоялся."""
    s = _state.supply(c)
    try:
        g = c.host.awg_gen()
        target = _state.driven_target(g)
        if target is not None:
            c.host.awg_gen_put(target, None)
            if s.protocol_id:
                c.configs.protocol_put(s.protocol_id)
            applied = target
        else:
            if g.target is not None:
                c.host.awg_gen_put(int(g.applied), None)
            applied = int(g.applied)
    except (ApiError, HostRefused) as e:
        log.warning("переезд: поколение AmneziaWG в файле хоста не записано: %s", e)
        return False
    if target is not None:
        _prune(c)
    return bool(s.generation) and int(s.generation) > applied


def _prune(c: Ctx) -> None:
    try:
        ran = c.host.awg_prune()
        if ran.end != "ok":
            log.warning("переезд: сборки ядра прежних тегов не убраны (%s): %s", ran.why or ran.end, ran.text)
    except HostRefused as e:
        log.warning("переезд: уборка сборок ядра не запущена: %s", e)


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
    основным; прежний основной гаснет и уходит с записями на нём (`retire_old`; не вышло — строка `old` у
    `peers` стоит, повторяют старт и такт наблюдения; окном переезда он не числится и до гашения)."""
    iface = c.store.restart()
    if iface:
        fields: dict[str, object] = {"interface": iface}
        try:
            users = c.resolver.users()
            if users.mode == "private" and users.dns1:
                fields["dns"] = str(users.dns1)          # DNS пользователей — свой резолвер
        except (ApiError, HostRefused) as e:
            log.info("переезд: резолвер пользователей не прочитан: %s", e)
        with c.store.tx():
            c.store.restart_put("", "")
            c.events.emit(ev.evt_migration_promoted, "", fields)
    retire_old(c)


def retire_old(c: Ctx) -> None:
    """Прежний основной после повышения (строка `old` у `peers`): погасить (гашение повторяемо — и после обрыва
    дальше, и после отказа снятия с автозагрузки), затем снять адрес резолвера его подсети ещё раз (отказ снятия на финале иначе остался бы
    навсегда), записи, оставшиеся на нём, — `devices.forget` (пира нет — интерфейса нет), и последней — строку
    (`peers.iface_drop`). Гашение отказало — повтор тактом, резолвер не трогается; обрыв или отказ на записях —
    строка стоит, повтор доснимет записи. До перезапуска (отметка ожидания стоит) не трогается — процесс ещё
    считает его основным."""
    if c.store.restart():
        return
    for one in c.peers.ifaces():
        if one.role != "old":
            continue
        name = one.name
        try:
            # повторяемая: опущенный, но не снятый с автозагрузки интерфейс поднялся бы после перезагрузки
            c.peers.iface_retire(name)
        except (ApiError, HostRefused) as e:
            log.warning("переезд: прежний интерфейс %s не погашен (повтор — тактом): %s", name, e)
            continue
        try:
            c.resolver.moving_promote(name)
        except (ApiError, HostRefused) as e:
            log.warning("переезд: адрес резолвера прежнего интерфейса %s не снят: %s", name, e)
        try:
            for d in c.devices.all():
                if str(d.iface) == str(name):
                    c.devices.forget(d.id)
                    log.info("переезд: запись устройства %s ушла с прежним интерфейсом %s", d.id, name)
            c.peers.iface_drop(name)
        except Exception as e:                              # noqa: BLE001 — такт наблюдения идёт дальше
            log.warning("переезд: записи прежнего интерфейса %s сняты не все (повтор — тактом): %s", name, e)


def needed(c: Ctx) -> None:
    """Шаг старта: поставка несёт поколение новее основного интерфейса, переезд не идёт, а второй интерфейс уже
    поднят — напомнить, что переезд можно начинать (на каждом старте, как в 4.2.0). Окна нет — молчит: его поднимает
    такт `migration.prepare`, он и скажет итог."""
    if _state.running(c) or window(c) is None:
        return
    g = _state.generation(c)
    if g.pending:
        c.events.emit(ev.evt_migration_needed, "ready", {"generation": g.target, "applied": g.applied})


__all__ = ["Promoted", "after_restart", "needed", "promote", "restart_tick"]
