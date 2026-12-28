"""deploy.py — развёртывание обвязки доступа через шлюзы: приём действием, доведение тактом `routing.provision`.

Задание службы хоста идёт до 40 минут, вызов — не дольше класса «скрипт»: действие проверяет вход, пишет запись
намерения (ключ `routing_deploy`), запускает задание и сразу отвечает состоянием (`Engine.deploy` — «идёт»). Исход
доводит один владелец — такт: ждёт задание, судит его, снимает запись и выпускает ровно одно событие исхода в той же
транзакции, где запись меняется. Запись пишется до запуска задания: перезапуск агента между запуском и записью
оставил бы задание без владельца, и исход не прозвучал бы никогда; запись без задания судит факт.

Итог не узнан (служба хоста перезапущена — номер задания ей неизвестен, либо ответ на запуск не пришёл) — судит
факт: задание вида ещё идёт — ждать; не идёт — самопроверка обвязки: прошла — удача, не прошла — отказ
`interrupted` со слоем; самопроверку не узнать — не решать ничего до следующего хода. Запись без номера, пока
вызов запуска может ещё идти, не судится вовсе. Откат по незнанию был бы
ложной тревогой о слое, который на деле развёрнут.

Последний отказ стоит в записи до следующего принятого развёртывания: обвязка не развёрнута, причина должна
читаться и тому, кто открыл экран позже.

Шаг обвязки вправе выключить системную службу dnsmasq, державшую адрес перехвата: предупреждение
`dnsmasq_disabled` в исходе (и при отказе позднего шага — служба остаётся выключенной) — событие
`evt_regionalRouting_system_dnsmasq_disabled` в той же транзакции, что исход: одно на одно выключение. Запись
развёртывания за время задания сменилась (её рассудил факт) — событие о выключении всё равно звучит по итогу задания.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Final, get_args

from awgbot.agent.kernel.host import HostRefused, unsure
from awgbot.common.timeouts import JOB_START_GRACE
from awgbot.agent.routing import engine, sync
from awgbot.agent.routing._core import Core
from awgbot.agent.routing.model import Deploy, DeployEnd, DeployStep, DeployWhy, Engine, SelfcheckCode
from awgbot.agent.routing.store import DEPLOY
from awgbot.core.model import Warn
from awgbot.core.route.model import LINK, Provisioned
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import OS_TEXT_MAX, IfName, Moment, sys_text

log = logging.getLogger("awgbot.agent.routing")

JOB: Final = "routing.provision"
KIND: Final = "routeprov"
RUNNING_RECHECK_S: Final = 5             # задание вида ещё идёт, а номер его не узнан: следующий взгляд на факт
UNDECIDED_S: Final = 60                  # факты обвязки не прочитаны: следующий взгляд — без трассы, это не поломка
START_GRACE_S: Final = int(JOB_START_GRACE)   # запись без номера моложе этого не судится (`common.timeouts`)
KEEPALIVE_DEFAULT: Final = "25-35"
_KEEPALIVE: Final = re.compile(r"[0-9]{1,5}(-[0-9]{1,5})?")
_CODE: Final = re.compile(r"[a-z][a-z0-9_]{0,63}")
DNSMASQ_OFF: Final[Warn] = "dnsmasq_disabled"     # предупреждение скрипта резолвера: системный dnsmasq выключен


@dataclass(frozen=True)
class _Rec:
    raw: str
    data: dict[str, Any]

    @property
    def running(self) -> bool:
        return self.data.get("state") == "running"


def _record(c: Core) -> _Rec | None:
    raw = c.store.get(DEPLOY)
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    return _Rec(raw, data) if isinstance(data, dict) and data.get("state") in ("running", "failed") else None


def _pick(value: object, allowed: tuple[object, ...]) -> Any:
    return value if value in allowed else None


def deploy(c: Core) -> Deploy | None:
    """Запись развёртывания глазами договора: идёт либо последний отказ; нет — `None`."""
    rec = _record(c)
    if rec is None:
        return None
    d = rec.data
    if rec.running:
        return Deploy(state="running", since=Moment(str(d.get("at") or "")), at=None, why=None, step=None, end=None,
                      ran_why=None, layer=None, detail="")
    ran_why = str(d.get("ran_why") or "")[:64]
    return Deploy(state="failed", since=Moment(str(d.get("since") or "")), at=Moment(str(d.get("at") or "")),
                  why=_pick(d.get("why"), get_args(DeployWhy)), step=_pick(d.get("step"), get_args(DeployStep)),
                  end=_pick(d.get("end"), get_args(DeployEnd)), ran_why=ran_why or None,
                  layer=_pick(d.get("layer"), get_args(SelfcheckCode)), detail=sys_text(str(d.get("detail") or "")))


def running(c: Core) -> bool:
    rec = _record(c)
    return rec is not None and rec.running


def _busy() -> ApiError:
    return ApiError("busy", {"why": "job", "kind": KIND})


def _keepalive(c: Core) -> str:
    # настройка не по форме (правили руками) — ритм по умолчанию, как у линка слота и у 4.2.0: отказ
    # развёртывания из-за неё был бы непоследователен — смена ключей при той же настройке проходит
    keepalive = str(c.configs.keepalive() or "").strip()
    return keepalive if _KEEPALIVE.fullmatch(keepalive) else KEEPALIVE_DEFAULT


def _swap(c: Core, was: str, value: str) -> bool:
    """Запись — в новое значение, только если она всё ещё та, что написана приёмом: иначе исход уже сказан."""
    with c.store.tx(immediate=True):
        if c.store.get(DEPLOY) != was:
            return False
        c.store.put(DEPLOY, value)
    return True


def provision(c: Core) -> Engine:
    """Принять развёртывание: запись «идёт», задание запущено, ответ — состояние доступа."""
    if running(c):
        c.timer.wake(JOB)                            # ход такта мог потеряться — «уже идёт» его и будит
        raise _busy()
    engine.host_put(c)
    keepalive = _keepalive(c)
    at = c.clock.moment()
    first = json.dumps({"state": "running", "at": at, "job": ""}, sort_keys=True)
    with c.store.tx(immediate=True):
        if running(c):                               # второе нажатие успело между проверкой и записью
            c.timer.wake(JOB)
            raise _busy()
        c.store.put(DEPLOY, first)
    try:
        try:
            job = c.host.provision_start(keepalive)
        except HostRefused as e:
            if not unsure(e.refusal):
                # не начато: запись снимается, прежний отказ не возвращается — он уже не последний. Не снялась
                # (замок записи) — её рассудит такт; клиенту — отказ службы хоста, а не замка
                try:
                    _swap(c, first, "")
                except Exception as gone:          # noqa: BLE001 — первичен отказ службы хоста
                    log.warning("routing: запись развёртывания не снята после отказа запуска: %s", gone)
            raise
        _swap(c, first, json.dumps({"state": "running", "at": at, "job": str(job)}, sort_keys=True))
    finally:
        # будит в любом исходе: своего расписания у такта нет, и запись без хода стояла бы до перезапуска агента
        c.timer.wake(JOB)
    return engine.engine(c, deploy(c))


def _later(c: Core, seconds: int) -> Moment:
    return Moment((c.clock.now() + timedelta(seconds=seconds)).isoformat(timespec="seconds"))


def _settle(c: Core, rec: _Rec, value: str, variant: str, fields: dict[str, object],
            warns: tuple[Warn, ...] = ()) -> bool:
    """Запись — в новое значение и событие исхода одной транзакцией; запись уже не та — ни того, ни другого.
    Выключенная шагом обвязки системная служба dnsmasq — своим событием в той же транзакции и тогда, когда запись
    уже не та: выключение — факт хоста, а не исход записи. Запись, рассуженную за время задания фактом, судил ход
    без итога задания — предупреждений он не видел, и о выключенной службе не сказал бы никто."""
    with c.store.tx(immediate=True):
        same = c.store.get(DEPLOY) == rec.raw
        if same:
            c.store.put(DEPLOY, value)
            c.events.emit(ev.evt_regionalRouting_provision, variant, fields)
        if DNSMASQ_OFF in warns:
            c.events.emit(ev.evt_regionalRouting_system_dnsmasq_disabled)
    return same


def _fail(c: Core, rec: _Rec, why: DeployWhy, *, step: str | None = None, end: str | None = None,
          ran_why: str | None = None, layer: str | None = None, detail: str = "", warns: tuple[Warn, ...] = ()) -> None:
    detail = sys_text(" ".join(detail.split())) if detail else ""
    value = json.dumps({"state": "failed", "since": rec.data.get("at") or c.clock.moment(), "at": c.clock.moment(),
                        "why": why, "step": step, "end": end, "ran_why": ran_why, "layer": layer, "detail": detail},
                       sort_keys=True, ensure_ascii=False)
    fields: dict[str, object] = {"reason": why}
    # код — по форме: слово не по форме событие не выпустило бы вовсе, и исход не прозвучал бы ни разу
    if step and _CODE.fullmatch(step):
        fields["step"] = step
    cause = layer if why == "interrupted" else (ran_why or end)
    if cause and _CODE.fullmatch(cause):
        fields["cause"] = cause
    if detail:
        fields["os"] = sys_text(detail, OS_TEXT_MAX)  # в записи — до SysText, в событии — до вида `os_text`
    if _settle(c, rec, value, "failed", fields, warns):
        log.warning("routing: обвязка не развёрнута: %s %s %s", why, step or "", cause or "")


def _done(c: Core, rec: _Rec, warns: tuple[Warn, ...] = ()) -> None:
    engine.invalidate(c)                             # окружение уже изменено шагами, что бы ни вышло дальше
    try:
        c.slots.base_link_put(IfName(LINK))
    except ApiError as e:
        log.warning("routing: обвязка развёрнута, но линк обвязки не записан: %s %s", e.name, e.data.get("why"))
        _fail(c, rec, "base_link", detail=str(e.data.get("os") or e.name)[:64], warns=warns)
        return
    c.mem.provisioned = True
    if not _settle(c, rec, "", "done", {}, warns):
        return
    log.info("routing: обвязка развёрнута")
    # обвязка встала: включённый доступ работает с этого хода, а не со следующего такта сверки; первое
    # развёртывание (линк процессу ещё не известен) сверка пропускает сама. Отказ сверки развёртывание не
    # отменяет — её доведёт такт сверки
    try:
        sync.reconcile(c)
    except (HostRefused, ApiError) as e:
        log.warning("routing: сверка после развёртывания: %s", e)


def _judge(c: Core, rec: _Rec, got: Provisioned) -> None:
    if got.ran.end != "ok":
        _fail(c, rec, "script", step=got.step, end=got.ran.end, ran_why=got.ran.why,
              detail=got.ran.text or "", warns=got.warns)
        return
    _done(c, rec, got.warns)


def _by_fact(c: Core, rec: _Rec) -> Moment | None:
    """Итог не узнан: судит факт ресурса, а не отказ чтения итога."""
    if c.host.provisioning():
        return _later(c, RUNNING_RECHECK_S)
    ok, layer, _net = engine.check(c, LINK)
    if ok:
        _done(c, rec)
        return None
    if layer == "unknown" or layer is None:
        log.warning("routing: итог развёртывания не узнан, факты обвязки не прочитаны — следующий взгляд позже")
        return _later(c, UNDECIDED_S)
    _fail(c, rec, "interrupted", layer=layer)
    return None


def tick(c: Core) -> Moment | None:
    """Такт `routing.provision`: довести принятое развёртывание до одного исхода."""
    rec = _record(c)
    if rec is None or not rec.running:
        return None
    job = str(rec.data.get("job") or "")
    if not job:
        try:
            # момент из далёкого будущего — часы перевели назад: запись молодой не считается, иначе ждали бы их
            young = abs(c.elapsed(str(rec.data.get("at") or ""))) < START_GRACE_S
        except ValueError:
            young = False
        if young:
            return _later(c, RUNNING_RECHECK_S)
        return _by_fact(c, rec)
    try:
        got = c.host.provision_wait(job)
    except HostRefused as e:
        r = e.refusal
        if r.code == "invalid" and r.why == "unknown":
            return _by_fact(c, rec)
        raise                                        # временно или исход не узнан — ход повторит планировщик
    _judge(c, rec, got)
    return None


__all__ = ["JOB", "KIND", "deploy", "provision", "running", "tick"]
