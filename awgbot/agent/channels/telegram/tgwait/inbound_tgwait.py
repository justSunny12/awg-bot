"""
inbound_tgwait.py — часть пакета reserve (см. __init__): «пользователи основы у
меня» — VPN у меня, а бот основы здесь Telegram не взял (вынесено из inbound).

Аварийный путь (открытие по точкам кворума или по коду): процесс открытия сам
сменил запись DNS (`done` без `record=skipped`) — пользователи уже идут на клон.
Срыв по боту (гость не поднялся, вебхук не поставлен за TAKEN_WAIT_S) зону больше
не снимает (общее правило срыва после смены записи — inbound_keep): снять её —
оставить пользователей на адресе, где клона нет, из-за Telegram. Состояние — serving без `tg_taken` (`tg_wait` — причина), админу
резерва — уведомление; такт serving раз в TG_RETRY_S (± 40 %) повторяет захват:
отметка `tg_take` на месте, юнит гостя — снова, если не активен (вебхук гость
ставит сам, пока отметка есть). Гость взял — `tg_taken`, Т-РУ4 обычным путём.
Зону снимает только `back` основы (запись она вернёт сама) или снятие мимо бота
(`awg-bot reserve teardown` — такт serving видит фазу зоны). Срыв без смены записи
(`record=skipped`) и путь с K основы — как прежде, `_take_fail`.

Слово гостю «ставить ли вебхук» (`tg{go, foreign}` по локальному каналу, на hello и по
смене — reserve_guest_tg_view; решение одно — reserve_guest_webhook_hold_why): без него
гость вебхук не ставит, и отметка `tg_take` на диске сама по себе — больше не право (гость после рестарта иначе отнимал бы Telegram у
основы, которая его уже забрала). `go` — пользователи у меня (taking | serving), факт
передачи бота (отметка `tg_take`, `released` журнала, принудительный захват, вебхук уже
был у гостя) и основа Telegram не забирала: её живой `st` после начала эпизода не говорит
`home`/`returning`, её `taken` в этом эпизоде не приходил, гость не сказал «вебхук не
здесь» (`webhook_foreign`, в том числе отметкой с прошлого запуска в hello).

`st.in_tg` основе: `forced` — гость держит Telegram по принудительному захвату
(основа не отдала бота и пропала), `wait` — VPN здесь, бота нет; основа по `forced`
на сроке шага переезда уходит в away, а не в срыв (outbound_forced).
"""
from __future__ import annotations

import time

from awgbot.common import config
from awgbot.common import backoff, livestep

from awgbot.agent.kernel.transit import Notification
from awgbot.proto import events as ev
import logging
from typing import Any

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
tg_prepare: Any = None                              # awgbot.runtime.tgexec.prepare — «принимать можно» операцией модуля канала
_LOCK: Any = None                                   # awgbot.domain.services.reserve.state._LOCK
timeutil: Any = None                                # awgbot.util.timeutil
rn: Any = None                                      # awgbot.domain.notices.reserve — в момент вызова
rsvzone: Any = None                                 # awgbot.infra.rsvzone — в момент вызова
ReserveInboundTgWaitMixin: Any = None               # прежний класс-примесь: собирает прежний путь

TG_RETRY_S = 60                   # повтор захвата Telegram гостем, пока VPN здесь без бота


def _take_keep_vpn(self, reason: str, mark: dict | None = None) -> list[tuple]:
    """Срыв по боту после смены записи процессом открытия (inbound_keep `_take_keep`: клоны
    стоят, факт записи и serve есть): зона остаётся, serving без `tg_taken`; один раз под
    замком (такт и обработчик слова гостя — разные потоки). Админу резерва — громко."""
    now = time.monotonic()
    with _LOCK:
        inn = self._inn()
        if str(inn.get("state") or "") != "taking" or inn.get("tg_taken"):
            return []
        self.reserve_set_in("serving", kind=str(inn.get("kind") or ""), gen=int(inn.get("gen") or 0),
                            tg_taken=False, served=True, tg_wait=str(reason)[:200], tg_retry_mono=now,
                            taken_at=timeutil.now_iso(), step="", keep_k="tg", keep_told="tg", relaunch=False,
                            **(mark or {"keep_why": str(reason)[:200], "keep_at": timeutil.now_iso(),
                                        "keep_at_ts": time.time()}))
    self._open_secret_drop()
    name = self.reserve_peer_name()
    log.warning("резерв: пользователи «%s» у меня (запись уже здесь), а бот основы Telegram не взял: %s — "
                "зона остаётся, захват повторяю", name, reason)
    return [("fw",), ("notify", [Notification(tg_id=int(config.ADMIN_ID), force_sound=True,
                                              text=rn.hosting_without_bot(name, reason),
                                              kind=ev.evt_channel_guest_not_answering)])]

