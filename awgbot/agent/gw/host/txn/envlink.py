"""envlink.py — транзакция env + link: строки юнита обвязки и конфиг линка одним шагом, проба, откат.

Подсети соседей и подсеть пользователей живут и в юните, и в `AllowedIPs` конфига линка: применять их порознь
значит снова получить «зелёная сверка при неработающем доступе». Поэтому env и link — одна транзакция: юнит,
конфиг линка, проба рукопожатия (только после перезапуска линка), перевыставление; отказ на любом шаге — юнит
прежними строками, прежний конфиг линка, перевыставление.

Перезапуск юнита обвязки служба хоста отрезает по сроку своего вызова, а юнит идёт дальше (на свежем VPN-транзите
он ставит пакеты — минуты): итог ждём опросом юнита до `REASSERT_WAIT_S` от начала перезапуска и, если он всё ещё
запускается, ещё до `UNIT_WAIT_S`. Иначе ответ «ещё применяю» ушёл бы раньше итога, а повтор того же документа
увидел бы новые строки уже стоящими и ответил «без изменений» без итога и без отката. Состояние юнита читается у
службы хоста — отдельного процесса: «не узнать» ожидание не кончает, а после срока судится как «запускается» —
`retry{still_applying}` без отката (откат перезапустил бы юнит посреди apt). Снятый по сроку прогон, упавший потом, —
откат, как у прогона, упавшего в срок: юнит в паузе перед своим перезапуском прогона не ведёт, и ждать его нечего.

Исход записи строк юнита или постановки конфига линка, которого агенту не узнать (срок вызова вышел, вызов
оборвался, служба хоста не ответила по существу), — `retry{unknown}` без отката, как у постановки конфига линка
смены ключей: служба хоста — отдельный процесс, запись могла пройти, скрипт — ещё идти, и откат поверх него — тот же
второй прогон посреди первого. «Не встало» (`failed` с откатом) — когда это известно, и когда скрипт снят по сроку:
служба хоста отвечает так, только сняв его всей группой, — второго прогона поверх нет, а хост остался посередине
(новый конфиг лёг, линк опущен или не доведён), и без отката канал к серверу, идущий по линку, пропал бы вместе с
повтором документа. Вызов не дошёл до службы хоста (временный отказ на чтении прежнего конфига линка или на его
постановке) — линк не тронут: возвращаются только строки юнита, `retry{busy}`, как при занятой обвязке. Служба хоста
отказала в постановке конфига линка до прогона скрипта — линк тоже не тронут: возвращаются только строки юнита, без
постановки прежнего конфига (тот же вызов отказал бы так же) и без перевыставления (обвязка стоит по прежним
строкам, они вернулись байт в байт), `failed{link_not_run}`. Прежний
конфиг линка, не вернувшийся в откате, ответ называет (`back`), а не только строка журнала: иначе отвечали бы как при
исполненном откате, когда линк стоит на новом, не поднявшемся конфиге.

Прежний конфиг линка (и прежние строки юнита, если менялись) — журналом в базе (`linkback`, `store.link_txn`) до первой
записи на хосте: не записался — `failed{store_write}`, ничего не тронуто. Перезапуск агента посреди пробы, неизвестный исход и прежний
конфиг, не вернувшийся в откате, оставляли бы мёртвым линк, по которому пришла бы правка, — такт (`recover`) возвращает
прежнее, пока оно не встанет. Исход известен (линк встал, прежний вернулся, скрипт не запускался) — журнал прочь.

«Применено» — это ещё и «обвязка прошла по новым строкам», а судить «изменилось ли» можно только по файлам: после
неизвестного исхода, `still_applying` или перезапуска агента посреди транзакции повтор того же документа увидел бы
всё стоящим и ответил «без изменений» при обвязке, стоящей по прежним строкам. Поэтому до первой записи на хосте
ставится долг перевыставления (`store.owed`, в базе — переживает перезапуск агента); запись до первого изменения —
не «посреди изменений на хосте», довод абзаца выше её не касается. Не записался — `failed{store_write}`, ничего не
тронуто. Снимает его прогон обвязки с исходом «перевыставлено» (транзакция, откат, такт, «🚑») и выход «ничего не
тронуто», если долг поставлен этой транзакцией: строки юнита не записаны (вызов до службы хоста не дошёл, она
отвергла их до записи) либо записанные вернулись байт в байт, а линк не тронут. Прочий отказ записи строк и
неизвестный исход долг оставляют: юнит мог быть переписан. Повтор без
изменений при стоящем долге — не «без изменений»: обвязка запускается — `retry{still_applying}`; иначе
перевыставление — `ok` либо `failed{reassert}` с `back = unit_restore` (строки стоят новые, обвязка по ним не
прошла, прежнее не возвращалось). Откат, чьё перевыставление не вышло, долг оставляет — довыставит такт.

Перевыставление (`reassert_for`) сначала ждёт юнит: запускается или не узнать — не перезапускает, ответ как у срока.
Окно между проверкой юнита в начале транзакции и перевыставлением — минуты (запись, линк, проба), и запуск обвязки,
вставший за это время, перезапуск убил бы посреди apt. Поздний `active` повышается до «перевыставлено» (и долг
снимается) только после `timeout` без отметки — перезапуск начат (служба хоста сняла свой вызов по сроку, юнит
прочитан запускающимся); после `timeout{UNSURE}` начат ли он, не узнано: ответ — `retry{still_applying}`, долг стоит,
довыставят повтор документа или такт. Откат ставит отметку перевыставления до своего перезапуска — общее окно
такта не перезапускает юнит сразу после отката.

Отпечаток стоящего конфига линка в фактах такта транзакция правит сама (снимок берёт его оттуда): конфиг линка встал
(`ok` или `retry{still_applying}` с линком в `changed`) — новый; исход не узнан (`retry{unknown}`, откат не вернул
прежний линк) — «не узнать» до следующего обхода; служба хоста не запускала скрипт (`link_not_run`), линк не трогали
или вернули — прежний. Конфига линка до транзакции не было, а скрипт её конфиг запускал и транзакция не встала
(`link_refused`, `no_handshake`, `reassert`) — тоже «не узнать»: возвращать нечего, ни откат, ни скрипт новый не
снимают. Повтор по долгу ответил `ok` — отпечаток присланного линка: сравнение под замком только что прочитало
стоящий конфиг и нашло его равным присланному; линка в документе нет — «не узнать» (конфиг мог лечь прошлым вызовом,
чей ответ потерян). «Не узнать» серверу не безразлично: раздел, не названный в снимке, он считает расходящимся и шлёт
документ ещё раз — поэтому только когда транзакция и правда не знает, что стоит.
"""
from __future__ import annotations

