"""
codewin.py — часть пакета reserve (см. __init__): окно аварийного кода —
приём кода админа основы в боте резерва, когда голосов для переезда не
хватает. Окно открывает и закрывает кандидат кворума (quorum/candidate: в ходе
решения точек не хватило; вне решения — свой «не вижу», никто не видит,
большинства «нет» нет, Т-К21), ничья кворума — тихо (quorum/tie: тревогу с
кнопкой кода шлёт сама), и запасной сигнал по линку пары, когда линия без
кворума. Код из чата роли — транзитом в процесс открытия (M и K собирает
только он); итог — ответом на сообщение по ходу процесса (codewait), иначе
уведомлением (`reserve_code_failed`). Три попытки в час; нечитаемый ввод
попыткой не считается (`garbled`). Окно закрывается ДО запуска процесса
открытия. Окно, открывшееся снова в том же эпизоде: уведомление резерву не
повторяется, админу основы — ещё раз без звука (код ему снова нужен).
"""
from __future__ import annotations

import threading
import time

from awgbot.common import config
from awgbot.agent.kernel import rsvkeys

from awgbot.agent.kernel.events import To
from awgbot.agent.reserve.opening.opening import CODE_TRIES, CODE_WINDOW_S
from awgbot.proto import events as ev
from awgbot.render.reserve.quorum import OFF_PLAIN  # noqa: F401  — прежний путь из уведомлений — тот же объект
from awgbot.render.reserve.quorum_why import need_reason, off_code, off_words
import logging
from typing import Any

log = logging.getLogger("awgbot.services")

# Ввод кода в чате роли ждёт итог процесса открытия и отвечает на сообщение сам: срыв приёма, случившийся
# в этом же вызове, итог кода администратору основы событием не говорит (ответ — там), а «принять не
# удалось» администратору этого сервера — если он же и вводит код (`answered_here`). Отметка — на нить
# вызова: срыв, который в это же время доделывает такт, говорит итог, как прежде.
_ANSWER_HERE = threading.local()


def answered_here(self) -> bool:
    """Срыв приёма идёт в вызове ввода кода, а администратор этого сервера — среди адресатов итога
    кода (оба сервера ведёт один человек): ему отвечает чат ввода, «принять не удалось» (inbound
    `_take_fail_do`) ему не выпускается."""
    if not getattr(_ANSWER_HERE, "on", False):
        return False
    return int(config.ADMIN_ID) in set(self._code_window_to())

# Соседи прежнего слоя: имена ставит сборка прежнего пути при импорте — модуль их не импортирует.
codewait: Any = None                                # awgbot.domain.services.reserve.codewait
timeutil: Any = None                                # awgbot.util.timeutil
open_fail_pre_m: Any = None                         # awgbot.domain.services.reserve.inbound.open_fail_pre_m — в момент вызова
rn: Any = None                                      # awgbot.domain.notices.reserve — в момент вызова
rsvzone: Any = None                                 # awgbot.infra.rsvzone — в момент вызова
ReserveCodeWindowMixin: Any = None                  # прежний класс-примесь: собирает прежний путь


def reserve_code_window(self) -> dict:
    """{"open": bool, "since": iso} — приём кода открыт только в Н4."""
    cw = self.rsv_get("rsv_view").get("code") or {}
    return {"open": bool(cw.get("open")), "since": str(cw.get("since") or "")}

