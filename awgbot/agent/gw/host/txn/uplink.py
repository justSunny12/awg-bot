"""uplink.py — транзакция конфига аплинка: журнал, ключи признания и конфиг, проба, фиксация либо откат.

Новый конфиг аплинка — одной транзакцией под замком обвязки, который на всё её время держит служба хоста
(`link.gw_uplink_begin` … `gw_uplink_end`): прогон юнита на загрузке иначе прочитал бы юнит до неё и записал
после со старыми ключами признания. Замок применения агента — без ожидания: его держит транзакция env + link до
четверти часа, и человек не должен смотреть на «применяю» всё это время.

Шаги: журнал (прежние ключи признания из юнита — до первого изменения: перезапуск агента дальше этой строки
откатит всё), начало у службы хоста (ключи в юнит, конфиг скриптом; копия прежнего — до итога), проба — свежее
рукопожатие за `UPLINK_PROBE_S`; вышло — итог `commit`, нет — откат (прежний конфиг байт в байт и прежние ключи
признания тем же вызовом, под тем же замком). Журнал есть, а транзакции нет (агент перезапустился посреди или
откат отложен) — тот же откат (`recover`). Журнал стирается, только когда откат исполнен или скрипт отказал по
существу: откат не исполнен (служба хоста занята, недоступна, без скриптов, срок вышел) — журнал остаётся, откат
повторит такт. Отказ начала, кроме «занята» и отказа формы, — исход неизвестный (служба хоста могла записать ключи в
юнит и начать скрипт): откат полный; отказ формы (`invalid`: белый список, вид конфига) служба хоста даёт до замка
и до ключей — ничего не тронуто, отката нет.

Журнал живёт в базе агента: запись в неё посреди изменений на хосте может не пройти (место на карте кончилось,
база занята). Первая запись журнала — до любых изменений: не прошла — `refused{why: write}`, на хосте ничего не
тронуто. Уборка журнала после удачной пробы не мешает итогу `commit` (иначе замок обвязки оставался бы у
службы хоста до предельного срока, а оставшийся журнал откатил бы рабочий аплинк): такой журнал помнится процессом
и в нём не откатывается. Запись или уборка журнала в откате не прошла — откат считается отложенным: журнал (или его
прежний вид) остаётся, откат повторит такт. Есть ли журнал, процесс помнит поверх базы: пишет и убирает его только
эта транзакция, поэтому база читается один раз — при сборке, до запуска потоков (первое чтение посреди работы
могло бы затереть память, записанную транзакцией другого потока), а такт без журнала её не читает.

Отпечаток стоящего аплинка в фактах такта транзакция правит сама (снимок берёт его оттуда): встал новый конфиг или
новые ключи признания — новый; исход не узнан (откат не исполнен или не вернул прежнее, ключи могли записаться) или
исполнен откат прерванной транзакции (прежний конфиг агенту не известен) — «не узнать» до следующего обхода; ничего
не тронуто или прежнее вернулось — прежний. Отложенный откат прерванной транзакции (`recover`) отпечаток не трогает
при отказе «позже» (вызов, как правило, не дошёл до службы хоста); срок, обрыв или исполненный откат с неубранным
журналом — «не узнать»: откат мог пройти, и прежний конфиг встал бы при отпечатке нового. `busy` служба хоста даёт и
после отработавшего скрипта отката (замок правки юнита не дождались) тем же кодом, что до него: тогда прежний
отпечаток держится до такта — гасить на каждом `busy` значило бы гасить его на каждом прогоне обвязки.
"""
from __future__ import annotations

import logging
from typing import Callable, Final, Literal

from awgbot.agent.gw.host import lock as lk
from awgbot.agent.gw.host._host import Ifaces, Rig
from awgbot.agent.gw.host.facts import Facts
from awgbot.agent.gw.host.lock import Reasserter
from awgbot.agent.gw.host.model import APPLYING, UPLINK_PROBE_S, Recovered, UplinkPut, UplinkState
from awgbot.agent.gw.host.probe import Prober, reads
from awgbot.agent.gw.host.store import Journal, Store, WriteFailed
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.host import HostRefused, later
from awgbot.agent.wire.gwchan import wgconf
from awgbot.agent.wire.gwchan.doc import UplinkConf
from awgbot.core.link.model import GwEnv, GwEnvKey, UplinkKeys
from awgbot.proto.errors import HostRefusal
from awgbot.proto.types import WgKey, sys_text

log = logging.getLogger("awgbot.gateway")

