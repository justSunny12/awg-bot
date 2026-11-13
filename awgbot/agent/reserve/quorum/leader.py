"""
leader.py — часть пакета quorum (см. __init__): ответчик и счёт «да» у лидера
своей линии — правило `util/quorum/leader`.

Лидер — основа дома (ответчик на втором адресе интерфейса AWG) или гость  (ответчик на втором адресе клона в зоне; состав и v ему
говорит бот резерва по локальному каналу — `quorum{l, g, members}`, он
отвечает `qcount{y, v, r}`). Проба — JSON внутри туннеля зонда; ответчик
сверяет узел с адресом источника, считает «да» только со своей эпохой и
действующим поколением, в ответ кладёт роль, счёт и справку (устройств с
рукопожатием за 5 мин без зондов, идёт ли трафик). Лишение кворума и возврат
— `fence` (`jrn_fence`/`jrn_unfence`); ничья — `tie`. В отъезде ответчик дома
продолжает считать «да» (роль `follow`) — это Q2 для возврата «сразу»
(`returns`); решений в отъезде нет.
"""
from __future__ import annotations

import time

from awgbot.common import config
from awgbot.common import probenet
from awgbot.common.quorum import members as qm
import logging
from typing import Any

log = logging.getLogger("awgbot.services")

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
Info: Any = None                                    # awgbot.util.quorum.probe.Info
Leader: Any = None                                  # awgbot.util.quorum.leader.Leader
Probe: Any = None                                   # awgbot.util.quorum.probe.Probe
timeutil: Any = None                                # awgbot.util.timeutil
awg: Any = None                                     # awgbot.infra.awg — в момент вызова
quoprobe: Any = None                                # awgbot.infra.quoprobe — в момент вызова
ReserveQuorumLeaderMixin: Any = None                # прежний класс-примесь: собирает прежний путь


INFO_EVERY_S = 30                # дамп интерфейса для справки — не чаще
HS_FRESH_S = 300                 # устройство «на связи» — рукопожатие за столько


def _qleader(self) -> Leader | None:
    return self.__dict__.get("_rsv_qleader")

def _quorum_leader_setup(self, cached: bool = False) -> Leader | None:
    """Машина лидера по текущему составу; None — я не лидер своей линии
    (пары нет, кворум не включён, пользователи у резерва). `cached` — ответчик:
    включённость кворума по расчёту этого такта, а не заново на каждую датаграмму."""
    q2 = False
    if getattr(self, "guest", False):
        q = self.__dict__.get("_guest_quorum") or {}
        l, g, members = str(q.get("l") or ""), int(q.get("g") or 0), list(q.get("members") or [])
        if not l or not members or not q.get("active", True):
            # состава нет или линия основы выключена (цифры, блок зондов): второго писателя по кворуму
            # быть не может, ограждения по голосам нет (аварийного возврата по Q1 у выключенной линии нет)
            self.__dict__.pop("_rsv_qleader", None)
            return None
        leader_host = probenet.other_side(l)              # клон живёт у второй стороны
    else:
        m = self.reserve_quorum_mine()
        active = self.reserve_quorum_active_cached() if cached else self.reserve_quorum_active()
        if m is None or not active:
            self.__dict__.pop("_rsv_qleader", None)
            return None
        q2 = self.reserve_quorum_leader_host() != m.l        # отъезд: ответчик дома считает «да» для Q2
        if q2 and not self._quorum_away_for_q2():
            self.__dict__.pop("_rsv_qleader", None)
            return None
        l, g, members, leader_host = m.l, int(m.g), list(m.members), m.l
    try:
        comp = qm.Members.make(l, g, members)
        voters = comp.voters(leader_host)
    except ValueError:
        self.__dict__.pop("_rsv_qleader", None)
        return None
    ld = self._qleader
    now = time.monotonic()
    if ld is None or ld.l != l or ld.q2 != q2:
        returned = ld is not None and ld.q2 and not q2         # возврат домой: эпоху отдал гость явно — не старт
        ld = Leader(l, len(voters), self.reserve_quorum_epoch(), candidate=probenet.other_side(leader_host),
                    timing=self.reserve_quorum_timing(), voters=voters, q2=q2)
        ld.gen.bump(g, now, ld.timing.grace_s)
        self.__dict__["_rsv_qleader"] = ld
        log.info("кворум: ответчик линии %s%s — голосующих %d, поколение %s", l, " (отъезд, счёт для возврата)" if q2 else "",
                 len(voters), g)
        # старт (процесс, включение линии) — без права записи до первого большинства «да»; при v = 1 решений
        # нет; после возврата домой ограждения нет: кандидат забрать не мог, журнал передан гостем, а
        # ограждение отвергло бы правки админа и слово wiped второй стороны до первого большинства
        self.__dict__["_quo_start_pending"] = not q2 and len(voters) >= 2 and not returned
        if returned:
            # машина — по журналу: после возврата домой с правом записи — лидер; после срыва переезда,
            # начатого лишённой кворума основой (журнал self/follower), или при чужой эпохе (holder
            # peer) — ограждена, снимет большинство «да» за окно U (не «старт»: без Т-К7)
            ld.fenced, ld.starting = self._quorum_jrn_wants_fence(), False
            if not ld.fenced and hasattr(self, "_quorum_fence_episode_close"):
                # вернулся с правом записи: эпизод «без кворума» до переезда кончился (эпоху отдал гость),
                # следующее лишение — новый эпизод со своим уведомлением и своим моментом
                self._quorum_fence_episode_close()
        if self._quorum_guest_unarmed() and not self._quorum_jrn_wants_fence():
            # эпоха у гостя по решению о переезде: право записи без ожидания голосов, старта без права нет
            ld.unarmed, ld.fenced, ld.starting = True, False, False
            self.__dict__["_quo_start_pending"] = False
        self.__dict__["_quo_ld_at"] = now
    else:
        if tuple(ld.voters) != tuple(voters) or ld.gen.g != g:
            ld.set_members(voters, len(voters), g, now)
        ld.set_epoch(self.reserve_quorum_epoch())
    return ld