def reserve_code_window_set(self, open_: bool, *, since: str = "", n: int = 0, v: int = 0, t: int = 0,
                            by: str = "quorum", off_codes: list | None = None, quiet: bool = False) -> list[tuple]:
    """Окно кода кандидата: открыть — Т-К21 админу резерва и (если он открывал бота)
    админу основы с кнопкой кода; тот же эпизод снова — админу основы без звука;
    закрыть — взгляды вернулись (Т-РН3 админу основы, если его звали). off_codes — коды
    «голосование не включено» (Т-К21д, сигнал по линку пары): причина словами — по адресату
    (своему — как в карточке, администратору основы — без имени основы; слова — у шаблонов)."""
    view = self.rsv_get("rsv_view")
    cw = dict(view.get("code") or {})
    primary = self.reserve_peer_name()
    if open_:
        if cw.get("open") or cw.get("pending") or not self.reserve_zone_free():   # relay уступает открытию
            return []                                     # pending — окно закрыто на время ввода кода: его исход ещё впереди
        since = str(since or timeutil.now_iso())
        need = _need_fields(primary, since, n, v, t, off_codes)
        pid = self.reserve_peer_admin_id()
        # оба сервера ведёт один человек (по участнику, а не по номеру: основные аккаунты на серверах бывают
        # разными) — его чат здесь администраторский; иначе — аккаунты его роли, открывшие бот
        same = bool(pid) and self.reserve_self_peer_admin()
        to = [] if same else self.reserve_peer_admin_targets()
        if cw.get("episode") == since:
            # администратора основы при первом открытии не звали (он ещё не запускал бота), а теперь можно —
            # зовём сейчас: иначе до смены эпизода запроса кода он не получит
            late = bool(pid) and not cw.get("told") and bool(to)
            cw.update(open=True, by=by, told=bool(cw.get("told") or late))
            self.rsv_update("rsv_view", code=cw)
            if cw.get("told") and pid and same:
                # оба сервера ведёт один человек: повтор — тем же текстом, что первое открытие, без звука
                self.agent.events.emit(ev.evt_reserveQuorum_code_needed, "at_reserve_same",
                                       {**need, "peer_told": True}, quiet=True)
            elif cw.get("told") and pid and to:
                # позвали только сейчас — со звуком, как первое открытие; звали — повтор без звука
                self.agent.events.emit(ev.evt_reserveQuorum_code_needed, "at_primary", need,
                                       to=[To("peer_admin")], quiet=not late)
            return []
        # оба сервера ведёт один человек: он в этом чате, «не запускал бота» — не про него; запрос кода —
        # одним сообщением с кнопкой ввода, а не парой (себе и «администратору второго сервера»)
        opened = bool(to) or same
        if same:                                          # со звуком и кнопкой ввода — код у него самого
            self.agent.events.emit(ev.evt_reserveQuorum_code_needed, "at_reserve_same", {**need, "peer_told": opened})
        else:                                             # своему — без кнопки: код не у него
            self.agent.events.emit(ev.evt_reserveQuorum_code_needed, "at_reserve",
                                   {**need, "peer_told": opened, "same_admin": False}, actions=[])
        if pid and not same and to:
            self.agent.events.emit(ev.evt_reserveQuorum_code_needed, "at_primary", need, to=[To("peer_admin")])
        self.rsv_update("rsv_view", code={"open": True, "since": since, "told": bool(pid and opened), "tries": self._code_tries(cw),
                                          "episode": since, "by": by})
        log.warning("кворум: «%s» не вижу, голосов для переезда не хватает (не видят %d из %d, нужно %d) — приём кода открыт",
                    primary, n, v, t)
        return []
    if not cw.get("open"):
        return []
    self.rsv_update("rsv_view", code={"open": False, "closed_why": by, "closed_at": timeutil.now_iso(),
                                      "episode": str(cw.get("episode") or ""), "told": bool(cw.get("told")),
                                      "by": str(cw.get("by") or ""), "tries": self._code_tries(cw)})   # попытки — на час, не на окно
    log.info("кворум: приём аварийного кода закрыт (%s)", by)
    to = self._code_window_roles()
    if cw.get("told") and to and not quiet:
        fields = {"peer": primary, **({"me": str(config.SERVER_NAME)} if config.SERVER_NAME else {})}
        _window_closed(self.agent.events, by, fields, to)
    return []

def _code_window_to(self) -> list[int]:
    """Кому из администраторов основы — итог окна кода и попыток: один человек на обоих серверах —
    его чат администратора здесь; иначе аккаунты роли, открывшие бот; никто не открыл — основная
    привязка (как было до перечня открывших); пары нет — никому."""
    pid = self.reserve_peer_admin_id()
    if not pid:
        return []
    if self.reserve_self_peer_admin():
        return [int(config.ADMIN_ID)]
    return self.reserve_peer_admin_targets() or [int(pid)]