def _tick_tg_wait(self, inn: dict) -> list[tuple]:
    """serving без `tg_taken`: раз в TG_RETRY_S ± 40 % — отметка `tg_take` на месте и юнит
    гостя, если не активен; вебхук гость ставит сам, `tg_taken` уведёт в обычный serving."""
    now = time.monotonic()
    if not livestep.mono_due(inn.get("tg_retry_mono"), now, backoff.jitter(TG_RETRY_S)):
        return []
    self.rsv_update("rsv_in", tg_retry_mono=now)
    try:
        if not rsvzone.TG_TAKE_FILE.exists():
            tg_prepare(self)
    except OSError as e:
        log.warning("резерв: отметка tg_take для бота основы не записана: %s", e)
    if rsvzone.guest_unit_active():
        return []
    try:
        rsvzone.guest_fit()                               # потолок памяти — по базе, с которой гость стартует сейчас
        ok, why = rsvzone.guest_start()                   # сброс прежнего отказа и старт — у core
        if not ok:
            raise OSError(why)
        log.info("резерв: гость запущен снова — ставить вебхук")
    except OSError as e:
        log.warning("резерв: гость не запустился: %s", e)
    return []

def reserve_in_tg(self) -> str:
    """`st.in_tg`: forced — гость держит Telegram по принудительному захвату, wait — VPN
    здесь без бота; иначе пусто."""
    inn = self._inn()
    if str(inn.get("state") or "") != "serving":
        return ""
    if not inn.get("tg_taken"):
        return "wait"
    return "forced" if inn.get("tg_take_forced") else ""

def reserve_guest_tg_view(self) -> dict:
    """`tg{go, foreign}` гостю (локальный канал: hello гостя — его старт и перезапуск — и по
    смене на такте переезда): `go` — решение reserve_guest_webhook_hold_why, другого пути
    у слова нет; `foreign` — я знаю, что вебхук был не у гостя (Telegram у основы): гость с
    такой отметкой без этого знания не ставит."""
    inn = self._inn()
    why = self.reserve_guest_webhook_hold_why(inn)
    if self.__dict__.get("_rsv_guest_tg_why") != why:
        self.__dict__["_rsv_guest_tg_why"] = why
        if why and str(inn.get("state") or "") in ("taking", "serving"):
            log.info("резерв: боту основы у меня вебхук не ставить — %s", why)
        elif not why:
            log.info("резерв: боту основы у меня — ставить вебхук")
    # основа отдала Telegram после пульта (`pult_back`) — я знаю, что вебхук был не у гостя, и всё же
    # отдаю его сюда: гость с отметкой «вебхук не здесь» без этого знания не поставил бы
    # …но только пока гость эту постановку не подтвердил: отметка пульта живёт до нового открытия, и
    # с ней гость после перезапуска пропускал бы сверку вебхука с Telegram, даже когда основа позже
    # забрала бота другим путём
    # то же после «✍️ Вернуть запись гостю» (`rearm_tg`, journal/handover): Telegram ему возвращает кнопка
    back = str(inn.get("pult_back") or "")
    rearm = bool(inn.get("rearm_tg")) and str(inn.get("state") or "") == "serving"
    return {"go": not why,
            "foreign": bool(inn.get("webhook_foreign") or (back and back != str(inn.get("pult_retaken") or ""))
                            or rearm)}

def reserve_guest_webhook_hold_why(self, inn: dict | None = None) -> str:
    """Единственное решение бота резерва «можно ли гостю (боту основы у меня) ставить
    вебхук»: пусто — можно, иначе причина запрета. Через него идёт слово `tg{go}` на
    каждом пути — старт гостя и его перезапуск (hello), смена на такте, переподключение
    канала. Можно, когда пользователи основы у меня (taking | serving), бот мне передан
    (отметка `tg_take` — факт записи или released реплики, `released` журнала,
    принудительный захват, вебхук уже был у гостя) и основа Telegram не забирала: гость
    не говорил «вебхук не здесь», её `taken` в этом эпизоде не приходил, её живой `st`
    после начала эпизода не `home`/`returning`, пульт не у неё (`st.tg_pult` без её `pult_back` —
    pult/peer). Новое условие запрета — сюда же."""
    inn = self._inn() if inn is None else inn
    if str(inn.get("state") or "") not in ("taking", "serving"):
        return "пользователей основы у меня нет"
    if not (rsvzone.TG_TAKE_FILE.exists() or inn.get("jrn_released") or inn.get("tg_take_forced")
            or inn.get("tg_taken")):
        return "бот основы ещё не передан"
    why = self.reserve_pult_hold_why(inn)                 # пульт у основы: Telegram её бота у неё (pult/peer)
    if why:
        return why
    if inn.get("webhook_foreign"):
        return "гость сказал «вебхук не здесь» — Telegram у основы"
    if inn.get("peer_tg_taken"):
        return "основа сказала taken — Telegram у неё"
    peer = self.reserve_peer_state()
    if str(peer.get("out") or "") in ("home", "returning") and self._peer_alive(peer) \
            and str(peer.get("at") or "") > str(inn.get("open_started") or ""):   # st до начала эпизода — о прошлом
        return f"основа на связи и {peer.get('out')} — Telegram у неё"
    return ""

def reserve_peer_tg_taken_in(self) -> None:
    """`taken` основы, пока её пользователи у меня (возврат: она забрала Telegram) — гостю
    вебхук больше не ставить до конца эпизода."""
    if str(self._inn().get("state") or "") in ("taking", "serving", "releasing") and not self._inn().get("peer_tg_taken"):
        self.rsv_update("rsv_in", peer_tg_taken=timeutil.now_iso())
        log.info("резерв: «%s» забрала Telegram (taken) — её боту у меня вебхук не ставить",
                 self.reserve_peer_name())
