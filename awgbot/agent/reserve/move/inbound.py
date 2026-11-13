"""
inbound.py — часть пакета reserve (см. __init__): «пользователи основы у меня» —
сторона резерва: автомат приёма, такт процесса открытия, зона, обслуживание;
`go_req`/`go` основы — в inbound_go, возврат (`back_req`, handback, `evict`) — в
inbound_back.

Автомат в `rsv_in` (`state`: idle | taking | serving | releasing | relay).
Такт (`reserve_in_tick`, 3 с) читает ход процесса открытия
(`/run/awg-bot/rsv/open.status`), состояние зоны и локального канала с
гостем и отдаёт действия runtime: `("send", вид, тело)`,
`("guest", команда, тело)` — боту основы по локальному каналу, `("fw",)` —
перерисовать файервол хоста; администратору — события очереди.

Переезд кнопкой (`go_req{gen, kind}`; предусловия — `reserve_open_block`:
зона свободна, мои пользователи здесь, готовность, направление, пакет):
пересылка хвоста прошлого возврата уступает (`_relay_yield`; её записи
conntrack сбрасывает такт на `clone_up` — `relay_flush`),
`open.status = launching`, хранилище гостя монтирует бот (у хоста), процесс
открытия временным юнитом с песочницей у службы хоста (openproc,
`zone.open_start`; вход — JSON файлом у службы хоста, процесс ждёт вторую
строку; запись DNS меняет основа; env резерва закрыт, каталог данных подменён
пустым — виден только guest.pkg, `AWG_BOT_ENV=/dev/null`) → процесс выпускает
разовую пару X25519, шаг `eph` → `open_eph{gen, eph, oid}` основе (повтор раз
в 10 с) → `go{sealed, oid}` — конверт с `K` второй строкой (`zone.open_send`,
файлом рядом со входом): бот резерва `K` не
видит ни в канале, ни в памяти (`k` открытым в `go` принимается только от
основы без `seal1`) → `clone_up` →
`up` основе (повтор раз в 30 с, пока идёт подъём) → `released{реплика}` →
гость стоп, `rep.bin`, гость старт (он подхватит реплику; не вышло — срыв),
отметка `tg_take` → `tg_taken` от гостя → `taken` основе, serving, Т-РУ4. С
журналом (`pkg3`, journal) гость открыт по снимку и событиям основы и следует
за ней: `released{epoch, last}` уходит ему без перезапуска (handover), он
догоняет и ставит вебхук сам; основа с `released` опоздала — `takeover`.
Такт проверяет код завершения процесса: кончился без `done`/`fail` — срыв
сразу, хвост stderr (rsvopen.err) — в причину; ни юнита, ни хода (хост
перезагрузился) или срок открытия записан в другой загрузке хоста — срыв
сразу, причина — перезапуск резерва. После `done` у taking есть
срок: аварийный путь ждёт `tg_taken` TAKEN_WAIT_S (не дождался, а запись уже
сменил процесс — зона остаётся, serving без бота, захват повторяется:
inbound_tgwait), путь с K основы (кнопка и
просьба кворума) — `released` DONE_BUTTON_WAIT_S; основа с `released` опоздала и не на связи — `tg_take`
гостю сам (`tg_take_forced`), ещё TAKEN_WAIT_S, иначе срыв (взял — её `back`
гостя не снимает, inbound_back). Запись уже сменил процесс открытия — любой срыв
зону не снимает (одно правило в `_take_fail`, inbound_keep: доделать или
перезапустить открытие). Исход смены записи неизвестен (шаг-намерение `record_try`
без итога: процесс погиб, ответ провайдера не дошёл) — тоже: факт у авторитетного
сервера ждут процесс или бот до предела провайдера (inbound_recwait), подтвердилась
— как по `done`, нет — прежний срыв. Иначе отказ процесса —
один раз под замком: `down{причина}`, юнит открытия стоп, зона снята, шлюзам
— `state{idle, reason}` (шлюз, отдавший точку ключа кворума, говорит своему
админу «переезд не состоялся», Т-РА5), отметка `fail_at` (пауза после срыва,
opening FAIL_DAMPER_S), не `ended_auto`. Зона снята мимо бота (фаза зоны idle
при моём serving) — idle без отметки автоматического переезда: паузы
`min_interval_minutes` нет; пакет остаётся — кандидат кворума вправе открыть
снова сразу (процесс возьмёт `rep.bin`, если он новее пакета). Пока taking,
serving или releasing — новый пакет не принимается (package: «зона занята»).

Возврат: `back_req` → гостю `stop` (открытие ещё шло — юнит стоп) →
`replica` (гость молчит 90 с — `rep.bin`) → `released` основе (releasing;
повторный `back_req` — та же реплика из `rep.bin` снова; зоны нет — `rep.bin`
с диска или `released` без реплики); с журналом вместо реплики — последние
записи гостя и его `released{epoch, last}` (гостя нет — его журнал данных с
диска, handover). Дальше `back` основы — пересылка хвоста, учёт, `relay`,
`--wipe`, `wiped`, Т-РУ5 и relay до срока или тишины — inbound_back. `evict` —
просьба вернуть пользователей по кнопке у резерва.
"""
from __future__ import annotations