import logging
from typing import Callable, Final, Literal, TypeVar

from awgbot.agent.gw.host import lock as lk
from awgbot.agent.gw.host._host import Ifaces, Rig, Routes
from awgbot.agent.gw.host.facts import Facts
from awgbot.agent.gw.host.lock import Reasserter
from awgbot.agent.gw.host.model import (APPLYING, LINK_PROBE_S, REASSERT_WAIT_S, UNIT_WAIT_S, UNSURE, Applied,
                                        ApplyBack, ApplyHow, ApplyWhy, Reasserted)
from awgbot.agent.gw.host.probe import Prober, reads
from awgbot.agent.gw.host.store import Store, WriteFailed
from awgbot.agent.gw.host.txn import envmap
from awgbot.agent.gw.host.txn.linkback import LINK_LOST, LinkBack, conf_print, stamped
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.host import HostRefused, later, unsure
from awgbot.agent.wire.gwchan import prints, wgconf
from awgbot.agent.wire.gwchan.doc import EnvKey, EnvPut, LinkConf
from awgbot.core.link.model import Conf, GwEnv, GwEnvPut
from awgbot.core.model import Ran
from awgbot.proto.errors import ApiError, HostRefusal
from awgbot.proto.types import Net4, sys_text

log = logging.getLogger("awgbot.gateway")
H = TypeVar("H")