def reserve_quorum_leader_start(self) -> None:
    """Старт процесса основы (до поллинга): лидер своей линии дома — без права записи, пока
    правило не наберёт первое большинство «да». Ограждение ставится здесь, а не первым тактом
    кворума: между стартом и тактом правка была бы принята, хотя эпоху мог забрать кандидат,
    пока основа лежала."""
    if getattr(self, "guest", False):
        return
    if hasattr(self, "reserve_quorum_unfence_unpaired"):
        self.reserve_quorum_unfence_unpaired()           # пары нет, а журнал огорожен — снять (fence)
    ld = self._quorum_leader_setup()
    if ld is None or ld.q2 or ld.v < 2:
        return
    if self.__dict__.pop("_quo_start_pending", False) and hasattr(self, "reserve_quorum_fence_apply"):
        self.reserve_quorum_fence_apply("start", ld)      # действий у «старта» нет (Т-К7 — по сроку, тактом)

def _quorum_away_for_q2(self) -> bool:
    """Пользователи уходят или ушли к резерву: `away`, шаги передачи `leaving` (record/release/
    released — шлюзам уже сказано «away», их пробы домой должны получать ответ, иначе «не вижу» и
    обязательство «нет» закрыли бы возврат «сразу» по Q2 до срока обязательства) и возврат до
    `relay`."""
    state, step = self.reserve_out(), str(self.rsv_get("rsv_out").get("step") or "")
    return state == "away" or (state == "leaving" and step in ("record", "release", "released")) \
        or (state == "returning" and step != "relay")

def reserve_quorum_responder_addr(self) -> tuple[str, int] | None:
    """(адрес, порт) ответчика, если я лидер своей линии; иначе None."""
    if getattr(self, "guest", False):
        q = self.__dict__.get("_guest_quorum") or {}
        if not q.get("l") or not q.get("members") or not q.get("active", True):
            return None                                   # линия основы выключена — сокета без ответов не держим
        return probenet.responder_addr(str(q["l"]), clone=True), int(q.get("port") or quoprobe.port())
    m = self.reserve_quorum_mine()
    if m is None or not self.reserve_quorum_active():
        return None
    if self.reserve_quorum_leader_host() != m.l and not self._quorum_away_for_q2():
        return None
    return probenet.responder_addr(m.l), int(self.reserve_probes().get(m.l, {}).get("port") or quoprobe.port())

