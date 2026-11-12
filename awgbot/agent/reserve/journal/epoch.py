"""
epoch.py — часть пакета journal (см. __init__): эпоха линии данных.

Держатель эпохи пишет решения; основа, чьи пользователи и бот у резерва, —
следует: база отказывает ей в записи решений (временные триггеры, util/rsvjrn),
задания решений в планировщике выключены. Отдельного голосования нет: роль
выводится из состояния автомата «мои пользователи» (`rsv_out`) и права
отвечать в Telegram (`rsv_poll`) — одним правилом (`_follow_wanted`), которое
сверяется при каждой смене состояния и на каждом такте, ветки по порядку:

  следование  leaving — бот передан (шаг released: реплика прежнего пути или
              `released{epoch, last}` журнала — handover); away — пользователи и
              бот у резерва, его гость не остановлен и это не «вернуть без
              резерва» (await_merge); returning — слияние (merge, пишет сырым
              соединением) и просьба реплики (back_req) при живом госте, кроме
              возврата после «вернуть без резерва»; home — живой резерв говорит
              `serving` строго после моего перехода домой (переезд мимо меня,
              `_peer_serving_after_home` — то же правило у автомата) при любом
              поллинге; иначе слово Telegram, сказанное уже дома, «вебхук у
              резерва» — пока резерв не на связи, его `st` старый или он несёт моих
  держатель   всё остальное: дома с поллингом и без serving, вебхук у резерва без
              гостя (живой `st` после перехода домой: idle), реплика возврата пришла
              (гость остановлен), отказ слияния, «⚠️ Да, вернуть», срыв переезда,
              пары нет; ограждение кворума (jrn_fence, 4.2.0) такт не снимает

На журнальном пути (reserve_jrn_moved) реплики и слияния нет: уход в следование
берёт эпоху и точку гостя из `st.jrn.keep`, возврат — по `released{epoch, last}`. Начало
без живого `st` (409 поллинга раньше первого `st` сессии) помечается: первый свежий `st`
сверяет точку гостя заново (`_follow_point_locked`), до него события держателя не применяются.
Факт Telegram сам по себе роль не меняет: вебхук, оставшийся у резерва без
гостя (после возврата, срыва переезда, отказа слияния), — остаток, а не держатель.
"""
from __future__ import annotations


from awgbot.agent.reserve.journal.ship import epoch_sane
import logging
from typing import Any

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
HOSTING: Any = None                                 # awgbot.domain.services.reserve.state.HOSTING
_LOCK: Any = None                                   # awgbot.domain.services.reserve.state._LOCK
schema_too_old: Any = None                          # awgbot.util.rsvjrn.schema_too_old
ReserveEpochMixin: Any = None                       # прежний класс-примесь: собирает прежний путь


def _int(v) -> int:
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def _earlier(a: dict, b: dict) -> bool:
    """Отметка a поставлена не позже b: по at_ts (доли секунды), без него — по since."""
    if a.get("at_ts") is not None and b.get("at_ts") is not None:
        return float(a["at_ts"]) <= float(b["at_ts"])
    return str(a.get("since") or "") <= str(b.get("since") or "")


def reserve_following(self) -> bool:
    """Основа следует за ботом на резерве: решения здесь не пишутся."""
    try:
        return bool(self.db.jrn_following())
    except Exception as e:                                # noqa: BLE001
        if schema_too_old(e):                             # база старше эпохи (копия, CLI) — держатель
            return False
        log.warning("резерв: роль не прочитана (%s) — на этот такт считаю следование", e)
        return True                                       # безопаснее не писать, чем писать не держателем

def _following_the_guest(self) -> bool:
    """Право записи — у бота на резерве (держатель — он, здесь следование). Ограждение
    кворума сюда не входит: при нём держатель — этот сервер."""
    try:
        meta = self.db.jrn_meta()
    except Exception as e:                                # noqa: BLE001
        if schema_too_old(e):
            return False
        return self.reserve_following()                   # роль не прочитана — как у общего правила: не писать
    return meta["holder"] == "peer" and meta["role"] != "holder"