FRESH_S: Final = 60                    # рукопожатие моложе — линк жив
PROBE_POLL_S: Final = 3                # опрос рукопожатия в пробе
SETTLE_BEFORE_S: Final = 120           # обвязка запускается до начала транзакции — ждём столько, дальше — «занято»
UNIT_BACK_S: Final = 120               # строки юнита в откате: обвязка у службы хоста занята — повторяем столько
# отказы службы хоста, при которых скрипт не запускался: конфиг не встал, прежний на месте
_NOT_RUN: Final = frozenset({"invalid", "denied", "limit", "stale"})
# `failed` до прогона по договору службы хоста: юнит не прочитан, временный файл конфига не записан, программа не
# запустилась
_NOT_RUN_FAILED: Final = frozenset({"read", "write", "spawn"})
# `failed` записи строк юнита, при которых юнит не переписан: служба хоста не прочитала его до записи
_ENV_UNWRITTEN: Final = frozenset({"read"})
# транзакция не встала после запуска скрипта с её конфигом: без прежнего конфига линка новый мог остаться
_LINK_LEFT: Final = frozenset({"link_refused", "no_handshake", "reassert"})

Changed = tuple[EnvKey | Literal["link"], ...]


def why_of(r: HostRefusal) -> str:
    return sys_text(f"{r.op}: {r.code} {r.why} {r.detail}".strip())


def known(r: HostRefusal) -> bool:
    """Исход постановки конфига линка известен — конфиг не встал: служба хоста отвергла его до прогона скрипта
    (форма, белый список, права, предел), каталога скриптов нет или скрипт не запускался (`failed{read | write |
    spawn}`). Прочее (срок, обрыв, внутренний отказ, иной `failed`) — исход неизвестен."""
    return (r.code in _NOT_RUN or (r.code == "unavailable" and r.why == "scripts")
            or (r.code == "failed" and r.why in _NOT_RUN_FAILED))


def _put_unsure(r: HostRefusal) -> bool:
    """Исход записи строк юнита неизвестен: вызов ушёл и ответа нет (`unsure`) или служба хоста не ответила по
    существу (`unavailable` иной причины). `failed` — ответ по существу: строки не записаны."""
    return unsure(r) or r.code == "unavailable"