# ── проба ───────────────────────────────────────────────────────────────
def reserve_quorum_probe_in(self, data: bytes, src: str) -> bytes | None:
    """Датаграмма пробы с адреса `src` → ответ (или None: не проба, чужой узел,
    я не лидер)."""
    ld = self._quorum_leader_setup(cached=True)
    if ld is None:
        return None
    p = Probe.parse(data)
    if p is None or p.l != ld.l:
        return None
    if probenet.node_of_addr(ld.l, src) != p.n:
        log.info("кворум: проба узла %s с адреса %s — не его адрес, не считаю", p.n, src)
        return None
    now = time.monotonic()
    act = ld.probe_in(p, now)
    if act == "ignore":
        return None
    if act == "adopt" and not ld.q2:                       # Q2 (отъезд): эпоха пробы не сверяется, журнал не трогаем
        if not self.__dict__.get("_quo_adopt_told"):
            self.__dict__["_quo_adopt_told"] = True
            log.warning("кворум: проба %s несёт эпоху %s, у меня %s — эпоху держит другая сторона", p.n, p.e, ld.epoch)
        if hasattr(self, "reserve_quorum_adopt"):
            self.reserve_quorum_adopt(int(p.e), f"пробы {p.n}")
            ld.set_epoch(self.reserve_quorum_epoch())
    return ld.reply_for(p, now, self._quorum_info()).encode()

def _quorum_info(self) -> Info:
    """Справка в ответ пробы: устройств с рукопожатием за 5 мин (без зондов), рос ли
    приём за минуту; дамп — не чаще раза в 30 с."""
    cache = self.__dict__.setdefault("_quo_info", {})
    now = time.monotonic()
    if cache.get("at") and now - cache["at"] < INFO_EVERY_S:
        return cache["info"]
    hs, rx = 0, 0
    try:
        for p in awg.show_dump(config.AWG_INTERFACE):
            if probenet.is_probe(str(p.get("address") or "")):
                continue
            if p.get("last_handshake") and time.time() - int(p["last_handshake"]) <= HS_FRESH_S:
                hs += 1
            rx += int(p.get("rx") or 0)
    except Exception as e:                                # noqa: BLE001
        log.info("кворум: справка не снята: %s", e)
    prev_rx, prev_at = cache.get("rx"), cache.get("rx_at")
    flow = bool(prev_rx is not None and rx > prev_rx and now - float(prev_at or now) <= 90)
    info = Info(hs=hs, flow=flow, at=timeutil.now_iso())
    cache.update(at=now, info=info, rx=rx, rx_at=now)
    return info

# ── такт ────────────────────────────────────────────────────────────────
def reserve_quorum_leader_tick(self, now: float | None = None) -> list[tuple]:
    """Такт лидера: счёт «да», лишение кворума и возврат (на этапе зондов — только
    журнал и карточка). Действия — для исполнителя runtime. Ничья, кончившаяся уходом
    пользователей к резерву, закрывается первым тактом отъезда (`reserve_quorum_leader_tie_moved`)."""
    now = time.monotonic() if now is None else now
    moved = self.reserve_quorum_leader_tie_moved() if hasattr(self, "reserve_quorum_leader_tie_moved") else []
    return moved + self._quorum_leader_tick(now)

