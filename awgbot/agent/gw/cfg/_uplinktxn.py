"""_uplinktxn.py — транзакция конфига аплинка: замок обвязки, журнал, ключи признания, --uplink,
проба, итог.

Новый конфиг аплинка — одной транзакцией под замком обвязки, который на
всё её время держит core (`link.gw_uplink_begin` … `gw_uplink_end`): прогон
юнита на загрузке иначе прочитал бы юнит до неё и записал после со
старыми ключами признания. Шаги: журнал (`/etc/awg-gw/uplink.txn` —
прежние строки ключей признания), начало у core (ключи в юнит и конфиг
режимом --uplink; копия прежнего — <аплинк>.conf.before), проба — свежий
хендшейк за 60 с; вышло — итог commit, нет — revert (прежний байт в байт)
и прежние строки юнита (их возвращает core тем же вызовом, под тем же
замком). Журнал есть, а транзакции нет (агент перезапустился посреди) —
тот же откат на ближайшем тике (`_uplinkback`). Журнал стирается, только когда
откат исполнен или отказал по существу: core занят или недоступен — журнал
остаётся, откат повторяет такт. Отказ начала, кроме «занята», — исход
неизвестный (core мог записать ключи в юнит и начать скрипт): откат полный.
"""
from __future__ import annotations

import contextlib
import json
import time
from typing import TYPE_CHECKING, Final, Iterator

from awgbot.agent.gw._kit import Rec, log
from awgbot.agent.gw.cfg import _uplinkback
from awgbot.agent.gw.cfg._uplinkback import Busy, back_state, reason
from awgbot.common import wgconf

if TYPE_CHECKING:
    from awgbot.agent.gw.cfg.ops import Cfg

UPLINK_PROBE_SECONDS: Final = 60       # после нового конфига — ждём свежий хендшейк аплинка столько
LOCK_WAIT_HUMAN: Final = 20            # с — «Применить» ждёт замка обвязки не дольше, дальше «занято»
UPLINK_FRESH_SECONDS: Final = 60
COMMIT_TRIES: Final = 3                # итог «принято» при ответе «позже» зовём столько раз
COMMIT_RETRY_S: Final = 2.0            # с паузой
FRESH_UPLINK_IF: Final = "awg0"        # первый аплинк шлюза, подключённого командой (как UPLINK_IF скрипта обвязки)


def tidy(c: "Cfg") -> None:
    """Файлы транзакции (в uplink.next и uplink.render — ключ устройства)
    после итога не нужны; uplink.render скрипт убирает сам, но не после
    SIGKILL по таймауту."""
    for path in (*c.p.svc.uplink_paths(), f"{c.p.guard.etc()}/uplink.render"):
        try:
            c.p.host.unlink(path)
        except OSError:
            pass


@contextlib.contextmanager
def locks(c: "Cfg", flock_wait: float) -> Iterator[None]:
    """Замок агента (замок применения) — без ожидания: его держит транзакция
    env+link до четверти часа, и человек не должен смотреть на «⏳ Применяю…»
    всё это время. Замок обвязки (flock, общий со скриптом) агент больше не
    берёт — его держит core: на транзакцию аплинка (`uplink_begin` …
    `uplink_finish`, ждёт `flock_wait` с) и на правку строк юнита (коротко);
    занято — core отвечает «занята», здесь это Busy."""
    lock = c.p.host.apply_lock()
    if not lock.acquire(blocking=False):
        raise Busy("агент применяет другую конфигурацию шлюза")
    try:
        c.uplink.flock_wait = float(flock_wait)
        yield
    finally:
        lock.release()


def busy_if_locked(e: Exception) -> None:
    """Отказ «повторить позже» (обвязка занята, core не запущен) — Busy, прочее — как есть.
    «Позже» — признак отказа (`later`), его слова не читаются."""
    if getattr(e, "later", False):
        raise Busy(str(e)) from None


# ── ключи признания ──────────────────────────────────────────────────────────

def keys_only(c: "Cfg", value: Rec) -> Rec:
    """Только ключи признания — строки юнита; стоящий конфиг аплинка ими
    признаётся, переподнимать нечего. Под замком обвязки: прогон юнита не
    перепишет их старыми. Обвязка занята — busy (сервер повторит)."""
    g = c.p.guard
    want = {"GATEWAY_PUBKEY": value.get("pubkey", ""), "GATEWAY_PREV_PUBKEY": value.get("prev_pubkey", "")}
    if c.p.svc.uplink_keys() == (want["GATEWAY_PUBKEY"], want["GATEWAY_PREV_PUBKEY"]):
        return {"ok": True, "error": ""}
    try:
        with locks(c, LOCK_WAIT_HUMAN):
            _uplinkback.recover_locked(c)
            try:
                g.unit_set_env(want)
            except g.error as e:
                busy_if_locked(e)
                raise
    except Busy as e:
        return {"ok": False, "error": f"юнит не переписан ({e})", "busy": True}
    except (OSError, g.error) as e:
        return {"ok": False, "error": f"юнит не переписан ({e})"}
    return {"ok": True, "error": ""}


# ── транзакция ───────────────────────────────────────────────────────────────