import time

from awgbot.common import livestep

from awgbot.agent.reserve.move.inbound_keep import EPISODE_RESET
from awgbot.agent.reserve.move.inbound_recwait import REC_GRACE_S, REC_STEPS
from awgbot.agent.reserve.opening import codewin
from awgbot.proto import events as ev
import logging
from typing import Any

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
tg_prepare: Any = None                              # awgbot.runtime.tgexec.prepare — «принимать можно» операцией модуля канала
_LOCK: Any = None                                   # awgbot.domain.services.reserve.state._LOCK
timeutil: Any = None                                # awgbot.util.timeutil
compat: Any = None                                  # awgbot.domain.services.reserve.compat — в момент вызова
rsvzone: Any = None                                 # awgbot.infra.rsvzone — в момент вызова
ReserveInboundMixin: Any = None                     # прежний класс-примесь: собирает прежний путь

OPEN_WAIT_S = 35 * 60            # процесс открытия: факт записи ≤ 30 мин
EPH_RESEND_S = 10                # `open_eph` основе — повтор, пока процесс ждёт конверт
TAKEN_WAIT_S = 10 * 60          # после done: гость должен поднять бота и поставить вебхук
DONE_BUTTON_WAIT_S = 1800 + 300 + 120   # кнопка: основе на запись (30 мин) и передачу бота (5 мин) с запасом
REPLICA_WAIT_S = 90              # реплика от гостя после stop
# шаги процесса открытия после сборки ключа основы (tools/rsvopen): по ним резерв говорит основе, что её
# ключ мог стать ему известен (`st.exposed`); отказ до сборки процесс помечает полем итога `pre_m`
# (код не подошёл или не проверен) — CODE_PRE_M лишь запас для итога без поля (прежний процесс)
M_STEPS = frozenset({"m", "k", "parts", "journal", "store", "clone_up", "record_try", "record_wait", "record_set",
                     "record_fact", "done"})
# шаги после подъёма клона: основе — `up` (повтор раз в 30 с), пользователи могли прийти на клон
UP_STEPS = ("clone_up", "record_try", "record_wait", "record_set", "record_fact", "done")
CODE_PRE_M = ("аварийный код", "пакета нет", "пакет:", "нет ни точек", "точка не того вида")
# причина срыва приёма, когда процесс открытия прервала перезагрузка этого сервера
REBOOT_REASON = "прервано перезапуском резерва"


def open_fail_pre_m(st: dict) -> bool | None:
    """Признак «отказ до сборки M» из итога процесса (open.status): None — поля нет."""
    v = st.get("pre_m")
    return None if v is None else str(v) == "1"

def _inn(self) -> dict:
    return self.rsv_get("rsv_in")

def _in_step(self, step: str, **fields) -> dict:
    return self.rsv_update("rsv_in", step=step, step_at=timeutil.now_iso(), **fields)

# ── такт: процесс открытия (go_req и go основы — inbound_go) ────────────
def reserve_in_tick(self) -> list[tuple]:
    """Такт автомата «пользователи основы у меня»."""
    if not self.reserve_paired():
        self._open_secret_drop()                          # пара снята посреди приёма: точки и код — прочь с ней
        return []
    inn = self._inn()
    state = str(inn.get("state") or "idle")
    if state != "taking":
        self._open_secret_drop()                          # вход открытия по точкам или коду — только пока приём
    if state == "taking":
        return self._tick_taking(inn)
    if state == "serving":
        return self._tick_serving(inn)
    if state == "releasing":
        return self._tick_releasing(inn)
    if state == "relay":
        return self._tick_relay(inn)
    return []

