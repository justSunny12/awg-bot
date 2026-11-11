"""
outbound_return.py — часть пакета reserve (см. __init__): возврат пользователей с
резерва на стороне основы (выделено из outbound: там переезд кнопкой и away).

returning/back_req → `released{реплика}` → merge (merge_ops) → restart →
take_tg (`deleteWebhook`, поллинг) → record_back (запись → свой адрес, факт)
→ `back` → relay (`relay{until}`, `wiped`) → home с новым `K`. С журналом
(journal/handover) реплики и слияния нет: `released{epoch, last}` → догон
(`jrn_back`, `reserve_jrn_back_tick`) → сразу take_tg; отчёт Т-РУ5б — сводка
эпохи. Рычаг «вернуть без резерва» (резерв не на связи): запись на себя,
Telegram забирается (deleteWebhook не прошёл — повтор раз в минуту, ~5 мин
отказов — уведомление), реплика вольётся по выходу резерва на связь (await_merge)
— или не вольётся (резерв вернулся пустым); с журналом вместо реплики — правки
бота на резерве хвостом (`reserve_c9_arm`, journal/c9), и пока его журнал
данных на диске резерва новее перенесённого (`reserve_disk_waiting`), возврат
ждёт его, а не считает гостя пустым. Резерв на связи без гостя (по `st` после
начала возврата) или пустая реплика — возврат без слияния (сразу take_tg).
Реплика уже слитого эпизода (поколение пакета — отметка `rsv_merged_gen` в базе той же
транзакцией, что слияние; тот же шифротекст — `merged_fp`) второй раз не сливается. Повтор той
же ошибки слияния — молча и без автоматического возврата (`merge_blocked`).
Повторы: `back_req` по сроку (резерв на повтор отдаёт реплику из rep.bin),
merge по сроку и после рестарта посреди — снова back_req, restart — не чаще
раза в минуту, take_tg — каждый такт, ~5 мин отказов — уведомление,
record_back без факта 30 мин — `back` всё равно и Т-РУ11 (при «вручную»
просьба сменить запись — сразу), `back` раз в минуту до `relay`. Возврат и
пока не перенесён мой хвост (journal/tail) — ждёт, не дольше TAIL_WAIT_S. Дома,
а живой резерв в releasing (`back` потерялся) — `back` снова раз в минуту.
"""
from __future__ import annotations

import random
import time

from awgbot.common import config
from awgbot.util import livestep, timeutil

from ..types import Notification, ServiceError
from ..gateway_link.common import log
from .merge_ops import MERGED_KEY, ReplicaMerged
from .outbound import FORCE_OFFLINE_S, RECORD_WAIT_S, RELAY_WAIT_S, RELEASED_WAIT_S
from .state import HOSTING, _LOCK
from awgbot.proto import events as ev

FORCE_TAKE_RETRY_S = 60          # возврат без резерва: повтор deleteWebhook
FORCE_TAKE_TELL_S = 5 * 60       # столько отказов — админу
FORCE_HOOK_PENDING_MAX = 5       # рычаг: очередь вебхука не больше — Telegram доставляет боту на резерве
FORCE_HOOK_ERR_S = 10 * 60       # рычаг: ошибка доставки свежее — бот на резерве не отвечает


def webhook_answers(info: dict, now: float) -> bool:
    """Вердикт по getWebhookInfo (вебхук не снимается): вебхук стоит, очередь мала и ошибки
    доставки за FORCE_HOOK_ERR_S нет — бот на резерве отвечает в Telegram (рвётся только линк
    пары). Адреса нет, очередь растёт или ошибка свежая — не отвечает (резерв мёртв)."""
    if not str(info.get("url") or ""):
        return False
    try:
        pending = int(info.get("pending_update_count") or 0)
        err = float(info.get("last_error_date") or 0)
    except (TypeError, ValueError):
        return False
    if err and now - err < FORCE_HOOK_ERR_S:
        return False
    return pending <= FORCE_HOOK_PENDING_MAX