def _follow_wanted(self) -> tuple[bool, str]:
    """(следовать ли, почему) — по состоянию пары, переезда и права отвечать."""
    if not self.reserve_paired():
        return False, "пары нет"
    out = self.rsv_get("rsv_out")
    state, step = str(out.get("state") or "home"), str(out.get("step") or "")
    if state == "leaving":
        return step == "released", ("передача бота" if step == "released" else "переезд ещё не передал бот")
    if state == "away":
        if out.get("guest_stopped"):
            return False, "гостевой экземпляр на резерве остановлен"
        if out.get("await_merge"):
            return False, "вернуть без резерва"
        return True, "пользователи и бот у резерва"
    if state == "returning":
        # после «вернуть без резерва» (return_why=force) основа давно решает сама: просьба реплики
        # у вернувшегося резерва право записи не отдаёт
        forced = str(out.get("return_why") or "") == "force"
        if step == "merge" or (step == "back_req" and not out.get("guest_stopped") and not forced):
            return True, "возврат: ждём реплику и слияние"
        return False, "возврат: гостевой экземпляр на резерве остановлен"
    # home: резерв несёт моих (переезд мимо меня; такт home переведёт и автомат в away) —
    # одним правилом с автоматом (`_peer_serving_after_home`); иначе решает слово Telegram,
    # сказанное уже дома (прежнее «away» — до возврата)
    peer = self.reserve_peer_state()
    serving = self._peer_serving_after_home(out, peer)
    # слово Telegram, сказанное уже дома, «вебхук у резерва» (409 поллинга): вебхук ставит только
    # гость после открытия — и под кворумом тоже (эпоха могла не дойти: взятие по коду, шлюз без
    # связи с резервом); остаток вебхука у живого резерва без гостя — не держатель
    if not self._webhook_says_away(out):
        if serving:
            return True, "резерв несёт моих пользователей"
        return False, ("кворум: решает большинство" if self._quorum_rules_home() else "пользователи и Telegram здесь")
    if self._webhook_remainder(out, peer) or self._webhook_word_spent(out):
        return False, "вебхук у резерва без гостя"
    return True, "Telegram: вебхук у резерва"

def _webhook_says_away(self, out: dict) -> bool:
    """Слово Telegram «вебхук у резерва» сказано после перехода в это состояние направления."""
    return self._tg_away(out)

def _webhook_word_spent(self, out: dict) -> bool:
    """Одно слово — одно решение: это слово Telegram уже признано остатком (живой резерв сказал
    после него, что моих не несёт — `_tick_away` вернул домой); снова в away оно не ведёт, даже
    если сессия пары потом рвётся. Новое 409 после возврата права — новая отметка."""
    rem = out.get("webhook_rem_ts")
    at = self.rsv_get("rsv_poll").get("at_ts")
    return rem is not None and at is not None and float(at) == float(rem)

def _webhook_remainder(self, out: dict, peer: dict) -> bool:
    """Вебхук у резерва — остаток: живой резерв после моего перехода говорит, что моих не несёт."""
    fresh = str(peer.get("at") or "") >= str(out.get("since") or "")
    return self._peer_alive(peer) and fresh and str(peer.get("inn") or "idle") not in HOSTING

def _quorum_rules_home(self) -> bool:
    """Линия с включённым кворумом: роль дома решают голоса (quorum/members)."""
    try:
        return bool(self.reserve_quorum_active())
    except Exception:                                     # noqa: BLE001
        return False

def _quorum_decides(self) -> bool:
    """Голосов хватает для решений (v ≥ 2): при одном голосующем правило лидера `unfence`
    не выдаёт — принятую эпоху ждать от него нельзя, роль дома возвращает её сама."""
    try:
        return bool(self.reserve_quorum_decisions())
    except Exception:                                     # noqa: BLE001
        return False

def _peer_alive(self, peer: dict) -> bool:
    """Резерв на связи живым словом: сессия есть, живость не `down`, и его `st` получен
    после последней потери связи. Один флаг TCP-сеанса — не то: сеанс мёртвого линка
    держится до ~23 мин (keepalive), живость падает через ~60 с, а `st`, полученный до
    потери связи (`st_stale`), после её восстановления старый, пока не дошёл новый."""
    return bool(self.reserve_online() and self.reserve_peer_seen() != "down" and not peer.get("st_stale"))