def _quorum_leader_tick(self, now: float) -> list[tuple]:
    ld = self._quorum_leader_setup()
    if ld is None:
        if hasattr(self, "reserve_quorum_unfence_if_off"):
            self.reserve_quorum_unfence_if_off()
        return []
    if ld.q2:
        self.__dict__.pop("_quo_start_pending", None)     # отъезд: счёт для Q2, решений нет
        return []
    if ld.v < 2:
        # один голосующий (второй сервер): счёт для карточки, ограждения нет — судьбу сервера не
        # решает один голос (Р4); ограждение прежнего состава снимается
        self.__dict__.pop("_quo_start_pending", None)
        ld.tick(now)
        if ld.fenced:
            ld.fenced, ld.starting, ld.high_since = False, False, None
        if self.__dict__.get("_quo_fenced") and hasattr(self, "reserve_quorum_unfence_if_off"):
            self.reserve_quorum_unfence_if_off()
        return []
    actions: list[tuple] = []
    if self.__dict__.pop("_quo_start_pending", False) and hasattr(self, "reserve_quorum_fence_apply"):
        actions += self.reserve_quorum_fence_apply("start", ld)
    self._quorum_machine_sync(ld, now)
    if self.__dict__.pop("_quo_qstate_due", False) and self.reserve_online():
        meta = self.db.jrn_meta()                         # принял чужую эпоху: второй стороне qstate — ответом придёт её свежий st
        actions.append(("send", "qstate", {"l": ld.l, "e": int(meta["epoch"]), "holder": str(meta["holder"]), "r": str(meta["role"])}))
    unarmed = ld.unarmed
    act = ld.tick(now)
    y = ld.yes_count(now)
    if unarmed and not ld.unarmed:
        self._quorum_guest_armed(y, ld.v)
    if act == "fence":
        log.warning("кворум: «%s» без кворума — да %d из %d (%s)", self._quorum_my_name(), y, ld.v, self._quorum_views_brief(ld, now))
        self.__dict__["_quo_fenced_since"] = timeutil.now_iso()
    elif act == "unfence":
        log.info("кворум: «%s» — лидер, да %d из %d", self._quorum_my_name(), y, ld.v)
        self.__dict__["_quo_fenced_since"] = ""
    if act in ("fence", "unfence") and hasattr(self, "reserve_quorum_fence_apply"):
        actions += self.reserve_quorum_fence_apply(act, ld)
    # старт без большинства — Т-К7, но не раньше окна W: голосующие за время перезапуска ушли в «сомнение»,
    # первая проба после подъёма ответчика несёт `sus` и «да» не даёт, «вижу» — через одну-две пробы (9–21 с);
    # T_down (20 с) от создания машины почти всегда короче этого — ложная тревога и ложный Т-К8 следом.
    # Голосующие, от которых после старта не было ни одной пробы, ещё могут дать большинство (общий
    # перезапуск площадок: шлюзы поднимаются дольше сервера) — их жду до срока тишины старта: пришли и
    # дали большинство — ни Т-К7, ни Т-К8; не пришли — Т-К7 по сроку
    start_wait = max(ld.timing.down_s, ld.timing.yes_window_s)
    if ld.start_hopeful(now):
        start_wait = max(start_wait, ld.timing.start_quiet_s)
    if not act and ld.fenced and ld.starting and now - float(self.__dict__.get("_quo_ld_at") or now) >= start_wait \
            and not (self.rsv_get("rsv_qlog").get("fenced") or {}).get("told") and hasattr(self, "reserve_quorum_fence_apply"):
        actions += self.reserve_quorum_fence_apply("fence", ld)   # старт без большинства дольше W — Т-К7
        self.__dict__["_quo_fenced_since"] = str((self.rsv_get("rsv_qlog").get("fenced") or {}).get("since") or "")
    if hasattr(self, "reserve_quorum_leader_tie_tick"):
        actions += self.reserve_quorum_leader_tie_tick(ld, now)
    return actions

def _quorum_jrn_wants_fence(self) -> bool:
    """Журнал не даёт мне писать: эпоху держит вторая сторона (принята по пробе или
    `qstate`) или я держатель без права (ограждение кворума)."""
    try:
        meta = self.db.jrn_meta()
    except Exception:                                     # noqa: BLE001
        return False
    return meta["holder"] == "peer" or meta["role"] == "follower"