class ReserveReturnMixin:
    def reserve_can_return(self) -> bool:
        out = self._out()
        return str(out.get("state") or "") == "away" and bool(out.get("can_return"))

    def reserve_return_dialog_data(self) -> dict:
        """Т-Р11б у основы: имя резерва, запись и свой адрес; `manual` — запись меняет человек."""
        return {"name": self.reserve_peer_name(), "record": self.reserve_dns_name(), "own": self.reserve_own_ip(),
                "manual": not self.reserve_dns_automatic()}

    def _peer_reachable(self) -> bool:
        """Резерв на связи: сеанс канала есть и живость не `down`. Один флаг сеанса — не то:
        сеанс отрезанного сервера держится до ~23 мин (keepalive TCP)."""
        return bool(self.reserve_online() and self.reserve_peer_seen() != "down")

    def reserve_return_check(self) -> str:
        if self.reserve_out() != "away":
            return "пользователи не у резерва"
        if not self._peer_reachable():
            return f"«{self.reserve_peer_name()}» не на связи"
        return self.reserve_tail_return_why()                 # мой хвост ещё переносится на резерв — ждать

    # ── С9: резерв не на связи — вернуть пользователей без него ─────────────
    def reserve_force_check(self) -> str:
        """Пусто — рычаг «вернуть без резерва» возможен: мои пользователи у резерва, а он
        не на связи дольше FORCE_OFFLINE_S."""
        if self.reserve_out() != "away":
            return "пользователи не у резерва"
        if self._peer_reachable():
            return f"«{self.reserve_peer_name()}» на связи — верни пользователей обычным путём"
        since = self.reserve_down_since()
        try:
            if not since or timeutil.elapsed(timeutil.parse_iso(since)) < FORCE_OFFLINE_S:
                return f"«{self.reserve_peer_name()}» не на связи меньше {FORCE_OFFLINE_S // 60} мин — подожди"
        except ValueError:
            return "момент потери связи не известен"
        return ""

    def reserve_force_webhook_check(self, info: dict | None) -> None:
        """Вторая проверка рычага — словом Telegram (без кворума — единственная): линк пары
        мёртв, а бот на резерве по getWebhookInfo отвечает — отказ, иначе два бота на один
        токен. Telegram не ответил (`None`) — не отказ: рычаг аварийный, а deleteWebhook
        рычага тогда тоже повторяется. Кворумный возврат (`check=False`) идёт тактом без Bot API."""
        if info is None or not webhook_answers(info, timeutil.now().timestamp()):
            return
        name = self.reserve_peer_name()
        log.warning("резерв: рычаг «вернуть без «%s»» отклонён — Telegram доставляет боту на нём (очередь %s)",
                    name, info.get("pending_update_count"))
        raise ServiceError(f"гостевой экземпляр на «{name}» отвечает в Telegram — верни пользователей обычным путём")

    def reserve_force_dialog_data(self) -> dict:
        back = self.reserve_quorum_back_view() if hasattr(self, "reserve_quorum_back_view") else {}
        return {"name": self.reserve_peer_name(), "since": self.reserve_down_since(), "record": self.reserve_dns_name(),
                "own": self.reserve_own_ip(), "manual": not self.reserve_dns_automatic(), "jrn": self.reserve_jrn_moved(),
                "quorum": back if back.get("known") else {}}                   # Т-К19

    def reserve_force_home(self, *, check: bool = True) -> list[tuple]:
        """Рычаг: запись на себя (API — если автоматически), deleteWebhook и поллинг;
        в состоянии home с отметкой `await_merge`: реплика резерва вольётся, когда он выйдет на
        связь (его `released` по моему `back_req`). `check=False` — аварийный возврат по
        кворуму: большинство не видит мой бот у резерва, условие «не на связи 10 мин» не ждём."""
        why = self.reserve_force_check() if check else ("пользователи не у резерва" if self.reserve_out() != "away" else "")
        if why:
            raise ServiceError(why)
        from awgbot.domain.notices import reserve as rn
        actions: list[tuple] = []
        own = self.reserve_own_ip()
        if not own and self.reserve_dns_name():
            actions.append(("notify", [self._own_unknown_note()]))   # запись на себя не сменить — не молча
        elif own and self.reserve_dns_automatic():
            try:
                self.reserve_dns_switch(own)
            except ServiceError as e:
                actions.append(("notify", [Notification(tg_id=int(config.ADMIN_ID), force_sound=True,
                                                        text=rn.record_not_changed(self.reserve_dns_name(), str(e), own),
                                                        kind=ev.evt_reserveSwitch_dns_record_change_failed,
                                                        variant="provider_refused")]))
        self.rsv_update("rsv_out", await_merge=True, force_at=timeutil.now_iso(), take_home_at=time.monotonic(),
                        take_home_told=False)
        # решения — снова здесь (await_merge): бот на резерве отрезан, его правки вольются при встрече
        guest_e = int(self.db.jrn_meta()["epoch"]) if self.reserve_following() else 0
        self.reserve_epoch_sync()                             # точка взятия эпохи — последнее применённое от него
        if guest_e and self._pkg_journal():
            self.reserve_c9_arm(guest_e)                      # журнал: его правки после этой точки — хвостом
        log.warning("резерв: возврат без резерва «%s» — запись на себя, забираю Telegram", self.reserve_peer_name())
        return actions + [("take_home",)]

    def _tick_force_take(self, out: dict) -> list[tuple]:
        """away с отметкой await_merge: рычаг (или аварийный возврат по кворуму) выдал
        `take_home`, а deleteWebhook не прошёл — бот нем: повтор раз в минуту (с разбросом),
        ~5 минут отказов — админу, со звуком, один раз."""
        now = time.monotonic()
        if not livestep.mono_due(out.get("take_home_at"), now, FORCE_TAKE_RETRY_S * random.uniform(0.8, 1.2)):
            return []
        self.rsv_update("rsv_out", take_home_at=now)
        actions: list[tuple] = [("take_home",)]
        try:
            long = timeutil.elapsed(timeutil.parse_iso(str(out.get("force_at") or ""))) >= FORCE_TAKE_TELL_S
        except ValueError:
            long = True
        if long and not out.get("take_home_told"):
            from awgbot.domain.notices import reserve as rn
            self.rsv_update("rsv_out", take_home_told=True)
            log.warning("резерв: deleteWebhook не проходит %d мин — бот не отвечает", FORCE_TAKE_TELL_S // 60)
            actions.append(("notify", [Notification(tg_id=int(config.ADMIN_ID), force_sound=True,
                                                    text=rn.take_tg_stuck(self.reserve_peer_name()),
                                                    kind=ev.evt_channel_take_stuck)]))
        return actions

    def _tick_await_merge(self, out: dict) -> list[tuple]:
        """В состоянии home после возврата без резерва: он вышел на связь и всё ещё несёт мой бот —
        обычный возврат с шага back_req (слияние, рестарт, запись уже на мне). «Вышел на
        связь» — живым словом (journal/epoch `_peer_alive`): сеанс мёртвого резерва и его
        `st` до потери связи увели бы в back_req к тому, кто не ответит."""
        peer = self.reserve_peer_state()
        if not self._peer_alive(peer):
            return []
        if str(peer.get("inn") or "idle") not in HOSTING and not self.reserve_disk_waiting():
            return self._forced_no_merge()
        with _LOCK:
            self.reserve_set_out("returning", kind=str(out.get("kind") or ""), return_why="force",
                                 return_started_at=timeutil.now_iso(), await_merge=False, step="back_req")
            self._out_step("back_req", RELEASED_WAIT_S)
        log.info("резерв: «%s» снова на связи — сливаю его реплику", self.reserve_peer_name())
        return [("send", "back_req", {}), ("live",)]

    def _home_back_resend(self) -> list[tuple]:
        """Дома, а живой резерв всё ещё держит зону под мой эпизод: мой `back` потерялся. Шаг
        relay возврата повторял его RELAY_WAIT_S и сдался — резерв в releasing; или срыв переезда
        (`_move_fail`) сказал его в мёртвый канал — резерв был недоступен, потому переезд и
        сорвался, — резерв в taking моего сорвавшегося переезда (`_taking_is_my_failed_move`).
        Без `back` резерв ждёт вечно: держит зону и гостя, отвергает новый пакет («зона
        занята»), а правки его гостя, которых ждёт отметка С9, не приходят, пока гость не
        остановлен (на `back` резерв сначала останавливает гостя — inbound_back). Повтор раз в
        минуту, пока он не скажет иное."""
        out = self._out()
        if str(out.get("state") or "home") != "home" or out.get("await_merge"):
            return []
        peer = self.reserve_peer_state()
        if not self._peer_alive(peer):
            return []
        inn = str(peer.get("inn") or "")
        if inn == "taking":
            if not self._taking_is_my_failed_move(out, peer):
                return []
        elif inn != "releasing":
            return []
        now = time.monotonic()
        if not livestep.mono_due(out.get("home_back_at"), now, 60):
            return []
        self.rsv_update("rsv_out", home_back_at=now)
        log.info("резерв: «%s» всё ещё %s — повторяю back", self.reserve_peer_name(),
                 "отдаёт моих пользователей" if inn == "releasing" else "открывает зону под мой сорвавшийся переезд")
        return [("send", "back", {})]

    @staticmethod
    def _taking_is_my_failed_move(out: dict, peer: dict) -> bool:
        """Резерв открывает зону под мой сорвавшийся переезд: по моему K (`in_by = k` — мой `go`
        был, значит я уходил и вернулся срывом), под пакетом того же поколения, и говорит это
        живым `st` после моего перехода домой (st до него — о ходе переезда; `back` на срыв
        уже ушёл, его потерю покажет следующий st). Открытие по точкам или коду мимо меня —
        не мой эпизод: его факт `serving` уводит в away (`_tick_home`). Гость, забравший
        Telegram сам (`in_tg = forced`), — не снимать: на `back` резерв ответил бы `taken`."""
        if str(peer.get("in_by") or "") != "k" or str(peer.get("in_tg") or "") == "forced":
            return False
        gen = int(out.get("gen") or 0)
        if not gen or int((peer.get("pkg") or {}).get("gen") or 0) != gen:
            return False
        if peer.get("at_ts") is not None and out.get("at_ts") is not None:
            return float(peer["at_ts"]) > float(out["at_ts"])
        return str(peer.get("at") or "") > str(out.get("since") or "")

    def _forced_no_merge(self) -> list[tuple]:
        """Резерв вернулся пустым (перезагрузка — гость жил в памяти): сливать нечего —
        состояние home, отметка снята, новый K."""
        from awgbot.domain.notices import reserve as rn
        out = self._out()
        self.rsv_update("rsv_out", guest_stopped=True)
        self.rsv_put("rsv_c9", None)                          # правок бота на резерве не будет — ждать нечего
        self.reserve_set_out("home", step="", kind="", await_merge=False, last_switch=timeutil.now_iso(),
                             returned_at=str(out.get("returned_at") or timeutil.now_iso()))
        self.reserve_new_k()
        self.reserve_pkg_mark()
        log.warning("резерв: «%s» на связи без моего гостя — реплики не будет", self.reserve_peer_name())
        notes = [Notification(tg_id=int(config.ADMIN_ID), text=rn.forced_no_merge(self.reserve_peer_name()),
                              kind=ev.evt_reserveSwitch_forced_without_merge)]
        notes += self.reserve_keys_after_foreign_open(out, by_out=True, why="возврат после аварийного переезда")
        return [("live",), ("notify", notes)]

    def reserve_return_start(self, why: str) -> list[tuple]:
        """Начать возврат: returning/back_req → `back_req` резерву."""
        why_not = self.reserve_return_check()
        if why_not:
            raise ServiceError(why_not)
        with _LOCK:
            # шаг — сразу с состоянием: иначе роль на миг сверилась бы с «returning» без шага
            self.reserve_set_out("returning", kind=str(self._out().get("kind") or ""), return_why=why,
                                 return_started_at=timeutil.now_iso(), step="back_req")
            self._out_step("back_req", RELEASED_WAIT_S)
        log.info("резерв: возврат пользователей с «%s» начат (%s)", self.reserve_peer_name(), why)
        return [("send", "back_req", {}), ("live",)]

    def reserve_evict_in(self) -> list[tuple]:
        """`evict` резерва («вернуть пользователей к нему»): возврат, если пользователи у него."""
        try:
            return self.reserve_return_start("evict")
        except ServiceError as e:
            log.info("резерв: evict отклонён: %s", e)
            return []

    def _tick_returning(self, out: dict) -> list[tuple]:
        step = str(out.get("step") or "back_req")
        now = time.monotonic()
        if step == "back_req" and out.get("jrn_back"):
            return self.reserve_jrn_back_tick(out)            # журнал: бот на резерве передал право — догоняю
        if step == "back_req" and str(out.get("return_why") or "") == "force" and not self._peer_reachable():
            # возврат без резерва: он снова пропал до реплики — назад к ожиданию дома (пользователи и
            # Telegram здесь, запись на мне); в back_req шлюзы держали бы пересылку, а пути назад нет
            self.reserve_set_out("home", step="", await_merge=True)
            log.warning("резерв: «%s» снова не на связи до реплики — жду его дома", self.reserve_peer_name())
            return [("live",)]
        if step == "back_req":
            peer_idle = self.reserve_online() and str(self.reserve_peer_state().get("inn") or "idle") not in HOSTING
            disk = self.reserve_disk_waiting()
            if peer_idle and str(out.get("return_why") or "") == "force" and not disk:
                return self._forced_no_merge()                # взгляд на него был старым: гостя у него уже нет
            if peer_idle and not disk and \
                    str(self.reserve_peer_state().get("at") or "") >= str(out.get("return_started_at") or ""):
                # резерв потерял зону (перезагрузка): реплики не будет — забрать Telegram и запись без слияния
                log.warning("резерв: «%s» на связи без моего гостя — возврат без реплики", self.reserve_peer_name())
                return self._return_without_replica()
            if self._expired(out):
                # реплика не пришла: повторить просьбу (резерв мог лечь) — не чаще раза в срок; под замком
                # и только с шага back_req: реплика из потока канала за это время могла начать слияние —
                # повтор лёг бы поверх шага merge/restart и привёл вторую реплику
                if self._out_step_cas("returning", ("back_req",), "back_req", RELEASED_WAIT_S):
                    return [("send", "back_req", {})]
            return []
        if step == "restart":
            if livestep.mono_due(out.get("restart_at"), now, 60):   # один перезапуск, повтор не раньше минуты
                self.rsv_update("rsv_out", restart_at=now)
                return [("restart",)]
            return []
        if step == "take_tg":
            tries = int(out.get("take_tg_tries") or 0) + 1
            self.rsv_update("rsv_out", take_tg_tries=tries)
            if tries == 100 and not out.get("take_tg_told"):        # ~5 минут отказов deleteWebhook — Telegram недоступен
                from awgbot.domain.notices import reserve as rn
                self.rsv_update("rsv_out", take_tg_told=True)
                return [("take_tg",), ("notify", [Notification(tg_id=int(config.ADMIN_ID), force_sound=True,
                                                               text=rn.take_tg_stuck(self.reserve_peer_name()))])]
            return [("take_tg",)]
        if step == "record_back":
            if self._expired(out):
                # запись не вернулась в срок (API или факт): пользователей держит пересылка —
                # `back` всё равно, админу Т-РУ11 (запись менять руками)
                from awgbot.domain.notices import reserve as rn
                own = self.reserve_own_ip()
                self._out_step("relay", RELAY_WAIT_S, back_at=timeutil.now_iso(), record_timeout=True, back_resent=time.monotonic())
                note = (Notification(tg_id=int(config.ADMIN_ID), force_sound=True,
                                     text=rn.record_not_changed(self.reserve_dns_name(), "факт записи не наступил за 30 минут", own),
                                     kind=ev.evt_reserveSwitch_dns_record_change_failed, variant="fact_timeout")
                        if own else None if out.get("record_noip_told") else self._own_unknown_note())   # без адреса — уже сказано
                return [("send", "back", {}), ("live",)] + ([("notify", [note])] if note else [])
            return self._tick_record(out, self.reserve_own_ip(), "back")
        if step == "relay":
            if self._expired(out):
                return self._return_done([])
            if not out.get("relay_until") and livestep.mono_due(out.get("back_resent"), time.monotonic(), 60):
                self.rsv_update("rsv_out", back_resent=time.monotonic())
                return [("send", "back", {})]                # резерв не ответил relay — повторить
            return []
        if step == "merge" and self._expired(out):
            # слияние не завершилось (рестарт посреди): реплику попросить снова — но не пока оно
            # идёт в этом процессе (большая база, медленный диск — дольше срока): вторая реплика
            # легла бы вторым слиянием поверх первого; итог идущего решит сам обработчик
            with _LOCK:
                if self.__dict__.get("_merge_running"):
                    return []
                if not self._out_step_cas("returning", ("merge",), "back_req", RELEASED_WAIT_S):
                    return []
            return [("send", "back_req", {})]
        return []

    # ── возврат: события канала ─────────────────────────────────────────────
    def _return_without_replica(self) -> list[tuple]:
        """Реплики нет (резерв потерял гостя, пустой released): слияния нет, пиры и
        блокировки — по своей базе, перезапуск не нужен — сразу забирать Telegram."""
        from awgbot.domain.notices import reserve as rn
        from awgbot.domain.notices import reserve_tail as rt
        out = self._out()
        name = self.reserve_peer_name()
        if self.reserve_jrn_moved():
            # журнал: всё подтверждённое уже применено в следовании — сводка эпохи и есть отчёт; потеряться
            # могли только последние записи гостя (ушёл, не досказав) — об этом строкой, если он их присылал
            report = dict(out.get("jrn_report") or {})
            report.setdefault("lost", [])
            if int(self.__dict__.get("_follow_seen_top") or 0) > int(self.db.jrn_meta()["applied"]):
                report["lost"].append(rt.returned_without_guest_tail(name))
            report.pop("extended", None)
        else:
            report = {"lost": [rn.returned_without_replica(name)]}   # отчёт — тот же вид, что у слияния: «lost» — строки Т-РУ5б
        self.rsv_update("rsv_out", guest_stopped=True, merge_report=report, jrn_report=None)
        self._out_step("take_tg", take_tg_tries=0, take_tg_told=False)
        return [("take_tg",), ("live",)]

    def reserve_released_in(self, blob: bytes) -> list[tuple]:
        """Реплика бота основы с резерва: слияние, пиры, блокировки → restart.
        Пустая реплика — возврат без слияния. Та же реплика второй раз (повтор
        back_req после рестарта посреди слияния) не сливается дважды."""
        import hashlib
        with _LOCK:                                           # проверка и шаг merge — одним замком с тактом (сроки шагов)
            out = self._out()
            if out.get("state") != "returning" or out.get("step") not in ("back_req", "merge"):
                log.info("резерв: released вне возврата — пропущен")
                return []
            if self.__dict__.get("_merge_running"):
                # слияние прежней реплики ещё идёт (резерв повторил released на мой повтор back_req):
                # второе поверх первого — нет; итог первого решит шаг
                log.info("резерв: released при идущем слиянии — пропущен")
                return []
            # гость остановлен и больше не пишет (guest_stopped); право записи —
            # здесь после слияния: пока оно пишет сырым соединением, задания решений не идут
            self.rsv_update("rsv_out", guest_stopped=True)
            if not blob:
                log.warning("резерв: «%s» отдал пустую реплику — возврат без слияния", self.reserve_peer_name())
                return self._return_without_replica()
            fp = hashlib.sha256(blob).hexdigest()
            if fp == str(out.get("merged_fp") or ""):
                log.info("резерв: реплика уже слита — к перезапуску")
                self._out_step("restart")
                return [("restart",)]
            self._out_step("merge", RELEASED_WAIT_S)
            self.__dict__["_merge_running"] = True            # в памяти: такт по сроку merge его не перезапрашивает
        try:
            return self._merge_replica(out, blob, fp)
        finally:
            self.__dict__.pop("_merge_running", None)

    def _merge_replica(self, out: dict, blob: bytes, fp: str) -> list[tuple]:
        """Слияние реплики на шаге merge: restart — или away с причиной (отказ)."""
        try:
            report = self._return_merge(blob, int(out.get("gen") or 0))
        except ReplicaMerged as e:
            # реплика этого поколения уже слита (отметка легла той же транзакцией, что и слияние):
            # повтор back_req после COMMIT — сразу к перезапуску
            log.info("резерв: реплика поколения %s уже слита — к перезапуску", e)
            self._out_step("restart")
            return [("restart",)]
        except Exception as e:                                # noqa: BLE001
            reason = str(e)[:200]
            same = reason == str(out.get("merge_error") or "")
            log.error("резерв: слияние не удалось: %s — пользователи остаются у резерва", e)
            self.reserve_set_out("away", kind=str(out.get("kind") or ""), step="", merge_error=reason,
                                 merge_blocked=reason if same else "",
                                 healthy_mono=0, healthy_since="", can_return=False, last_switch=timeutil.now_iso())
            from awgbot.domain.notices import reserve as rn
            from . import compat
            # гость на резерве остановлен на back_req, мой поллинг стоит: резерву — `resume` (ret1), чтобы он
            # поднял гостя сразу; прежний резерв поднимет его сам по моему `away` в st через срок
            resume = [("send", "resume", {})] if compat.peer_can(self.reserve_peer_state(), "ret1") else []
            # повтор той же причины — молча (громко один раз), автоматический возврат дальше не идёт
            return resume + [("notify", [Notification(tg_id=int(config.ADMIN_ID), force_sound=not same, silent=same,
                                                      text=rn.return_failed(self.reserve_peer_name(), reason, final=same),
                                                      kind=ev.evt_reserveSwitch_return_failed,
                                                      variant="final" if same else "retry")])]
        self.rsv_update("rsv_out", merge_report=report, merged_fp=fp, merge_error="", merge_blocked="")
        self.reserve_monthly_settle()
        self._out_step("restart", restart_at=0)
        return [("restart",)]

    def reserve_return_after_restart(self) -> bool:
        """На старте: возврат на шаге restart — пора забирать Telegram; на шаге
        merge (рестарт посреди слияния) — реплику попросить снова."""
        out = self._out()
        if out.get("state") == "returning" and out.get("step") in ("restart", "take_tg"):
            self._out_step("take_tg")
            return True
        if out.get("state") == "returning" and out.get("step") == "merge":
            self._out_step("back_req", 1)                    # такт повторит back_req сразу
        return False

    def reserve_tg_taken_mark(self) -> list[tuple]:
        """Telegram снова здесь (deleteWebhook прошёл, поллинг идёт): `taken` и запись на себя."""
        out = self._out()
        if out.get("state") != "returning":
            return []
        self.reserve_set_poll("mine")
        self._out_step("record_back", RECORD_WAIT_S, record_set_at="", record_probe=0)
        return [("send", "taken", {}), ("live",)]

    def reserve_relay_in(self, until: str) -> list[tuple]:
        out = self._out()
        if out.get("state") != "returning":
            return []
        self.rsv_update("rsv_out", relay_until=str(until or ""))
        return [("live",)]

    def reserve_wiped_in(self) -> list[tuple]:
        """`wiped`: резерв снял хранилище и прежний пакет — новый `K`, новый пакет, домой."""
        out = self._out()
        if out.get("state") != "returning":
            return []
        return self._return_done([])

    def _return_done(self, actions: list[tuple]) -> list[tuple]:
        from awgbot.domain.notices import reserve as rn
        out = self._out()
        name = self.reserve_peer_name()
        self.reserve_new_k()
        self.reserve_pkg_mark()
        self._jrn_sess_reset()                                # журнал резерв снял — новый снимок под новым K
        self.rsv_put("rsv_jrn_out", None)
        self.reserve_set_out("home", step="", kind="", relay_until=str(out.get("relay_until") or ""),
                             returned_at=timeutil.now_iso(), last_switch=timeutil.now_iso(),
                             back_fact_at=str(out.get("record_fact_at") or timeutil.now_iso()), notified=False,
                             merge_report=dict(out.get("merge_report") or {}), go_sent=False, await_merge=False,
                             merged_fp="", merge_error="", merge_blocked="")
        self.db.set_state(MERGED_KEY, "")                   # отметка слитого эпизода — до следующего возврата
        self.db.set_state("move_notified", "")              # «переподключи VPN» — заново на следующий переезд
        tr = self._reserve_traffic_view().get("out") or ""
        notes = [Notification(tg_id=int(config.ADMIN_ID), text=rn.returned_home(name, dict(out.get("merge_report") or {}), tr),
                              kind=ev.evt_reserveSwitch_returned)]
        notes += self.reserve_tail_notes()                    # Т-Ж4/Т-Ж5 — мой хвост после аварии, сразу за Т-РУ5б
        notes += self.reserve_tail_self()                     # хвост, который бот на резерве так и не принял
        self.reserve_tail_keys_clear()
        notes += self.reserve_c9_notes()                      # и правки бота на резерве после «вернуть без резерва»
        # чем открыт пакет — по СВОЕЙ отметке: K отдан мной (`go`) — прямая цела; иначе
        # резерв собрал M по точкам или по коду (и отметка compromised по его `st.exposed`):
        # новое поколение, по коду — и код (Т-РУ14 тактом), просьба сменить токен DNS
        notes += self.reserve_keys_after_foreign_open(out, by_out=True, why="возврат после аварийного переезда")
        log.info("резерв: пользователи и бот вернулись с «%s»", name)
        return actions + [("live",), ("notify", notes)]

    # ── живое сообщение хода (Т-Р10б) ───────────────────────────────────────