def _peer_serving_after_home(self, out: dict, peer: dict) -> bool:
    """Резерв несёт моих пользователей — факт, сказанный живым `st` строго после моего
    перехода домой (переезд по взглядам, пока я лежал; `taking` — ещё не факт: клон может
    не встать); пока после «вернуть без резерва» ждётся слияние — нет (решения здесь, его реплика
    вольётся). Причина возврата дома без ожидания слияния ничего не значит: резерв, принявший
    моих заново после такого возврата, — тот же факт. Одно правило и для роли
    (`_follow_wanted`), и для автомата (`_tick_home` → away)."""
    if out.get("await_merge"):
        return False
    if not self._peer_alive(peer) or str(peer.get("inn") or "idle") != "serving":
        return False
    if peer.get("at_ts") is not None and out.get("at_ts") is not None:
        return float(peer["at_ts"]) > float(out["at_ts"])
    return str(peer.get("at") or "") > str(out.get("since") or "")   # строго после перехода домой

def reserve_epoch_sync(self) -> None:
    """Роль — по правилу; переход — передача эпохи (эпоха + 1, synchronous = FULL).
    Гость эпоху берёт и отдаёт по журналу (guestj), не по паре.
    Сверка и переход — под замком резерва: сюда приходят такт, поллинг (слово Telegram),
    обработчики канала пары и ответчик кворума (принятая эпоха) из разных потоков, а
    решение опирается на прочитанные jrn_meta и отметки; подготовка хвоста (откат в
    базе и пиры — вызовы awg) — уже вне замка."""
    if getattr(self, "guest", False):
        return
    with _LOCK:
        fork = self._epoch_sync_locked()
    if fork:                                              # точка гостя известна — хвост готовить сразу
        self.reserve_tail_finalize(fork)