def _tick_taking(self, inn: dict) -> list[tuple]:
    if inn.get("relaunch"):
        return self._tick_relaunch(inn)                   # запись здесь, клона нет — перезапуск по сроку
    if inn.get("rec_wait"):
        return self._tick_rec_unknown(inn)                # исход смены записи неизвестен, процесса нет — жду факта сам
    st = rsvzone.open_status()
    inn = self._rec_observe(inn, st)
    # открытие, которое по факту записи доделал я (процесс погиб посреди неизвестного, inbound_recwait), — как done
    step = "done" if inn.get("rec_done") else str(st.get("step") or "")
    actions: list[tuple] = self._rec_wait_notes(inn, step)   # процесс ждёт факта (record_wait) или дождался
    gap: tuple[int, int] | None = None                    # разрыв журнала у базы гостя — сказать с действиями такта
    if step in M_STEPS and str(inn.get("by") or "") == "code":
        self.reserve_exposed_mark("code")                 # код подошёл: ключ основы собран — основе отметка
    if step == "fail":
        return actions + self._take_fail(str(st.get("reason") or "процесс открытия отказал"), pre_m=open_fail_pre_m(st))
    if step != "done":
        rc, tail = self._rsvopen_exit()                   # юнит не стартовал (226) или процесс убит (OOM): сразу, не через 35 мин
        if rc is not None:
            # итог мог лечь между чтением open.status и кодом завершения (done и выход с кодом 0) —
            # решает перечитанный итог, а не код
            st = rsvzone.open_status()
            inn = self._rec_observe(inn, st)
            step = str(st.get("step") or "")
            if step == "fail":
                return actions + self._take_fail(str(st.get("reason") or "процесс открытия отказал"),
                                                 pre_m=open_fail_pre_m(st))
            if step != "done":
                return actions + self._take_fail(f"процесс открытия завершился без итога (код {rc})" + (f": {tail}" if tail else ""))
        elif not st.get("step") and self._rsvopen_gone():
            # ни хода процесса (open.status — в /run), ни юнита у службы хоста: хост перезагрузился посреди
            # приёма — процесса нет и не будет, ждать срок незачем. Запуск этим процессом агента всегда
            # начинается записью «launching», так что пустой ход до запуска сюда не попадает
            return actions + self._take_fail(REBOOT_REASON)
    now = time.monotonic()
    if step in REC_STEPS and self._rec_unknown(inn) and inn.get("rec_until") and \
            livestep.mono_expired(float(inn.get("rec_until") or 0) + REC_GRACE_S, now, boot=self._host_boot(),
                                  mark_boot=inn.get("rec_boot")):
        # процесс жив, а итога смены записи нет дольше предела — ожидание факта веду я
        return actions + self._take_fail(f"таймаут инициализации: сервис не подтвердил смену DNS-записи за "
                                         f"{max(1, int(inn.get('rec_limit') or 0) // 60)} мин")
    if step == "eph" and inn.get("sealed") and not inn.get("k_passed") and livestep.mono_due(inn.get("eph_sent"), now, EPH_RESEND_S):
        # процесс ждёт конверт: разовый ключ — основе (повтор, пока ждёт: сессия могла оборваться)
        self.rsv_update("rsv_in", eph_sent=now)
        actions.append(("send", "open_eph", {"gen": int(inn.get("gen") or 0), "eph": str(st.get("eph") or ""),
                                             "oid": str(st.get("oid") or "")}))
    if step in UP_STEPS and not inn.get("up_sent"):
        self.rsv_update("rsv_in", up_sent=True, up_resent=now, clone_at=timeutil.now_iso())
        jgap, jlost = int(st.get("jgap") or 0), int(st.get("jlost") or 0)
        if jgap or jlost:
            # база гостя собрана не по всему журналу (порча записи, дыра): его решения с этого места
            # основа примет поверх своих — ей об этом скажет st, админу резерва — здесь
            log.warning("резерв: база гостя открыта с разрывом журнала основы: не прочитано событий: %d, "
                        "не применено изменений: %d",
                        jgap, jlost)
            self.rsv_update("rsv_in", jgap=jgap, jlost=jlost)
            gap = (jgap, jlost)
        jtail, jbtail, jggap = (int(st.get(k) or 0) for k in ("jtail", "jbtail", "jggap"))
        if jtail or jbtail or jggap:
            # правила эпох при сборке базы гостя: хвост гостя он переносит сам после старта, хвост основы
            # придёт от неё, разрыв журнала гостя — его записи с этого места не взяты
            log.warning("резерв: база гостя открыта по журналу: записей гостя отложено к переносу: %d, событий "
                        "основы не применено (её хвост): %d, записей гостя за разрывом не взято: %d",
                        jtail, jbtail, jggap)
        zst = rsvzone.state()
        if zst.get("ifaces") and not zst.get("netmap"):
            # вывод --take процесс открытия не пересказывает — факт и причина из состояния зоны
            why = {"kernel": "ядро или nft не приняли NETMAP",
                   "pool": "в пуле reserve.zone_pool нет свободного блока или подсети клонов в него не влезают",
                   "bad_pool": "пул reserve.zone_pool не разобран"}.get(str(zst.get("netmap_why") or ""),
                                                                         "причина не записана")
            log.warning("резерв: NETMAP подсетей клонов не применён (%s) — устройства основы выходят одним адресом "
                        "зоны, CAKE делит загрузку по назначению", why)
        elif zst.get("netmap") and zst.get("netmap_miss"):
            log.warning("резерв: NETMAP не на все клоны — без блока: %s (подсеть не влезает в пул "
                        "reserve.zone_pool или свободного блока нет); их устройства выходят одним адресом зоны, "
                        "CAKE делит загрузку по назначению", zst["netmap_miss"])
        actions += [("send", "up", self._word_oid(inn)), ("fw",)]
        # записи conntrack по портам клонов — прочь на каждом clone_up: файервол уже без DNAT хвоста (fw выше),
        # порты клонов — в состоянии зоны. Запись с DNAT на основу живёт и после снятия правила, пока по ней
        # идут пакеты (keepalive устройства, проба шлюза к клону — раз в 15 с): не только хвост, уступивший
        # этому открытию (relay_flush_due), но и кончившийся раньше по тишине или сроку, и правило, оставшееся
        # в таблице хоста от прошлого запуска бота, — рукопожатия и пробы по тем же 5-кортежам уходили бы на
        # основу, а не на новый клон (стенд: пробы шлюзов к клону — на A, гость без большинства «да»)
        if inn.get("relay_flush_due"):
            self.rsv_update("rsv_in", relay_flush_due=False)
        actions.append(("relay_flush",))
    elif step in UP_STEPS and livestep.mono_due(inn.get("up_resent"), now, 30):
        self.rsv_update("rsv_in", up_resent=now)          # сессия могла оборваться в секунду clone_up — повтор, основа дубли не берёт
        actions.append(("send", "up", self._word_oid(inn)))
    if step == "done" and not inn.get("served"):
        # факт записи (аварийный путь) или открытие без записи (кнопка: запись меняет основа)
        try:
            rsvzone.serve(self._webhook_port())
        except rsvzone.ZoneError as e:
            return self._take_fail(f"зона не приняла режим serve: {e}")
        self.rsv_update("rsv_in", served=True, done_mono=now)
        actions.append(("fw",))
        if hasattr(self, "reserve_tg_pool_refresh_soon"):
            self.reserve_tg_pool_refresh_soon(5)         # свежие анонсы — до первого вебхука
    if step == "done":
        self._open_gap_tell(gap)
        return actions + self._tick_done_wait(inn, now)
    boot = self._host_boot()
    if livestep.mono_expired(inn.get("deadline"), now, boot=boot, mark_boot=inn.get("deadline_boot")):
        # срок записан в другой загрузке хоста — процесс прервала перезагрузка, а не 35 минут
        if livestep.mono_boot_lost(inn.get("deadline_boot"), boot):
            return self._take_fail(REBOOT_REASON)
        return self._take_fail("процесс открытия не завершился за 35 минут")
    self._open_gap_tell(gap)
    return actions