class EnvLink:
    def __init__(self, *, rig: Rig, routes: Routes, ifaces: Ifaces, reasserter: Reasserter, prober: Prober,
                 facts: Facts, store: Store, clock: Clock, monotonic: Callable[[], float],
                 sleep: Callable[[float], None]) -> None:
        self._rig: Final = rig
        self._back: Final = LinkBack(rig=rig, ifaces=ifaces, store=store, reasserter=reasserter, prober=prober,
                                     clock=clock, monotonic=monotonic)
        self._facts: Final = facts
        self._routes: Final = routes
        self._ifaces: Final = ifaces
        self._clock: Final = clock
        self._rs: Final = reasserter
        self._prober: Final = prober
        self._monotonic: Final = monotonic
        self._sleep: Final = sleep
        self._stood: Conf | None = None         # стоящий конфиг линка, прочитанный сравнением под замком
        self._no_prev = False                   # прочитано под замком: конфига линка до транзакции не было

    # ── общее ───────────────────────────────────────────────────────────────
    def iface_nets(self) -> tuple[Net4, ...]:
        """Подсети интерфейса шлюза по умолчанию — с ними `AllowedIPs` линка пересекаться не вправе; тот же список
        уходит второму рубежу (скрипту). Не прочитать — правило без этой части."""
        try:
            dev = self._routes.default_route().dev
            return tuple(self._routes.link_routes(str(dev)))[:16] if dev else ()
        except HostRefused:
            return ()

    def probe_link(self, link_if: str, since: float) -> bool:
        """После перезапуска линка — до `LINK_PROBE_S` ждём свежее рукопожатие не раньше перезапуска (`since` —
        момент по часам стены перед постановкой): рукопожатие прежнего конфига — не довод, что новый поднялся."""
        deadline = self._monotonic() + LINK_PROBE_S
        while True:
            hs, age = reads.handshake(self._ifaces, link_if, self._clock, FRESH_S)
            if hs == "fresh" and age is not None and self._clock.now().timestamp() - int(age) >= int(since):
                return True
            if self._monotonic() >= deadline:
                return False
            self._sleep(PROBE_POLL_S)

    def reassert_for(self, limit: float) -> tuple[Reasserted, str]:
        """Перезапуск юнита обвязки (замок применения у вызывающего) и, если служба хоста отрезала его по сроку
        вызова, ожидание, пока обвязка запускается (`activating`, после отказа — `retrying`), до `limit` секунд от
        начала. Перед перезапуском — то же ожидание: юнит запускается и после него — перезапуска нет, ответ `timeout`
        (поверх идущего прогона);
        юнит не узнать — тоже без перезапуска, `timeout{UNSURE}`. Ответ — исход перезапуска и слово `gw.host` о юните
        после ожидания (`lock.unit_state`; `""` — не ждали: служба хоста дала итог сама или исход не узнан — замок
        применения не держим ради ожидания, по которому ничего не решить)."""
        start = self._monotonic()
        state = self._rs.settled(limit)
        if state in lk.RUNNING:
            return Reasserted("timeout"), state
        if state in lk.HOLD:
            return Reasserted("timeout", why=UNSURE), state
        got = self._rs.run(max(0.0, limit - (self._monotonic() - start)))
        if got.state != "timeout" or got.why == UNSURE:    # ждать незачем: поздний `active` тут не довод
            return got, ""
        return got, self._rs.settled(max(0.0, limit - (self._monotonic() - start)))

    def _unit_back(self, before: GwEnvPut) -> bool:
        """Строки юнита прежними: обвязка у службы хоста занята (чужой прогон скрипта держит её замок) или вызов до
        неё не дошёл (временный отказ) — повтор до `UNIT_BACK_S`; второй рубеж сверяет прежний конфиг линка с
        окружением юнита, и юнит с новыми строками при прежнем линке — то самое расхождение, от которого транзакция
        защищает. Ответ — вернулись ли."""
        deadline = self._monotonic() + UNIT_BACK_S
        while True:
            try:
                self._rig.gw_env_put(before.prev, before.dropped)
                return True
            except HostRefused as e:
                if not later(e.refusal) or self._monotonic() >= deadline:
                    log.warning("gateway: откат конфигурации: строки юнита не возвращены: %s", e)
                    return False
            self._sleep(lk.POLL_S)

    def rollback(self, before: GwEnvPut | None, prev: Conf | None, nets: tuple[Net4, ...], *,
                 reassert: bool = True) -> ApplyBack:
        """Откат: сначала юнит прежними строками (второй рубеж сверяет прежний конфиг линка с окружением юнита —
        оно обязано быть прежним), затем прежний конфиг линка, затем перевыставление. Каждый шаг — сам по себе:
        отказ первого не должен оставить линк на новом, не поднявшемся конфиге. Ответ — шаги, которые не удались
        (`unit_restore` — строки юнита, `link_restore` — прежний конфиг линка, `unit_link_restore` — оба), пусто —
        откат целиком."""
        unit_lost = before is not None and before.changed and not self._unit_back(before)
        link_lost = False
        if prev is not None:
            try:
                got = self._rig.gw_link_apply(prev, nets, None)
                if got.end != "ok":
                    link_lost = True
                    log.warning("gateway: прежний конфиг линка не вернулся: %s %s", got.why, got.text[-200:])
            except HostRefused as e:
                link_lost = True
                log.warning("gateway: откат конфигурации: прежний конфиг линка не возвращён: %s", e)
        if reassert and ((before is not None and before.changed) or prev is not None):
            self._rs.mark()
            again, state = self.reassert_for(REASSERT_WAIT_S)
            if again.state == "timeout" and state == "active":
                again = Reasserted("done")
                self._rs.paid()
            if again.state != "done":                   # долг остаётся: довыставит такт
                log.warning("gateway: откат конфигурации: обвязка не перевыставлена: %s %s %s", again.state,
                            again.why, state)
        return _back_of(unit_lost, link_lost)

    # ── транзакция ──────────────────────────────────────────────────────────
    def apply(self, put: EnvPut, link: LinkConf | None) -> Applied:
        """Строки юнита и (если прислан и отличается) конфиг линка одной транзакцией — см. шапку. Замок применения —
        с ожиданием: идёт другое применение (документ, транзакция аплинка, перевыставление) — постановка ждёт его
        конца. Что изменилось, считается уже под замком: иначе повтор того же документа посреди чужой транзакции
        увидел бы её строки и линк стоящими и ответил «применено», а она потом откатилась бы."""
        self._rs.lock.acquire()                             # идёт другое применение — ждём его конца
        try:
            now = self._unit_now()
            keys = envmap.changes(put, now)
            link_new = link is not None and bool(link.conf.strip()) and self._link_differs(link.conf)
            tail: tuple[Literal["link"], ...] = ("link",) if link_new else ()
            changed: Changed = keys + tail
            if not changed:
                self._back.settled()                        # стоящее — то, что прислано, и сервер на связи
                if not self._rs.owed():
                    return Applied("ok", (), "unchanged")
                got = self._settle_owed()
                if got.state == "ok":
                    self._facts.state_told(reads.told_now(self._rig))
                    # стоящий конфиг только что прочитан и равен присланному; без линка — мог лечь прошлым вызовом
                    self._facts.link_printed(conf_print(link.conf) if link is not None and link.conf.strip()
                                             else None)
                return got
            self._no_prev = False
            if link_new:
                try:
                    self._back.keep(self._stood, now, put, keys)
                except WriteFailed as e:
                    log.warning("gateway: прежний конфиг линка не записан — новый не ставлю: %s", e)
                    return _failed(changed, None, "store_write", str(e))
            try:
                got = self._apply_locked(put, link, keys, link_new, changed)
            except (HostRefused, ApiError):                 # отказ исключением — ничего не тронуто
                self._back.settled()
                raise
            self._printed(got, link)
            if got.state == "ok":
                self._facts.state_told(reads.told_now(self._rig))
            if not (got.state == "retry" and got.why == "unknown") and got.back not in LINK_LOST:
                self._back.settled()
            return got
        finally:
            self._rs.lock.release()

    def recover(self) -> bool:
        """Такт: постановка конфига линка без исхода — прежнее назад (`linkback`)."""
        return self._back.recover(self.rollback, self.iface_nets, self._facts.link_printed)

    def _printed(self, got: Applied, link: LinkConf | None) -> None:
        """Отпечаток конфига линка в фактах такта по исходу транзакции (см. шапку)."""
        lost = got.state == "failed" and (got.back in LINK_LOST or (
            "link" in got.changed and self._no_prev and got.why in _LINK_LEFT))
        if (got.state == "retry" and got.why == "unknown") or lost:
            self._facts.link_printed(None)
        elif (link is not None and "link" in got.changed and got.how is not None
              and (got.state == "ok" or got.why == "still_applying")):
            self._facts.link_printed(conf_print(link.conf))

    def _unit_now(self) -> GwEnv:
        """Строки юнита для сравнения. Служба хоста не ответила — отказ операции общей формы: ничего не тронуто.
        Юнит не прочитан по существу (`failed`: файл не читается) — «строк нет»: изменилось всё, пишутся все ключи
        (иначе повреждённый юнит не починить никогда); юнита нет или строки не по форме — служба хоста уже
        отдаёт их незаданными."""
        try:
            return self._rig.gw_env()
        except HostRefused as e:
            if e.refusal.code != "failed":
                raise
            log.warning("gateway: строки юнита обвязки не прочитаны (%s) — пишу все", e)
            return GwEnv()

    def _apply_locked(self, put: EnvPut, link: LinkConf | None, keys: tuple[EnvKey, ...], link_new: bool,
                      changed: Changed) -> Applied:
        host = self._rig
        unit = self._rs.settled(SETTLE_BEFORE_S)
        if unit in lk.HOLD:
            raise lk.held(unit)
        before: GwEnvPut | None = None
        fresh = False                                       # долг поставлен этой транзакцией
        if keys:
            try:
                patch, drop = envmap.patch_of(put, keys)
            except ValueError as e:
                return _failed(changed, None, "unit_write", str(e))
            fresh, unowed = self._owe(changed)
            if unowed is not None:
                return unowed
            try:
                before = host.gw_env_put(patch, drop)
            except ValueError as e:                         # вызов не ушёл: юнит не тронут
                self._untouched(fresh)
                return _failed(changed, None, "unit_write", str(e))
            except HostRefused as e:
                if e.refusal.code == "busy":
                    self._untouched(fresh)
                    raise lk.busy(APPLYING) from None       # замок обвязки занят — документ придёт снова
                if later(e.refusal):
                    self._untouched(fresh)
                    raise
                if _put_unsure(e.refusal):                  # строки могли записаться — без отката, сервер повторит
                    log.warning("gateway: исход записи строк юнита обвязки неизвестен: %s", e)
                    return Applied("retry", changed, None, "unknown", why_of(e.refusal))
                if e.refusal.code in _NOT_RUN or (e.refusal.code == "failed" and e.refusal.why in _ENV_UNWRITTEN):
                    self._untouched(fresh)                  # отвергнуто до записи юнита
                return _failed(changed, None, "unit_write", why_of(e.refusal))
        how: ApplyHow = "unchanged"
        nets = self.iface_nets()
        prev: Conf | None = None
        if link_new and link is not None:
            try:
                prev = host.gw_link_get("link")
                self._no_prev = prev is None
                if prev is not None:
                    prev = stamped(prev)
                conf = stamped(wgconf.to_lines(link.conf, "link"))
            except HostRefused as e:
                if later(e.refusal):
                    return self._not_reached(e, before, nets, changed, fresh)
                back = self.rollback(before, None, nets)
                return _failed(changed, None, "link_write", _text(e), back)
            except wgconf.WgConfError as e:
                back = self.rollback(before, None, nets)
                return _failed(changed, None, "link_write", _text(e), back)
            if not keys:
                fresh, unowed = self._owe(changed)
                if unowed is not None:
                    return unowed
            since = self._clock.now().timestamp()
            try:
                ran = host.gw_link_apply(conf, nets, None)
            except HostRefused as e:
                if later(e.refusal):
                    return self._not_reached(e, before, nets, changed, fresh)
                if not known(e.refusal):
                    # скрипт мог встать и ещё идти: откат поверх него — второй прогон посреди первого
                    log.warning("gateway: исход постановки конфига линка с сервера неизвестен: %s", e)
                    return Applied("retry", changed, None, "unknown", why_of(e.refusal))
                # скрипт не запускался — линк не тронут: прежний не ставить (тот же вызов отказал бы так же)
                back = self._unit_only(before, nets, fresh)
                return _failed(changed, None, "link_not_run", why_of(e.refusal), back)
            # и снятый по сроку скрипт: служба хоста ответила, уже сняв его, — откат не идёт поверх прогона
            if ran.end != "ok" or ran.how is None:
                log.warning("gateway: конфиг линка с сервера не применился: %s %s", ran.why or ran.end,
                            ran.text[-300:])
                back = self.rollback(before, prev, nets)
                return _failed(changed, None, "link_refused", ran_text(ran), back)
            how = ran.how
            # проба — сразу после перезапуска линка, до ожидания юнита: конфиг линка — не юнит, и его откат —
            # не «перезапуск поверх идущего задания»
            if how == "restarted" and not self.probe_link(reads.link_if(reads.env(host)), since):
                log.warning("gateway: линк на новом конфиге не поднялся за %s с — откатываю", LINK_PROBE_S)
                back = self.rollback(before, prev, nets)
                return _failed(changed, how, "no_handshake", "", back)
        got = self._reasserted()
        if got is None:                                     # и «не узнать» — своё поверх идущего не откатывать
            return Applied("retry", changed, how, "still_applying")
        if got.state == "done":
            return Applied("ok", changed, how)
        log.warning("gateway: конфигурация с сервера не применилась (%s %s) — откатываю", got.why, got.detail)
        back = self.rollback(before, prev, nets)
        return _failed(changed, how, "reassert", got.detail or got.why, back)

    def _not_reached(self, e: HostRefused, before: GwEnvPut | None, nets: tuple[Net4, ...],
                     changed: Changed, fresh: bool) -> Applied:
        """Вызов линка не дошёл до службы хоста (обвязку держит чужой прогон или транзакция аплинка, служба хоста
        недоступна): линк не тронут — возвращать его и перевыставлять незачем, только строки юнита, если они уже
        записаны (прежний текст байт в байт — обвязка стоит по нему же); документ придёт снова."""
        back = self._unit_only(before, nets, fresh)
        if before is not None and before.changed:
            return Applied("retry", changed, None, "busy", why_of(e.refusal), back)
        if e.refusal.code == "busy":
            raise lk.busy(APPLYING) from None               # юнит не трогали — ничего не тронуто
        raise e

    def _unit_only(self, before: GwEnvPut | None, nets: tuple[Net4, ...], fresh: bool) -> ApplyBack:
        """Линк не тронут: назад только строки юнита, без прежнего конфига линка и без перевыставления. Строки
        вернулись или не писались — хост как до транзакции: долг этой транзакции снят."""
        back = self.rollback(before, None, nets, reassert=False)
        if not back:
            self._untouched(fresh)
        return back

    # ── долг перевыставления ────────────────────────────────────────────────
    def _owe(self, changed: Changed) -> tuple[bool, Applied | None]:
        """Долг — до первой записи на хосте. Ответ — поставлен ли он этой транзакцией (прежний не снимается её
        выходом «ничего не тронуто») и отказ, если в базу не записался: хост не тронут."""
        fresh = not self._rs.owed()
        try:
            self._rs.owe(self._clock.moment())
        except WriteFailed as e:
            log.warning("gateway: долг перевыставления не записан — конфигурация с сервера не применена: %s", e)
            return fresh, _failed(changed, None, "store_write", str(e))
        return fresh, None

    def _untouched(self, fresh: bool) -> None:
        """Выход «ничего не тронуто»: долг этой транзакции снят."""
        if fresh:
            self._rs.paid()

    def _reasserted(self) -> Reasserted | None:
        """Перевыставление транзакции: перезапуск и ожидание юнита до `REASSERT_WAIT_S`, затем ещё до `UNIT_WAIT_S`,
        если он всё ещё запускается. `None` — не дождались (запускается или не узнать) либо начат ли перезапуск, не
        узнано (`UNSURE`: ждать незачем — поздний `active` не довод). Перевыставлено — долг снят, автозапуск
        перечитается живьём."""
        self._rs.mark()
        got, state = self.reassert_for(REASSERT_WAIT_S)
        if got.state == "timeout":
            if got.why == UNSURE:
                log.warning("gateway: исход перевыставления обвязки не узнан — долг остаётся: %s", got.detail)
                return None
            if state in lk.HOLD:
                log.warning("gateway: конфигурация с сервера применяется дольше обычного: %s", got.detail)
                state = self._rs.settled(UNIT_WAIT_S)
                if state in lk.HOLD:
                    return None
            got = Reasserted("done") if state == "active" else got
        if got.state == "done":
            self._rs.paid()
            self._prober.forget()
        return got

    def _settle_owed(self) -> Applied:
        """Повтор без изменений при стоящем долге (см. шапку)."""
        if self._rs.settled(SETTLE_BEFORE_S) in lk.HOLD:
            return Applied("retry", (), None, "still_applying")
        got = self._reasserted()
        if got is None:
            return Applied("retry", (), None, "still_applying")
        if got.state == "done":
            return Applied("ok", (), "unchanged")
        log.warning("gateway: обвязка по строкам документа не перевыставлена (%s %s)", got.why, got.detail)
        return _failed((), None, "reassert", got.detail or got.why, "unit_restore")

    def _link_differs(self, text: str) -> bool:
        try:
            now = self._stood = self._rig.gw_link_get("link")
        except HostRefused:
            self._stood = None
            return True                                     # не прочитан — сравнивать не с чем: ставим
        return prints.link_print(text) != prints.link_print(wgconf.from_lines(now) if now is not None else "")


def _text(e: Exception) -> str:
    if isinstance(e, HostRefused):
        return why_of(e.refusal)
    return sys_text(str(e))


def ran_text(ran: Ran[H]) -> str:
    """Код причины и хвост вывода исполнителя — текстом системы (решений по нему нет)."""
    return sys_text(f"{ran.why or ran.end} {ran.text}".strip())


def _back_of(unit_lost: bool, link_lost: bool) -> ApplyBack:
    if unit_lost and link_lost:
        return "unit_link_restore"
    return "unit_restore" if unit_lost else "link_restore" if link_lost else ""


def _failed(changed: Changed, how: ApplyHow | None, why: ApplyWhy, detail: str, back: ApplyBack = "") -> Applied:
    return Applied("failed", changed, how, why, sys_text(detail), back)


__all__ = ["EnvLink", "FRESH_S", "SETTLE_BEFORE_S", "UNIT_BACK_S", "conf_print", "known", "ran_text", "stamped",
           "why_of"]