def apply(c: "Cfg", value: Rec, flock_wait: float | None = None, fresh: bool = False) -> Rec:
    """Новый конфиг аплинка одной транзакцией. Возвращает {"ok", "error",
    "state"}: applied | refused (скрипт не принял — ничего не тронуто) |
    reverted (не поднялся — прежний на месте) | revert_failed (не поднялся,
    и прежний не вернулся) | busy (агент или обвязка заняты — ничего не
    тронуто). flock_wait — сколько ждать замка обвязки (тик — 0). fresh —
    первый аплинк шлюза, подключённого командой: интерфейса ещё нет —
    имя по умолчанию скрипта обвязки (awg0)."""
    iface = c.p.svc.uplink_if() or (FRESH_UPLINK_IF if fresh else "")
    if not iface:
        return {"ok": False, "error": "аплинк этого устройства не найден", "state": "refused"}
    nxt, txn = c.p.svc.uplink_paths()
    try:
        with locks(c, LOCK_WAIT_HUMAN if flock_wait is None else flock_wait):
            _uplinkback.recover_locked(c)
            return _txn(c, value, iface, nxt, txn)
    except Busy as e:
        return {"ok": False, "error": str(e), "state": "busy"}


def drop_stale_before(c: "Cfg", iface: str) -> None:
    """Копия прежнего от сорванной транзакции (commit не убрал её, revert не
    вернул) старше стоящего конфига: прерви следующую транзакцию перезапуск
    до --uplink — откат по журналу поставил бы её поверх нынешнего. Журнала
    уже нет (восстановление прошло под теми же замками) — копию прочь."""
    h = c.p.host
    conf = c.p.guard.uplink_conf_path(iface)
    before = f"{conf}.before"
    try:
        stale = h.mtime_ns(before) <= h.mtime_ns(conf)
    except OSError:
        return                                  # копии нет или стоящего нет — трогать нечего
    if not stale:
        return
    try:
        h.unlink(before)
    except OSError as e:
        log.warning("gateway: устаревшая копия прежнего аплинка %s не убрана: %s", before, e)
        return
    log.warning("gateway: копия прежнего аплинка %s старше стоящего конфига — убрана перед транзакцией", before)


def _txn(c: "Cfg", value: Rec, iface: str, nxt: str, txn: str) -> Rec:
    s, g, up = c.p.svc, c.p.guard, c.uplink
    c.uplink.drop_stale_before(iface)
    try:
        conf = wgconf.parse(value.get("conf", ""))
        # прежние строки ключей признания — из юнита (ответ core на ту же правку их несёт, но
        # журнал транзакции обязан встать ДО первого изменения: перезапуск агента дальше этой
        # строки откатит всё и уберёт файлы с ключом)
        env_now = g.unit_env_strict()       # не прочиталось — отказ до любых изменений, а не «строк не было»
        unit_before = {k: env_now.get(k) for k in ("GATEWAY_PUBKEY", "GATEWAY_PREV_PUBKEY")}
        s.write_private(txn, json.dumps({"iface": iface, "unit": unit_before, "at": time.time()}, ensure_ascii=False))
        s.write_private(nxt, wgconf.render(conf, "uplink"))
    except g.error as e:
        tidy(c)                    # до первого изменения: откатывать нечего
        return {"ok": False, "error": f"конфиг аплинка не записан ({e})",
                "state": "busy" if getattr(e, "later", False) else "refused"}
    except (OSError, wgconf.WgConfError) as e:
        tidy(c)
        return {"ok": False, "error": f"конфиг аплинка не записан ({e})", "state": "refused"}
    # начало транзакции у core: замок обвязки, ключи признания в юнит, `--uplink`; замок
    # остаётся у core до uplink_finish — поэтому после удавшегося начала итог зовётся всегда
    keys = {"GATEWAY_PUBKEY": value.get("pubkey", ""), "GATEWAY_PREV_PUBKEY": value.get("prev_pubkey", "")}
    try:
        begun = g.uplink_begin(nxt, iface, keys, float(up.flock_wait))
        ok, out = begun
    except g.error as e:
        if getattr(e, "later", False):     # занята или core не запущен: до core не дошло — ничего не тронуто
            tidy(c)
            return {"ok": False, "error": str(e), "state": "busy"}
        # прочий отказ — исход неизвестный: core мог записать ключи в юнит и начать скрипт
        # (обрыв core посреди `--uplink`). Полный откат; не вышел сейчас — журнал цел, повторит такт
        back = c.uplink.back(iface, txn)
        log.warning("gateway: начало транзакции аплинка оборвалось (%s) — откат: %s", e, back)
        return {"ok": False, "error": f"конфиг аплинка не записан ({e})",
                "back_why": up.back_why, "state": back_state(back)}
    if not ok:
        why = reason(out)
        # отказ до установки скрипт называет итогом «uplink: refused» — на диске ничего, но замок
        # у core: итог (без копии — «unchanged») его отпускает
        refused = g.uplink_applied_how(begun) == "refused"
        back = c.uplink.back(iface, txn)
        log.warning("gateway: конфиг аплинка с сервера не применился: %s", why)
        return {"ok": False, "error": why, "back_why": up.back_why,
                "state": "refused" if refused and back == "ok" else back_state(back)}
    if g.uplink_applied_how(begun) == "installed" and not _uplinkback.probe(c, iface):
        back = c.uplink.back(iface, txn)
        return {"ok": False, "error": f"аплинк не поднялся за {UPLINK_PROBE_SECONDS} с",
                "back_why": up.back_why, "state": back_state(back)}
    # сначала журнал прочь, потом копию: сбой между ними оставит лишь
    # .before (её уберёт следующий --uplink), а не откат юнита при новом конфиге
    tidy(c)
    for left in range(COMMIT_TRIES - 1, -1, -1):
        # «позже» (core перегружен, вызов оборвался) — повторяем: журнала уже нет, такт итог не
        # дозовёт, а замок обвязки без итога остался бы у core до предельного срока
        done, out = g.uplink_end(iface, commit=True)
        if done != "later" or not left:
            break
        time.sleep(c.p.host.commit_retry_s())
    if done != "ok":
        log.warning("gateway: копия прежнего аплинка не убрана: %s", reason(out))
    up.dead_since = None
    s.invalidate_static()
    return {"ok": True, "error": "", "state": "applied"}