FRESH_S: Final = 60                    # рукопожатие аплинка моложе — поднялся
PROBE_POLL_S: Final = 3
COMMIT_TRIES: Final = 3                # итог «принято» при ответе «позже» зовём столько раз
COMMIT_RETRY_S: Final = 2.0            # с паузой
FRESH_IF: Final = "awg0"               # первый аплинк шлюза, подключённого командой (как у скрипта обвязки)
# отказы скрипта до установки: на диске ничего не менялось (замок у службы хоста — итог его отпускает);
# интерфейс выхода (`wan_unknown`, `arg_shape`) скрипт определяет до установки аплинка
BEFORE_INSTALL: Final = frozenset({"conf_rejected", "uplink_no_table_off", "uplink_backup", "uplink_write",
                                   "usage", "uplink_unnamed", "wan_unknown", "arg_shape"})
_BROKEN: Final = frozenset({"io", "closed", "write"})     # `unavailable`: вызов оборвался — исход неизвестен
FOREIGN: Final = "uplink_foreign"      # туннель на месте аплинка — не свой: не трогаем
JOURNAL_WRITE: Final = "write"         # журнал не записан в базу агента до начала — общий код «не записано»

Back = Literal["ok", "failed", "later"]


class Busy(Exception):
    """Замок агента или обвязки занят — транзакция не начиналась."""


def _key(value: str) -> WgKey | None:
    return WgKey(value) if value else None


def _code(r: HostRefusal) -> str:
    return (r.why or r.code)[:32]


def _soon(r: HostRefusal) -> bool:
    """Повторить позже: служба хоста занята или недоступна (ничего не исполнено) либо вызов оборвался или не
    уложился в срок (исход неизвестен, но итог идемпотентен: копии нет — «unchanged», ключи — те же)."""
    return later(r) or r.code == "timeout" or (r.code == "unavailable" and r.why in _BROKEN)


def _undone(r: HostRefusal) -> bool:
    """Откат службой хоста не исполнен — журнал остаётся: отказ операции значит «прогон не начат» (занята,
    недоступна, нет каталога скриптов) либо исход неизвестен (срок, обрыв). Без журнала прежний аплинк и прежние
    ключи признания не вернулись бы никогда; повтор — тактом. Отказ формы (`invalid`) повтором не лечится."""
    return r.code != "invalid"


def state_of(back: Back) -> UplinkState:
    return "reverted" if back == "ok" else ("revert_pending" if back == "later" else "revert_failed")