def _open_gap_tell(self, gap: tuple[int, int] | None) -> None:
    """Разрыв журнала у базы гостя — администратору резерва, только вместе с действиями такта, который
    его увидел: такт, кончившийся срывом приёма (его действия — срыва), о разрыве молчит, как прежде,
    когда строка шла в перечне его действий (отметка `up_sent` уже стоит — второй раз не скажется)."""
    if gap is not None:
        self.agent.events.emit(ev.evt_reserveJournal_open_gap, "",
                               {"peer": self.reserve_peer_name(), "gap": gap[0], "lost": gap[1]})

def _tick_done_wait(self, inn: dict, now: float) -> list[tuple]:
    """После done у taking есть срок: аварийный путь ждёт `tg_taken` гостя
    (бот основы поднялся и поставил вебхук), путь с K основы — `released` основы.
    Гость не стартовал или не взял Telegram — отказ с причиной, а если запись уже
    сменил процесс открытия — VPN остаётся, захват повторяется (`_take_fail` →
    inbound_keep → inbound_tgwait); основа с
    `released` опоздала и мертва для меня — Telegram берёт гость (клон уже
    несёт пользователей), жива — отказ."""
    done_at = inn.get("done_mono")
    if not done_at:
        self.rsv_update("rsv_in", done_mono=now)
        return []
    waited = livestep.mono_since(done_at, now)
    # ветку ожидания выбирает тот, кто меняет запись: по K основы (кнопка и просьба кворума
    # dead | rf) — основа, Telegram отдаст её released; по точкам и коду — процесс открытия сам
    if not self._in_by_k(inn):
        if waited < TAKEN_WAIT_S:
            return []
        why = ("гость не поднялся (юнит гостя не активен)" if not rsvzone.guest_unit_active()
               else "гость не взял право отвечать (вебхук не поставлен)")
        return self._take_fail(why)                       # запись сменил процесс — зона остаётся (inbound_keep)
    if waited < DONE_BUTTON_WAIT_S:
        return []
    if not inn.get("replica_at") and self.reserve_peer_seen() == "down" and not inn.get("tg_take_forced"):
        # основа умерла между up и released: клон несёт пользователей — пусть гость заберёт и Telegram
        log.warning("резерв: основа не отдала released и не на связи — гость берёт Telegram сам")
        self.rsv_update("rsv_in", tg_take_forced=True)
        try:
            tg_prepare(self)
        except OSError as e:
            return self._take_fail(f"отметка tg_take не записана: {e}")
        return [("guest", "takeover", {})]                # с журналом: эпоха — гостю (он следовал за основой)
    if inn.get("tg_take_forced") and waited < DONE_BUTTON_WAIT_S + TAKEN_WAIT_S:
        return []
    return self._take_fail("основа не передала бота (released) в срок")