def _quorum_machine_sync(self, ld: Leader, now: float) -> None:
    """Машина лидера отражает журнал. Право записи даёт и отнимает журнал (ограждение,
    принятая эпоха, возврат домой по рычагам), машина лишь считает «да»; разойдясь —
    машина без ограждения при журнале без права (пересоздана после срыва переезда,
    эпоха принята мимо неё) или с ограждением при журнале-держателе (эпоха вернулась
    рычагом) — она подстраивается под журнал, иначе «да» большинства не сняли бы
    ограждение никогда (правило выдаёт `unfence` только из fenced) или сняли бы его
    при чужой эпохе."""
    if getattr(self, "guest", False):
        ld.unarmed = self._quorum_guest_unarmed()         # эпоху гостю могли передать уже при машине (переезд кнопкой)
    want = self._quorum_jrn_wants_fence()
    if want and not ld.fenced:
        ld.fence_now(now)
        log.info("кворум: журнал без права записи, машина лидера — ограждена")
    elif not want and ld.fenced and (ld.unarmed or not ld.starting):
        # счёт «нет» — заново: T_down от этого момента (у эпохи по решению — от первого большинства «да»)
        ld.fenced, ld.starting, ld.high_since, ld.low_since = False, False, None, None
        log.info("кворум: право записи в журнале здесь — машина лидера без ограждения")
        if hasattr(self, "_quorum_fence_episode_close"):
            # эпизод «без кворума» кончился мимо правила лидера, как принятием эпохи или возвратом:
            # следующее лишение — новый эпизод со своим уведомлением и своим моментом
            self._quorum_fence_episode_close()
    try:
        meta = self.db.jrn_meta()
        self.__dict__["_quo_fenced"] = meta["holder"] == "self" and meta["role"] == "follower"
    except Exception:                                     # noqa: BLE001
        pass

def _quorum_my_name(self) -> str:
    return str(config.SERVER_NAME or self.reserve_quorum_side() or "")

def _quorum_views_brief(ld: Leader, now: float) -> str:
    parts = []
    for n in ld.voters:
        s = ld.seen.get(n)
        if s is None or now - s.at > ld.timing.yes_window_s:
            parts.append(f"{n} молчит")
        else:
            parts.append(f"{n} {s.w}")
    return ", ".join(parts)

def reserve_quorum_count(self) -> dict:
    """Счёт лидера для карточки и `qcount`: {y, v, t, role, fenced_since, voters:
    {узел: {w, e, g, age}}}; пусто — я не лидер."""
    ld = self._qleader
    if ld is None:
        return {}
    now = time.monotonic()
    voters = {}
    for n in ld.voters:
        s = ld.seen.get(n)
        voters[n] = ({"w": s.w, "e": s.e, "g": s.g, "age": int(now - s.at)} if s is not None else {"w": "", "age": -1})
    return {"l": ld.l, "y": ld.yes_count(now), "v": ld.v, "t": qm.threshold(ld.v), "role": ld.role(),
            "fenced_since": str(self.__dict__.get("_quo_fenced_since") or self._quorum_fenced_since_rec(ld) or ""),
            "voters": voters}

def _quorum_fenced_since_rec(self, ld: Leader) -> str:
    """Начало ограждения по записи эпизода — только идущего (`on`): закрытый эпизод (принятие
    эпохи, возврат) — не «без кворума с …» нынешнего ограждения машины."""
    rec = self.rsv_get("rsv_qlog").get("fenced") or {}
    return str(rec.get("since") or "") if ld.fenced and rec.get("on") else ""

# ── гость ───────────────────────────────────────────────
def reserve_quorum_guest_phase(self) -> str:
    """Состояние кворума у гостя: `waiting` — стартовал, состава от бота
    резерва ещё нет (решений и записи нет); `ready` — состав есть, решает правило лидера;
    пусто — не гость."""
    if not getattr(self, "guest", False):
        return ""
    return "ready" if self.__dict__.get("_guest_quorum") else "waiting"

def _quorum_guest_unarmed(self) -> bool:
    """Гость держит эпоху по решению о переезде (открытие по точкам или коду, передача бота,
    «основа не передала бота»), а большинства «да» под ней ещё не было. Право записи даёт решение:
    голосующие о госте — основа и её шлюзы, при открытии по аварийному коду они молчат по определению,
    и ждать их «да» значило бы оставить основу без бота ровно в том случае, для которого код нужен.
    Отметка первого большинства — номером эпохи (`rsv_qlog.armed`): перезапуск гостя после неё — старт
    без права записи, как у лидера дома; новая передача эпохи начинает заново."""
    if not getattr(self, "guest", False):
        return False
    try:
        meta = self.db.jrn_meta()
    except Exception:                                     # noqa: BLE001
        return False
    if meta["holder"] != "self" or int(meta["epoch"]) < 1:
        return False
    return int((self.rsv_get("rsv_qlog").get("armed") or {}).get("e") or 0) != int(meta["epoch"])