class UplinkTxn:
    def __init__(self, *, rig: Rig, ifaces: Ifaces, store: Store, reasserter: Reasserter, prober: Prober, facts: Facts,
                 clock: Clock, monotonic: Callable[[], float], sleep: Callable[[float], None]) -> None:
        self._rig: Final = rig
        self._facts: Final = facts
        self._ifaces: Final = ifaces
        self._store: Final = store
        self._rs: Final = reasserter
        self._prober: Final = prober
        self._clock: Final = clock
        self._monotonic: Final = monotonic
        self._sleep: Final = sleep
        self._back_why = ""
        self._back_detail = ""
        self._back_unsure = False               # `later` отката: вызов дошёл — откат мог исполниться
        self._kept: str | None = None          # `at` журнала зафиксированной транзакции, который не убрался
        self._has: bool = store.journal() is not None   # журнал в базе есть; пишут `_put` и `_drop` под замком

    # ── журнал ──────────────────────────────────────────────────────────────
    def pending(self) -> bool:
        """Журнал транзакции, которую ещё откатывать, есть. Журнал зафиксированной, который не убрался, — нет."""
        if not self._present():
            return False
        if self._kept is None:
            return True
        j = self._store.journal()
        return j is not None and j.at != self._kept

    def _present(self) -> bool:
        """Есть ли журнал: память, прочитанная из базы в конструкторе (пишут её `_put` и `_drop`)."""
        return self._has

    def _put(self, j: Journal) -> None:
        """Записать журнал; не прошло в базу — `WriteFailed`, память не трогается: прежний вид в базе цел."""
        self._store.journal_put(j)
        self._has = True

    def _drop(self) -> bool:
        """Убрать журнал; не прошло в базу — строка журнала процесса. Ответ — убран ли."""
        try:
            self._store.journal_drop()
        except WriteFailed as e:
            log.warning("gateway: журнал транзакции аплинка не убран: %s", e)
            return False
        self._has = False
        return True

    # ── откат ───────────────────────────────────────────────────────────────
    def back(self, iface: str, j: Journal | None) -> Back:
        """Откат одним вызовом службы хоста под её замком: прежний конфиг (если скрипт успел поставить новый) и
        прежние ключи признания из журнала. `ok` — прежнее на месте, журнал прочь; `failed` — скрипт отказал по
        существу (причина — `_back_why`), журнал прочь: повтор ничего не даст; `later` — откат не исполнен (отказ
        операции, кроме формы): журнал остаётся с отметкой «откат отложен», откат повторит такт. Журнал не убрался
        (отказ записи в базу) — тоже `later`: он цел, повтор отката безвреден (прежнее на место ещё раз). Отметка
        «откат отложен» не записалась — журнал остаётся без неё, откат всё равно отложен."""
        self._back_why = self._back_detail = ""
        self._back_unsure = False
        restore = UplinkKeys(_key(j.pub or "") if j else None, _key(j.prev_pub or "") if j else None)
        try:
            got = self._rig.gw_uplink_end(iface, False, restore)
        except HostRefused as e:
            if _undone(e.refusal):
                self._back_why, self._back_detail = _code(e.refusal), e.refusal.detail
                # «позже» — вызов не дошёл; `busy` бывает и после исполненного отката (не различить): до такта
                self._back_unsure = not later(e.refusal)
                if j is not None and not j.pending:
                    try:
                        self._put(Journal(j.iface, j.pub, j.prev_pub, j.at, pending=True))
                    except WriteFailed as w:
                        log.warning("gateway: отметка отложенного отката аплинка не записана: %s", w)
                log.warning("gateway: откат конфига аплинка отложен: %s", e)
                return "later"
            self._back_why, self._back_detail = _code(e.refusal), e.refusal.detail
            log.warning("gateway: прежний конфиг аплинка не вернулся: %s", e)
            return "failed" if self._drop() else "later"
        if not self._drop():
            if got.end != "ok":
                self._back_why, self._back_detail = str(got.why or got.end)[:32], sys_text(got.text)
            self._back_unsure = True                       # откат исполнен, журнал остался
            return "later"
        if got.end != "ok":
            self._back_why, self._back_detail = str(got.why or got.end)[:32], sys_text(got.text)
            log.warning("gateway: прежний конфиг аплинка не вернулся: %s", got.why)
            return "failed"
        return "ok"

    def _recover_locked(self) -> Recovered | None:
        """Под замками: журнал есть — транзакция прервана перезапуском или откат отложен; прежнее назад."""
        if not self._present():
            return None
        j = self._store.journal()
        if j is None:
            self._has = False
            return None
        if self._kept is not None and j.at == self._kept:
            # журнал зафиксированной транзакции, который не убрался: откатывать нечего, только убрать
            if self._drop():
                self._kept = None
            return None
        got = self.back(j.iface or self._prober.uplink_if(), j)
        if got == "later":
            if self._back_unsure:                          # откат мог пройти: стоит, может быть, прежний
                self._facts.uplink_printed(None)
            raise Busy()                                   # журнал цел — следующим тактом
        self._facts.uplink_printed(None)
        ok = got == "ok"
        log.warning("gateway: %s — прежний %s", "отложенный откат конфига аплинка" if j.pending
                    else "применение конфига аплинка прервано перезапуском", "на месте" if ok else "не вернулся")
        return Recovered(ok=ok, interrupted=not j.pending, back_detail=self._back_detail)

    def recover(self) -> Recovered | None:
        """Журнал есть, а замок применения свободен — откат. Замки заняты (транзакция идёт, обвязка занята) или
        журнала нет — `None`."""
        if not self._present():
            return None
        if not self._rs.lock.acquire(blocking=False):
            return None
        try:
            return self._recover_locked()
        except Busy:
            log.info("gateway: откат прерванного применения аплинка отложен")
            return None
        finally:
            self._rs.lock.release()

    # ── ключи признания ─────────────────────────────────────────────────────
    def keys_put(self, up: UplinkConf) -> UplinkPut:
        """Только ключи признания — строки юнита; стоящий конфиг аплинка ими признаётся, переподнимать нечего.
        Под замком обвязки у службы хоста: прогон юнита не перепишет их старыми."""
        try:
            now = self._rig.gw_env()
            if (str(now.gateway_pubkey or ""), str(now.gateway_prev_pubkey or "")) == (up.pubkey, up.prev_pubkey):
                return UplinkPut("applied")
        except HostRefused:
            pass                                           # не прочитались — пишем: сравнивать не с чем
        if not self._rs.lock.acquire(blocking=False):
            raise lk.busy(APPLYING)
        try:
            self._recover_locked()
            parts: tuple[tuple[GwEnvKey, str], ...] = (("gateway_pubkey", up.pubkey),
                                                       ("gateway_prev_pubkey", up.prev_pubkey))
            drop = tuple(n for n, v in parts if not v)
            self._rig.gw_env_put(GwEnv(gateway_pubkey=_key(up.pubkey), gateway_prev_pubkey=_key(up.prev_pubkey)),
                                  drop)
            conf, read = reads.uplink_read(self._rig)
            self._facts.uplink_printed(reads.uplink_print_of(conf, up.pubkey, up.prev_pubkey) if read else None)
        except Busy:
            raise lk.busy(APPLYING) from None
        except HostRefused as e:
            if later(e.refusal):
                raise lk.busy(APPLYING) from None
            self._facts.uplink_printed(None)               # ключи могли записаться
            return UplinkPut("refused", why=_code(e.refusal), detail=e.refusal.detail)
        finally:
            self._rs.lock.release()
        self._prober.forget()
        return UplinkPut("applied")

    # ── транзакция ──────────────────────────────────────────────────────────
    def put(self, up: UplinkConf, fresh: bool = False, wait: int = 20) -> UplinkPut:
        """Новый конфиг аплинка одной транзакцией — см. шапку. `fresh` — первый аплинк шлюза, подключённого
        командой: интерфейса ещё нет — имя по умолчанию скрипта обвязки. `wait` — сколько служба хоста ждёт замка
        обвязки (такт — 0). Чужого не трогаем: интерфейс, найденный догадкой «единственный не-линк», и имя по
        умолчанию, которое уже носит живой интерфейс или конфиг, — только свои (`_ours`); чужой — отказ до замка и
        журнала, и документу, и такту. Интерфейсы не прочитаны — занято: «не узнать» — не «аплинка нет»."""
        iface, how = self._prober.uplink_found()
        if how == "unread":
            raise lk.busy(APPLYING)
        if not iface and fresh:
            iface, how = FRESH_IF, "fresh"
        if not iface:
            return UplinkPut("refused", why="uplink_unnamed")
        if how in ("only", "fresh") and not self._ours(iface, up, fresh=how == "fresh"):
            log.warning("gateway: туннель AWG %s на шлюзе не признан своим ни по одному ключу — конфиг аплинка не "
                        "применён, туннель не тронут", iface)
            return UplinkPut("refused", why=FOREIGN)
        if not self._rs.lock.acquire(blocking=False):
            raise lk.busy(APPLYING)
        try:
            self._recover_locked()
            return self._txn(up, iface, wait)
        except Busy:
            raise lk.busy(APPLYING) from None
        finally:
            self._rs.lock.release()

    def _ours(self, iface: str, up: UplinkConf, *, fresh: bool = False) -> bool:
        """Интерфейс — свой аплинк: ключ устройства его конфига — ключ документа (новый или прежний: сервер сам
        называет устройство шлюза) или ключ признания юнита. Чужой туннель (поставлен руками, другим писателем) не
        трогается: конфига в каталоге AWG нет или в нём нет закрытого ключа — не свой. Исключение — имя по умолчанию
        первого аплинка (`fresh`): ни конфига, ни живого интерфейса с этим именем — место свободно. Интерфейсы,
        конфиг или юнит не прочитаны — занято (`busy{why: applying}`): «не узнать» — не «чужой», сервер повторит."""
        try:
            pub = str(self._ifaces.params(iface).pub)
        except HostRefused as e:
            r = e.refusal
            if r.code == "invalid":
                return fresh and not self._live(iface)
            if r.code == "failed" and r.why == "no_private_key":
                return False
            raise lk.busy(APPLYING) from None
        if pub in (up.pubkey, up.prev_pubkey):
            return True
        try:
            now = self._rig.gw_env()
        except HostRefused:
            raise lk.busy(APPLYING) from None
        return pub in (str(now.gateway_pubkey or ""), str(now.gateway_prev_pubkey or ""))

    def _live(self, iface: str) -> bool:
        """Интерфейс с этим именем есть в ядре; не прочитано — занято."""
        try:
            return iface in (str(n) for n in self._ifaces.names())
        except HostRefused:
            raise lk.busy(APPLYING) from None

    def _txn(self, up: UplinkConf, iface: str, wait: int) -> UplinkPut:
        host = self._rig
        try:
            conf = wgconf.to_lines(up.conf, "uplink")
        except wgconf.WgConfError as e:
            return UplinkPut("refused", why="conf_rejected", detail=sys_text(f"{e.why} {e.where}"))
        try:
            # прежние ключи признания — из юнита: не прочитались — отказ до любых изменений, а не «строк не было»
            now = host.gw_env()
        except HostRefused as e:
            if later(e.refusal):
                raise Busy() from None
            return UplinkPut("refused", why=_code(e.refusal), detail=e.refusal.detail)
        j = Journal(iface=iface, pub=str(now.gateway_pubkey) if now.gateway_pubkey else None,
                    prev_pub=str(now.gateway_prev_pubkey) if now.gateway_prev_pubkey else None,
                    at=str(self._clock.moment()))
        try:
            self._put(j)
        except WriteFailed as e:
            # до любых изменений на хосте: без журнала транзакцию не начинаем (перезапуск посреди было бы нечем
            # откатить) — конфиг не применён, прежний на месте
            log.warning("gateway: журнал транзакции аплинка не записан — конфиг аплинка не применён: %s", e)
            return UplinkPut("refused", why=JOURNAL_WRITE, detail=sys_text(str(e)))
        self._kept = None                                  # прежний журнал перезаписан этим
        keys = UplinkKeys(_key(up.pubkey), _key(up.prev_pubkey))
        try:
            begun = host.gw_uplink_begin(conf, iface, keys, max(0, min(20, int(wait))))
        except HostRefused as e:
            if later(e.refusal):                           # до службы хоста не дошло — ничего не тронуто
                self._drop()
                raise Busy() from None
            if e.refusal.code == "invalid":
                # форма и белый список — до замка и до ключей: на хосте ничего не тронуто, откатывать нечего
                self._drop()
                log.warning("gateway: конфиг аплинка с сервера отвергнут службой хоста: %s", e)
                return UplinkPut("refused", why=_code(e.refusal), detail=e.refusal.detail)
            back = self.back(iface, j)
            log.warning("gateway: начало транзакции аплинка оборвалось (%s) — откат: %s", e, back)
            return self._failed(state_of(back), _code(e.refusal), e.refusal.detail)
        if begun.end != "ok":
            # отказ до установки — на диске ничего, но замок у службы хоста: итог (без копии — «unchanged») его
            # отпускает
            refused = begun.end == "refused" and begun.why in BEFORE_INSTALL
            back = self.back(iface, j)
            log.warning("gateway: конфиг аплинка с сервера не применился: %s", begun.why or begun.end)
            state: UplinkState = "refused" if refused and back == "ok" else state_of(back)
            return self._failed(state, str(begun.why or begun.end), sys_text(begun.text))
        if begun.how == "installed" and not self._probe(iface):
            back = self.back(iface, j)
            return self._failed(state_of(back), "no_handshake", "")
        # сначала журнал прочь, потом копию: сбой между ними оставит лишь копию прежнего (её уберёт следующая
        # транзакция), а не откат ключей при новом конфиге; журнал не убрался — итог всё равно, а журнал помним
        if not self._drop():
            self._kept = j.at
        self._commit(iface)
        self._prober.forget()
        self._facts.uplink_printed(reads.uplink_print_of(conf, up.pubkey, up.prev_pubkey))
        return UplinkPut("applied")

    def _commit(self, iface: str) -> None:
        """Итог «принято»; «позже» (служба хоста перегружена, вызов оборвался) — повтор: журнала уже нет, такт итог
        не дозовёт, а замок обвязки без итога остался бы у службы хоста до предельного срока."""
        for left in range(COMMIT_TRIES - 1, -1, -1):
            try:
                got = self._rig.gw_uplink_end(iface, True, None)
            except HostRefused as e:
                if _soon(e.refusal) and left:
                    self._sleep(COMMIT_RETRY_S)
                    continue
                log.warning("gateway: копия прежнего аплинка не убрана: %s", e)
                return
            if got.end != "ok":
                log.warning("gateway: копия прежнего аплинка не убрана: %s", got.why)
            return

    def _probe(self, iface: str) -> bool:
        deadline = self._monotonic() + UPLINK_PROBE_S
        while True:
            hs, age = reads.handshake(self._ifaces, iface, self._clock, FRESH_S)
            if hs == "fresh" and age is not None:
                return True
            if self._monotonic() >= deadline:
                return False
            self._sleep(PROBE_POLL_S)

    def _failed(self, state: UplinkState, why: str, detail: str) -> UplinkPut:
        if state in ("revert_failed", "revert_pending"):
            self._facts.uplink_printed(None)
        return UplinkPut(state, why=why[:32], detail=sys_text(detail), back_why=self._back_why[:32],
                         back_detail=sys_text(self._back_detail))


__all__ = ["BEFORE_INSTALL", "COMMIT_RETRY_S", "COMMIT_TRIES", "FRESH_IF", "JOURNAL_WRITE", "UplinkTxn", "state_of"]