def _webhook_port(self) -> int:
    return int(rsvzone.guest_json(rsvzone.WEBHOOK_FILE).get("port") or 0)

def _take_fail(self, reason: str, pre_m: bool | None = None, *, keep: bool = True,
               rec_back: bool = False) -> list[tuple]:
    """Срыв приёма — один раз: обработчик кода и такт видят один и тот же fail. Отметка
    «срыв идёт» — в памяти процесса, не в `rsv_in`: процесс, убитый посреди срыва, оставил бы
    её в базе, и после старта taking стоял бы навсегда (каждый срыв — «уже идёт»); новый
    процесс срыв просто доделывает (юнит стоп, снятие и стирание зоны идемпотентны).
    Запись уже сменил процесс открытия — зону не снимать (`keep`, inbound_keep): одно правило
    для всех причин. Процесс начал смену записи (`record_try`), а исход не известен — тоже не
    снимать: факт ждёт бот до предела провайдера (`_take_rec_wait`, inbound_recwait).
    `rec_back` — основа жива, запись вернёт она (поле `rec` в `down`).
    `pre_m` — признак процесса «отказ до сборки M» (open.status); None — поля нет."""
    with _LOCK:
        inn = self._inn()
        if str(inn.get("state") or "") != "taking" or self.__dict__.get("_rsv_take_failing"):
            return []
        self.__dict__["_rsv_take_failing"] = True
    try:
        if keep and self._rec_moved(self._inn()):
            return self._take_keep(reason)
        if keep and self._rec_unknown(self._inn()):
            return self._take_rec_wait(reason)            # исход смены записи неизвестен — жду факта (inbound_recwait)
        return self._take_fail_do(reason, pre_m, rec_back=rec_back)
    finally:
        self.__dict__.pop("_rsv_take_failing", None)