def _epoch_sync_locked(self) -> int:
    """Переход эпохи по правилу; число — точка гостя, по которой готовить хвост (0 — нечего)."""
    want, why = self._follow_wanted()
    # «Уже так» — по тому, за кем право записи, а не по одному слову роли: ограждённый
    # лидер без кворума тоже не пишет (держатель — я, роль — следующий), но это не
    # следование за ботом на резерве. Принятый за него, он так и не отдавал право записи
    # гостю, который забрал пользователей по кворуму: события гостя пропускались как
    # «чужой эпохи», возврат ждал их до срока и шёл без них — правки терялись.
    if want and self._following_the_guest():
        return self._follow_point_locked()               # начато без живого st — точку сверить по свежему
    if not want and not self.reserve_following():
        return 0
    if want:
        # эпоха и точка расхождения бота на резерве, если он открылся сам (авария), — его, а не
        # моя + 1 и мой последний номер; не знаю — подтверждённое резервом (дальше — хвост)
        peer = self.reserve_peer_state()
        keep = peer.get("jrn_keep") or {}
        meta_now = self.db.jrn_meta()
        last_i = self.db.jrn_last_i()
        guest_e, fork, halt, lost_mine = self._guest_point(keep, meta_now, last_i)
        if lost_mine:
            # мои решения между точкой гостя и подтверждённым — под его; админу строкой в Т-РУ5б
            self.rsv_update("rsv_out", jrn_lost_mine=[fork + 1, int(meta_now["acked"])])
        meta = self.db.jrn_pass(holder="peer", role="follower", why=why, epoch=guest_e or None,
                                fork_i=fork or int(meta_now["acked"]))
        if meta is not None and halt:
            self.reserve_follow_halt(*halt)
        if meta is not None:
            # сводка эпохи для Т-РУ5б — с начала следования; без разрыва отметка «мои решения под
            # гостем» — прошлого эпизода, не этого
            self.rsv_update("rsv_out", jrn_report=None, **({} if lost_mine else {"jrn_lost_mine": None}))
            self.db.jrn_seen_reset(f"{self.db.jrn_line()}:b")   # новый гость — счёт его пачек заново
            # что держатель уже прислал, и с какого момента отстаю, — мерки этого следования: события,
            # пропущенные держателем здесь (чужой эпохи, хвост С9), — не его отставание
            self.__dict__.pop("_follow_seen_top", None)
            self.__dict__.pop("_follow_lag_since", None)
            if not self._peer_alive(peer):
                # взгляд резерва — до потери связи или прошлого процесса (следование по 409 поллинга
                # раньше первого st сессии): точку гостя сверит первый свежий st, до него — не применять
                self.rsv_update("rsv_follow", point={
                    "e": int(meta_now["epoch"]), "holder": str(meta_now["holder"]),
                    "applied": int(meta_now["applied"]), "acked": int(meta_now["acked"]), "last": last_i,
                    "fork": int(meta["fork_i"])})
                log.warning("резерв: следование за «%s» начато без живого st — точку гостя сверю по первому свежему",
                            self.reserve_peer_name())
            log.warning("резерв: эпоха %s у «%s» — здесь следование (%s)", meta["epoch"],
                        self.reserve_peer_name(), why)
            return fork
    else:
        meta_now = self.db.jrn_meta()
        if meta_now["holder"] == "self" and meta_now["role"] == "follower":
            return 0                                      # ограждение кворума (4.2.0, jrn_fence): снимает только jrn_unfence
        adopted = dict(self.rsv_get("rsv_qlog").get("adopted") or {})
        if self.reserve_out() != "home":
            if adopted:
                self.rsv_update("rsv_qlog", adopted=None)
        elif meta_now["holder"] == "peer" and adopted:
            if self._quorum_rules_home() and self._quorum_decides():
                return 0                                  # эпоха принята по кворуму (jrn_adopt): вернёт правило лидера (v ≥ 2)
            # линия между принятием и тактом перестала решать (выключена: ключи, состав, цифры; или
            # голосующий один): правила лидера не будет, но кандидат второй стороны, сказавший
            # «забираю», ещё открывает зону и поднимет гостя под принятой эпохой — вернуть её себе
            # сразу значило бы двух писателей одной линии. Возвращает роль дома, но тем же фактом, что
            # правило лидера: живая вторая сторона после принятия сказала, что моих не несёт
            if not self._quorum_adopted_idle_fact(adopted):
                return 0
            self.rsv_update("rsv_qlog", adopted=None)
        applied = int(meta_now["applied"])
        prev_e = int(meta_now["epoch"]) if meta_now["holder"] == "peer" else 0
        meta = self.db.jrn_pass(holder="self", role="holder", why=why, fork_i=applied)   # его события — по applied
        self.db.jrn_tail_drop_held()                      # отложенный хвост: точки уже не будет, правки в базе
        if meta is not None:
            log.warning("резерв: эпоха %s здесь (%s, применено по %s)", meta["epoch"], why, applied)
            self.reserve_follow_clear()
            if prev_e and self._pkg_journal():
                # эпоху взял у бота на резерве без его released (срыв, зависший вебхук, «вернуть без
                # резерва»): его правки после applied — хвостом при встрече, одним путём (rsv_c9);
                # отметка прошлого эпизода другой эпохи — заменяется (reserve_c9_arm); прежний путь
                # (пакет целиком) — его правки придут репликой, хвоста не ждать
                self.reserve_c9_arm(prev_e)
    return 0