def _window_closed(events, by: str, fields: dict[str, object], to: list[To]) -> None:
    """Т-РН3 вариантом причины закрытия: пользователи едут сюда сами, связь по линку вернулась, второй
    сервер снова видят; прочее — голоса. Вариант — литералом в выпуске (его сверяет сторож мест выпуска)."""
    if by == "taken":
        events.emit(ev.evt_reserveQuorum_code_window_closed, "taken", fields, to=to)
    elif by == "link":
        events.emit(ev.evt_reserveQuorum_code_window_closed, "link", fields, to=to)
    elif by == "seen":
        events.emit(ev.evt_reserveQuorum_code_window_closed, "seen", fields, to=to)
    else:
        events.emit(ev.evt_reserveQuorum_code_window_closed, "quorum", fields, to=to)

def _code_window_roles(self) -> list[To]:
    """Те же адресаты (`_code_window_to`) ролью события: один человек на обоих серверах —
    администратор; иначе — администратор второго сервера (интерфейс шлёт открывшим бот, а никто
    не открыл — на основную привязку); пары нет — никому."""
    if not self.reserve_peer_admin_id():
        return []
    return [To("admin")] if self.reserve_self_peer_admin() else [To("peer_admin")]

def reserve_code_link_watch(self) -> list[tuple]:
    """Запасной сигнал окна кода (решение Р4, В): линия второго сервера без кворума
    (цифры, блок зондов, состав не подтверждён, ключи не у всех — кандидата нет) или свой
    зонд к ней слеп дольше предела (`active` из её последнего `st.quo` после её смерти
    остаётся true, а своего «не вижу» у слепого зонда не будет), а сама она не на связи по
    линку пары дольше T_up — окно кода с причиной; связь вернулась — закрыть. При слепом
    зонде шлюз, который её видит, окно не открывает и закрывает (факт против молчания)."""
    if not self.reserve_paired() or not hasattr(self, "reserve_quorum_peer_line"):
        return []
    line = self.reserve_quorum_peer_line()
    cw = dict(self.rsv_get("rsv_view").get("code") or {})
    tm_off = self.reserve_quorum_peer_timing_off() if hasattr(self, "reserve_quorum_peer_timing_off") else ""
    blind = bool(line.get("active")) and not tm_off and hasattr(self, "reserve_quorum_own_blind") \
        and bool(self.reserve_quorum_own_blind())
    c = self.__dict__.get("_rsv_qcand")
    down = self.reserve_peer_seen() == "down"
    if line.get("active") and not tm_off and not blind:   # цифры расходятся — кандидата нет, сигнал по линку
        if cw.get("open") and cw.get("by") == "link":
            own = str(getattr(c, "own", "") or "")
            if own == "new" and down:
                return []                                 # зонд ожил, а взгляда ещё нет — окно держу до факта
            if own == "uns":
                cw["by"] = "quorum"                       # кандидат и сам ждёт кода — тот же эпизод, без уведомлений
                self.rsv_update("rsv_view", code=cw)
                return []
            if own in ("see", "held"):
                return self.reserve_code_window_set(False, by="seen")   # ожившим зондом вижу её — Т-РН3 админу основы
            return self.reserve_code_window_set(False, by="link", quiet=True)   # дальше ведёт кандидат (Т-К21 — своим словом)
        return []
    seen = bool(blind and c is not None and c.see_nodes())   # слепой зонд: шлюз её видит — она жива
    if down and not seen and not cw.get("open"):
        if self.reserve_open_block(need_box=False):
            return []                                     # код ничего не откроет: готовность, зона, мои пользователи не здесь
        since = str(self.reserve_down_since() or "")
        up_s = int(self.reserve_quorum_timing().up_s) if hasattr(self, "reserve_quorum_timing") else 100
        try:
            if not since or timeutil.elapsed(timeutil.parse_iso(since)) < up_s:
                return []
        except ValueError:
            return []
        why = ([f"timing:{tm_off}"] if tm_off else []) + (["blind"] if blind else []) \
            + [str(w) for w in (line.get("why") or [])]
        return self.reserve_code_window_set(True, since=since, by="link", off_codes=why)
    if (not down or seen) and cw.get("open") and cw.get("by") == "link":
        return self.reserve_code_window_set(False, by="link" if not down else "quorum")
    return []