def _take_fail_do(self, reason: str, pre_m: bool | None = None, rec_back: bool = False) -> list[tuple]:
    name = self.reserve_peer_name()
    extra: list[tuple] = []
    if pre_m is None:
        pre_m = reason.startswith(CODE_PRE_M)             # итог без поля или причина не от процесса — по тексту
    if str(self._inn().get("by") or "") == "code" and not pre_m:
        self.reserve_exposed_mark("code")                 # срыв после сборки ключа (или неизвестно где) — ключ мог быть у меня
    if str(self._inn().get("kind") or "") == "code" and hasattr(self, "reserve_code_failed"):
        extra = self.reserve_code_failed(reason)             # Н4: не подошёл — окно снова открыто
    try:
        self._rsvopen_stop()
    except Exception as e:                                # noqa: BLE001
        log.info("резерв: юнит процесса открытия не остановлен: %s", e)
    log.warning("резерв: пользователей «%s» не принял: %s", name, reason)
    for fn in (rsvzone.teardown, rsvzone.wipe):
        try:
            fn()
        except rsvzone.ZoneError as e:
            log.warning("резерв: зона после отказа: %s", e)
    # ended_auto — только после состоявшегося переезда; после срыва — короткий демпфер (fail_at);
    # failing=False — снять отметку, оставленную в базе прежним выпуском
    self.reserve_set_in("idle", step="", reason=reason, ended_auto=False, fail_at=timeutil.now_iso(), failing=False,
                        **EPISODE_RESET)
    self._open_secret_drop()
    self._relay_restore()                                 # пересылка хвоста, уступившая открытию, — обратно
    gw_word = self.reserve_gw_state_actions(force=True, reason=reason) if hasattr(self, "reserve_gw_state_actions") else []
    if not codewin.answered_here(self):
        self.agent.events.emit(ev.evt_reserveSwitch_hosting_failed, "aborted", {"peer": name, "reason": reason})
    return [("send", "down", {"reason": reason[:120], **({"rec": True} if rec_back else {})}), ("fw",)] + extra + gw_word

# ── реплика и право отвечать (переезд кнопкой) ──────────────────────────
def reserve_released_store(self, blob: bytes) -> list[tuple]:
    """`released` от основы (кнопка): реплика → rep.bin, перезапуск бота
    основы (подхватит её на старте), отметка «ставь вебхук»."""
    inn = self._inn()
    if str(inn.get("state") or "") != "taking":
        log.info("резерв: released вне приёма — пропущен")
        return []
    try:
        # гость — стоп ДО записи реплики: его снимок раз в 30 с иначе мог бы перезаписать финальную
        stopped, why = rsvzone.guest_stop()
        if not stopped:
            raise OSError(f"гость не остановлен: {why}")
        rsvzone.guest_put("rep.bin", blob)
        tg_prepare(self)
        # гость подхватит реплику на старте, а она несёт базу основы на момент передачи — больше
        # ушедшей в пакете: хранилище и потолок памяти юнита — по ней, а не по устаревшему размеру
        rsvzone.guest_fit()
        ok, why = rsvzone.guest_start()
        if not ok:
            raise OSError(why)
    except OSError as e:
        log.warning("резерв: реплика не положена гостю: %s", e)
        return self._take_fail(f"реплика не положена боту основы: {e}")   # гость остановлен — ждать нечего
    self.rsv_update("rsv_in", replica_at=timeutil.now_iso())
    return []

def _word_oid(self, inn: dict) -> dict:
    """Тело `up`/`taken`: id открытия (ret1) — основа сверит его со своим и не примет
    запоздалое слово прошлого эпизода; без ключа от основы (аварийный путь) оid нет."""
    oid = str(inn.get("oid") or "")
    return {"oid": oid} if oid and compat.peer_can(self.reserve_peer_state(), "ret1") else {}