def _guest_point(self, keep: dict, meta_now: dict, last_i: int) -> tuple[int, int, tuple[int, int] | None, bool]:
    """Начало следования по взгляду резерва `keep` (`st.jrn.keep`) и моей строке эпохи до него:
    (эпоха гостя — 0, если не знаю; точка — 0, если подтверждённое; сторож невозможного — (точка,
    подтверждённое) или None; разрыв гостя — его точка раньше моего подтверждённого)."""
    guest_e, fork = _int(keep.get("guest_e")), _int(keep.get("guest_fork"))
    if guest_e and not epoch_sane(guest_e, int(meta_now["epoch"])):
        guest_e = 0
    halt: tuple[int, int] | None = None
    lost_mine = False
    if fork and fork > max(last_i, int(meta_now["acked"])) + 1:
        # у гостя есть мои события, которых здесь уже нет (пропажа питания после отправки):
        # применяю с того, что база правда имеет, недостающее попрошу — резерв отдаст из хранилища
        log.warning("резерв: точка гостя %s дальше моих номеров (здесь по %s) — база потеряла хвост, "
                    "применяю с %s", fork, last_i, last_i)
        fork = last_i
    if fork and meta_now["holder"] == "peer" and fork < int(meta_now["applied"]):
        fork = int(meta_now["applied"])                   # уже применял его события дальше (мигание роли по старому st)
    elif fork and fork < int(meta_now["acked"]):
        if int(keep.get("gap") or 0):
            # гость открылся с разрывом журнала (резерв сказал): его точка раньше моего подтверждённого —
            # мои решения между ними он не видел, его — поверх
            lost_mine = True
            log.warning("резерв: гость открылся с разрывом — точка %s раньше подтверждённого %s, мои решения "
                        "между ними — под его", fork, meta_now["acked"])
        elif guest_e >= int(meta_now["epoch"]):
            # без отметки разрыва так не бывает: резерв не подтверждал мне событий после точки
            # гостя. Применять его события «как получится» — молча разошедшиеся базы: следование
            # стоит до решения человека (follow: reserve_follow_halt)
            halt = (fork, int(meta_now["acked"]))
            fork = 0
        else:
            # гость в st старше моей эпохи — взгляд прошлого эпизода, а не точка нынешнего держателя
            log.warning("резерв: точка гостя %s раньше подтверждённого %s — беру подтверждённое",
                        fork, meta_now["acked"])
            fork = 0
    return guest_e, fork, halt, lost_mine

def _follow_point_locked(self) -> int:
    """Следование начато без живого st (`rsv_follow.point`): первый свежий st прогоняет то же
    начало по свежему взгляду резерва и моей строке эпохи до него — точка, отметка «мои решения
    под гостем», сторож невозможного выходят те же, что вышли бы, приди st первым; точка другая —
    применённое переставляется на неё (события гостя после неё применятся, а не пропустятся как
    уже применённые). Пока точка не сверена, события держателя не применяются (follow) — сверка
    ничего не перекладывает поверх применённого. Число — точка гостя для хвоста (0 — нечего)."""
    mark = self.rsv_get("rsv_follow").get("point")
    if not isinstance(mark, dict):
        return 0
    peer = self.reserve_peer_state()
    if not self._peer_alive(peer):
        return 0
    meta = self.db.jrn_meta()
    used = _int(mark.get("fork"))
    if int(meta["applied"]) != used or int(meta["fork_i"]) != used:
        # применённое ушло от точки начала мимо сверки — переставлять поверх него нельзя
        log.warning("резерв: точку гостя не сверяю — применено по %s, начато с %s", meta["applied"], used)
        self.rsv_update("rsv_follow", point=None)
        return 0
    acked = _int(mark.get("acked"))
    start: dict[str, Any] = {"epoch": _int(mark.get("e")), "holder": str(mark.get("holder") or "self"),
                             "applied": _int(mark.get("applied")), "acked": acked}
    _ge, fork, halt, lost_mine = self._guest_point(peer.get("jrn_keep") or {}, start, _int(mark.get("last")))
    point = fork or acked
    if lost_mine:
        self.rsv_update("rsv_out", jrn_lost_mine=[fork + 1, acked])
    if point != used:
        self.db.jrn_follow_repoint(point, why="точка гостя по свежему st")
        log.warning("резерв: точка гостя на «%s» по свежему st — %s, а не %s: его события — с %s",
                    self.reserve_peer_name(), point, used, point + 1)
    if halt:
        self.reserve_follow_halt(*halt)
    self.rsv_update("rsv_follow", point=None)
    return fork

def reserve_follow_point_check(self) -> None:
    """Сверка точки гостя (`_follow_point_locked`) вне такта — перед применением его событий."""
    if getattr(self, "guest", False):
        return
    with _LOCK:
        fork = self._follow_point_locked()
    if fork:
        self.reserve_tail_finalize(fork)

def reserve_epoch_check(self) -> None:
    """Такт: страховка — роль снова сверяется с состоянием."""
    self.reserve_epoch_sync()