def reserve_code_window_quiet(self, open_: bool) -> list[tuple]:
    """Окно кода без уведомлений — ничья кворума: тревогу обоим админам шлёт
    quorum/tie (Т-К5в несёт кнопку кода), отбой — Т-К6."""
    view = self.rsv_get("rsv_view")
    cw = dict(view.get("code") or {})
    if open_ and self.reserve_zone_free():
        if not cw.get("open") and not cw.get("pending"):
            since = timeutil.now_iso()
            # эпизод прежнего окна продолжается — помнится и то, что администратора основы в нём уже звали
            self.rsv_update("rsv_view", code={"open": True, "since": since, "tries": self._code_tries(cw),
                                              "told": bool(cw.get("told")) if cw.get("episode") else False,
                                              "episode": str(cw.get("episode") or since), "by": "tie"})
            log.warning("резерв: ничья — приём аварийного кода открыт")
    elif not open_ and cw.get("open"):
        self.rsv_update("rsv_view", code={"open": False, "closed_why": "tie_over", "closed_at": timeutil.now_iso(),
                                          "episode": str(cw.get("episode") or ""), "told": bool(cw.get("told")),
                                          "tries": self._code_tries(cw)})
        log.info("резерв: приём аварийного кода закрыт (ничьей нет)")
    return []

def _code_block(self) -> str:
    cw = self.rsv_get("rsv_view").get("code") or {}
    if not (cw.get("open") or cw.get("pending")):       # pending — окно закрыто на время этого же ввода
        return "приём кода закрыт"
    return self.reserve_open_block()

def reserve_code_in(self, uid: int, text: str) -> dict:
    """Код из чата роли админа основы — транзитом в процесс открытия (M и K
    собирает только он). {"ok": True, "pending": True} — процесс запущен,
    итог придёт уведомлением; иначе {"ok": False, "why": closed | wrong |
    limit | busy, "left": n}. «wrong» здесь — код не разобран (контрольная
    сумма); не подошедший к пакету код процесс отдаст через `reserve_code_failed`."""
    if not self.reserve_code_sender_ok(int(uid)):
        log.warning("резерв: аварийный код не от админа основы (%s) — отказ", uid)
        return {"ok": False, "why": "closed"}
    if not self.reserve_code_window()["open"]:
        return {"ok": False, "why": "closed"}
    cw = dict(self.rsv_get("rsv_view").get("code") or {})
    tries = self._code_tries(cw)
    if len(tries) >= CODE_TRIES:
        return {"ok": False, "why": "limit", "left": 0}
    norm = rsvkeys.normalize(text) or ""
    try:
        rsvkeys.code_decode(norm)
    except ValueError:
        return {"ok": False, "why": "garbled", "left": max(0, CODE_TRIES - len(tries))}   # не код — не попытка подбора
    pkg_in = self.rsv_get("rsv_pkg_in")
    # окно закрывается ДО запуска: иначе такт голосования в окне между запуском и закрытием
    # видел бы taking при открытом окне и закрыл бы его «шлюз видит основу»
    cw.update(open=False, closed_why="used", closed_at=timeutil.now_iso(), pending=True)
    self.rsv_update("rsv_view", code=cw, moved_by={"code": True, "at": timeutil.now_iso()})
    secret = self.reserve_quorum_code_secret(norm) if hasattr(self, "reserve_quorum_code_secret") else None
    if secret is None:
        cw.update(open=True, closed_why="", pending=False)
        self.rsv_update("rsv_view", code=cw)
        log.warning("резерв: аварийный код введён, а ящика кода поколения пакета %s нет", pkg_in.get("m_gen"))
        return {"ok": False, "why": "open_failed", "checked": True, "left": max(0, CODE_TRIES - len(tries)),
                "reason": "данных для переезда нет: ящик кода не получен", "actions": []}
    actions = self.reserve_open_by_points(secret, "code", "H4")
    if self.reserve_in() != "taking":
        cw.update(open=True, closed_why="", pending=False)
        self.rsv_update("rsv_view", code=cw)
        return {"ok": False, "why": "busy", "actions": actions}
    # итог — по ходу процесса открытия: конверт ключа код снимает за секунды, и
    # «не подошёл» админ основы видит ответом на своё сообщение, а не уведомлением
    verdict = codewait.verdict()
    if verdict != "fail":
        return {"ok": True, "pending": verdict != "ok", "actions": actions}
    st = rsvzone.open_status()
    reason = str(st.get("reason") or "процесс открытия отказал")
    wrong = self._code_reason_wrong(reason)
    _ANSWER_HERE.on = True
    try:                                                  # окно снова открыто, попытка в счёт (reserve_code_failed)
        fail = self._take_fail(reason, pre_m=open_fail_pre_m(st))
    finally:
        _ANSWER_HERE.on = False
    left = max(0, CODE_TRIES - len(self._code_tries(dict(self.rsv_get("rsv_view").get("code") or {}))))
    return {"ok": False, "why": "wrong" if wrong else "open_failed", "checked": True, "left": left,
            "reason": reason, "actions": actions + fail}