def _quorum_guest_armed(self, y: int, v: int) -> None:
    """Первое большинство «да» под эпохой гостя: дальше — правило лидера как дома."""
    e = int(self.db.jrn_meta()["epoch"])
    self.rsv_update("rsv_qlog", armed={"e": e, "at": timeutil.now_iso()})
    log.info("кворум: «%s» — да %d из %d под эпохой %s, правило лидера в силе", self._quorum_my_name(), y, v, e)

def reserve_quorum_guest_start(self) -> None:
    """Старт гостя: состав приходит от бота резерва по локальному каналу
    первым словом сессии, а до него гость не знает, не возвращает ли основа пользователей
    прямо сейчас (аварийный возврат по Q1) — без права записи, пока состав не пришёл и правило
    лидера не набрало большинство «да». Состояние `waiting` снимает только состав. Эпоха по
    решению о переезде, под которой большинства ещё не было (`_quorum_guest_unarmed`), права
    записи на старте не теряет."""
    if self.reserve_quorum_guest_phase() != "waiting":
        return
    if self._quorum_guest_unarmed() and not self._quorum_jrn_fenced() and not self.guest_hook_foreign():
        # отметка «вебхук не здесь» прошлого запуска (Telegram у основы) — старт без права записи,
        # и тогда, когда ограждение за отметкой лечь не успело
        log.info("кворум: эпоха у гостя по решению о переезде, большинства «да» под ней ещё не было — "
                 "право записи здесь, правило лидера — с первого большинства")
        return
    meta = self.db.jrn_fence(why="кворум: старт гостя — жду состав")
    if meta is None and not self._quorum_jrn_fenced():
        return
    self.__dict__["_quo_fenced"] = True
    fenced = dict(self.rsv_get("rsv_qlog").get("fenced") or {})
    if not fenced.get("on"):
        fenced = {"on": True, "since": timeutil.now_iso(), "told": False, "start": True}
    self.rsv_update("rsv_qlog", fenced={**fenced, "on": True, "hold": True})
    log.info("кворум: гость стартовал без состава — жду его от бота резерва, без права записи")

def reserve_quorum_guest_in(self, body: dict) -> None:
    """`quorum{l, g, members, port}` от бота резерва по локальному каналу — состав
    для счёта «да» на клоне; состояние `waiting` кончается, дальше — правило лидера
    (старт без права записи до первого большинства «да»)."""
    first = self.reserve_quorum_guest_phase() == "waiting"
    l = str(body.get("l") or "")
    members = [str(m) for m in (body.get("members") or []) if isinstance(m, str)][:64]
    if l not in ("a", "b") or not members:
        log.warning("кворум: слово quorum без линии или состава — состава нет, ответчик снят, жду состав")
        self.__dict__.pop("_guest_quorum", None)
        return
    self.__dict__["_guest_quorum"] = {"l": l, "g": int(body.get("g") or 0), "members": members,
                                      "port": int(body.get("port") or 0), "active": bool(body.get("active", True))}
    fenced = dict(self.rsv_get("rsv_qlog").get("fenced") or {})
    if fenced.get("hold"):
        self.rsv_update("rsv_qlog", fenced={k: v for k, v in fenced.items() if k != "hold"})
    if first:
        log.info("кворум: состав от бота резерва пришёл — правило лидера")

def reserve_quorum_qcount_body(self) -> dict | None:
    """`qcount{y, v, r}` гость → бот резерва; None — счёта нет."""
    c = self.reserve_quorum_count()
    if not c:
        return None
    return {"y": int(c["y"]), "v": int(c["v"]), "r": str(c["role"])}

def reserve_quorum_for_guest(self) -> dict | None:
    """Сторона бота резерва: состав линии основы для её бота у меня — по `st.quo`
    второй стороны (её линия) и моей записи зондов; None — нечего."""
    peer = self.reserve_quorum_peer_line()
    if not peer.get("l") or not peer.get("members"):
        return None
    return {"l": str(peer["l"]), "g": int(peer.get("g") or 0), "members": list(peer["members"]), "port": quoprobe.port(),
            "active": bool(peer.get("active"))}            # линия выключена — гость не ограждается по голосам

def reserve_quorum_qcount_in(self, body: dict) -> None:
    self.__dict__["_guest_qcount"] = {"y": int(body.get("y") or 0), "v": int(body.get("v") or 0),
                                      "r": str(body.get("r") or ""), "at": timeutil.now_iso()}