def reserve_guest_tg_taken(self) -> list[tuple]:
    """Гость поставил вебхук: `taken` основе, serving, Т-РУ4. Режим serve зоны (вход
    вебхука) включает такт на `done`; слово пришло раньше (такт не дошёл до serve:
    итог лёг после чтения open.status, такт сорвался) — serve здесь, тем же путём, что
    у такта: без него Telegram до гостя не достучится, а serving с отметкой `served`
    повтора уже не дал бы. Отказ serve — срыв такта (запись сменил процесс — зона
    остаётся, serve повторяет inbound_keep). В serving `served` — как есть: serve, не
    вставший после смены записи (`serve_due`), повторяет такт."""
    inn = self._inn()
    if str(inn.get("state") or "") not in ("taking", "serving") or inn.get("tg_taken"):
        return []
    pre: list[tuple] = []
    if str(inn.get("state") or "") == "taking" and not inn.get("served"):
        pre = self._tg_taken_serve()
        inn = self._inn()
        if str(inn.get("state") or "") not in ("taking", "serving") or inn.get("tg_taken"):
            return pre                                    # срыв снял зону — гостя больше нет
    with _LOCK:
        self.reserve_set_in("serving", kind=str(inn.get("kind") or "button"), gen=int(inn.get("gen") or 0),
                            tg_taken=True, served=bool(inn.get("served")), taken_at=timeutil.now_iso(), step="",
                            tg_wait="", **({"keep_k": ""} if str(inn.get("keep_k") or "") == "tg" else {}))
    self._open_secret_drop()
    name = self.reserve_peer_name()
    log.info("резерв: пользователи и бот «%s» у меня", name)
    how = str(inn.get("kind") or "button")
    # с какого момента основа лежит; не известен (открытие без своих отметок) — момент взятия
    started = {"peer": name, "since": str(inn.get("dead_since") or inn.get("open_started") or "") or timeutil.now_iso()}
    if how == "button":
        self.agent.events.emit(ev.evt_reserveSwitch_hosting_started, "button", started)
    elif how == "rf":
        self.agent.events.emit(ev.evt_reserveSwitch_hosting_started, "rf", started)
    elif how == "code":
        self.agent.events.emit(ev.evt_reserveSwitch_hosting_started, "code", started)
    else:                                                 # вид не из перечня — слова аварийного приёма
        self.agent.events.emit(ev.evt_reserveSwitch_hosting_started, "dead", started)
    return pre + [("send", "taken", self._word_oid(inn)), ("fw",)]

def _tg_taken_serve(self) -> list[tuple]:
    """Режим serve зоны до перехода в serving по `tg_taken` (такт его ещё не включил)."""
    log.info("резерв: вебхук гостя стоит раньше режима serve зоны — включаю serve")
    try:
        rsvzone.serve(self._webhook_port())
    except rsvzone.ZoneError as e:
        return self._take_fail(f"зона не приняла режим serve: {e}")
    self.rsv_update("rsv_in", served=True)
    if hasattr(self, "reserve_tg_pool_refresh_soon"):
        self.reserve_tg_pool_refresh_soon(5)             # свежие анонсы — до первого вебхука
    return []

def _tick_serving(self, inn: dict) -> list[tuple]:
    """Зона снята мимо бота (`awg-bot reserve teardown`, перезагрузка хоста): состояние
    idle без паузы кворуму, шлюзам основы — idle, админу — итог; пакет и ключи кворума остаются."""
    phase = str(rsvzone.state().get("phase") or "")
    if phase in ("serving", "taking"):
        if str(inn.get("keep_k") or "") == "record" or inn.get("serve_due"):
            return self._tick_keep(inn)                   # запись здесь, приём сорвался — доделать (inbound_keep)
        return [] if inn.get("tg_taken") else self._tick_tg_wait(inn)   # VPN здесь без бота — повтор захвата
    name = self.reserve_peer_name()
    log.warning("резерв: зона в состоянии %s, а я считаю serving — пользователей «%s» больше не несу", phase or "idle", name)
    # пакет и ключи кворума не трогаем: основа может быть всё ещё мертва — кандидат кворума откроет
    # снова (по точкам или по коду), процесс возьмёт `rep.bin`, если он новее пакета
    with _LOCK:
        self.reserve_set_in("idle", step="", reason="зона снята", ended_auto=False)   # кворум откроет снова без паузы
    self.agent.events.emit(ev.evt_reserveSwitch_hosting_failed, "zone_gone", {"peer": name})
    actions: list[tuple] = [("fw",)]
    if hasattr(self, "reserve_gw_state_actions"):
        actions += self.reserve_gw_state_actions(force=True)
    return actions