def _code_reason_wrong(reason: str) -> bool:
    return any(w in reason for w in ("ключ пакета", "доли не сошлись", "аварийный код"))


def _code_tries(cw: dict) -> list:
    now = time.time()
    return [t for t in cw.get("tries") or [] if now - float(t) < CODE_WINDOW_S]

def _code_try_failed(self, cw: dict, why: str) -> dict:
    tries = self._code_tries(cw) + [time.time()]
    cw["tries"] = tries
    self.rsv_update("rsv_view", code=cw)
    log.warning("резерв: аварийный код %s (попытка %d из %d)", why, len(tries), CODE_TRIES)
    return {"ok": False, "why": "wrong", "left": max(0, CODE_TRIES - len(tries))}

def reserve_code_failed(self, reason: str) -> list[tuple]:
    """Процесс открытия по коду отказал: не подошёл (ключ пакета не снялся) —
    попытка в счёт, окно снова открыто, админу основы Т-РН3; иная причина —
    окно открыто, админу основы одной строкой."""
    cw = dict(self.rsv_get("rsv_view").get("code") or {})
    if not cw.get("pending"):
        return []
    to = [] if getattr(_ANSWER_HERE, "on", False) else self._code_window_roles()   # ответ — в чате ввода
    wrong = self._code_reason_wrong(reason)
    cw.update(open=True, pending=False, closed_why="")
    if wrong:
        res = self._code_try_failed(cw, "не подошёл")
        cw = dict(self.rsv_get("rsv_view").get("code") or {})
        cw.update(open=True, pending=False)
        self.rsv_update("rsv_view", code=cw)
        if to:
            self.agent.events.emit(ev.evt_reserveQuorum_code_wrong, "", {"left": int(res.get("left") or 0)}, to=to)
    else:
        self.rsv_update("rsv_view", code=cw)
        if to:
            self.agent.events.emit(ev.evt_reserveQuorum_code_open_failed, "",
                                   {"peer": self.reserve_peer_name(), "reason": reason}, to=to)
    return []

def _rn(self):
    return rn


def _need_fields(primary: str, since: str, n: int, v: int, t: int, off_codes: list | None) -> dict[str, object]:
    """Общие поля запроса кода (Т-К21): причина нехватки голосов и причина отключённого кворума —
    кодами; слова по ним каждому адресату свои — у шаблонов."""
    off = off_code(off_codes) if off_codes is not None else ""
    fields: dict[str, object] = {"peer": primary, "me": str(config.SERVER_NAME or ""), "since": since, "no": int(n),
                                 "voters": int(v), "threshold": int(t), "reason": need_reason(off, int(v))}
    if off:
        fields["off"] = off
    return fields


def rn_off_why(codes: list, primary: str = "") -> str:
    """Причина «голосование не включено» для уведомления — словами, по первому коду. primary —
    имя основы, когда адресат — админ резерва: свой зонд он видит так же, как в карточке
    («Зонд этого сервера к «Alpha» не работает»); пусто — админу основы."""
    return off_words(off_code(codes), primary)
