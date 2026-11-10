"""uplinktxn.py — транзакция конфига аплинка: замок обвязки, журнал, ключи признания, --uplink, проба, итог; восстановление после перезапуска; аварийное правило на тике."""
from __future__ import annotations

import contextlib
import json
import os
import time

from awgbot.util import jsonfile, wgconf

from .. import base
from ..base import log

UPLINK_PROBE_SECONDS = 60       # после нового конфига — ждём свежий хендшейк аплинка столько
LOCK_WAIT_HUMAN = 20            # с — «Применить» ждёт замка обвязки не дольше, дальше «занято»
UPLINK_FRESH_SECONDS = 60
COMMIT_TRIES = 3                # итог «принято» при ответе «позже» зовём столько раз
COMMIT_RETRY_S = 2.0            # с паузой
EMERGENCY_RETRY_SECONDS = 600   # аварийная попытка не удалась — следующая не раньше


FRESH_UPLINK_IF = "awg0"         # первый аплинк шлюза, подключённого командой (как UPLINK_IF скрипта обвязки)

class CfgUplinkTxnMixin:
    """Новый конфиг аплинка — одной транзакцией под замком обвязки, который на
    всё её время держит core (`link.gw_uplink_begin` … `gw_uplink_end`): прогон
    юнита на загрузке иначе прочитал бы юнит до неё и записал после со
    старыми ключами признания. Шаги: журнал (`/etc/awg-gw/uplink.txn` —
    прежние строки ключей признания), начало у core (ключи в юнит и конфиг
    режимом --uplink; копия прежнего — <аплинк>.conf.before), проба — свежий
    хендшейк за 60 с; вышло — итог commit, нет — revert (прежний байт в байт)
    и прежние строки юнита (их возвращает core тем же вызовом, под тем же
    замком). Журнал есть, а транзакции нет (агент перезапустился посреди) —
    тот же откат на ближайшем тике. Журнал стирается, только когда откат
    исполнен или отказал по существу: core занят или недоступен — журнал
    остаётся, откат повторяет такт. Отказ начала, кроме «занята», — исход
    неизвестный (core мог записать ключи в юнит и начать скрипт): откат полный."""

    def _cfg_uplink_paths(self) -> tuple[str, str]:
        from awgbot.infra import gwguard
        return f"{gwguard.GW_ETC}/uplink.next", f"{gwguard.GW_ETC}/uplink.txn"

    def _cfg_uplink_tidy(self) -> None:
        """Файлы транзакции (в uplink.next и uplink.render — ключ устройства)
        после итога не нужны; uplink.render скрипт убирает сам, но не после
        SIGKILL по таймауту."""
        from awgbot.infra import gwguard
        for path in (*self._cfg_uplink_paths(), f"{gwguard.GW_ETC}/uplink.render"):
            try:
                os.unlink(path)
            except OSError:
                pass

    @contextlib.contextmanager
    def _cfg_uplink_locks(self, flock_wait: float):
        """Замок агента (_APPLY_LOCK) — без ожидания: его держит транзакция
        env+link до четверти часа, и человек не должен смотреть на «⏳ Применяю…»
        всё это время. Замок обвязки (flock, общий со скриптом) агент больше не
        берёт — его держит core: на транзакцию аплинка (`uplink_begin` …
        `uplink_finish`, ждёт `flock_wait` с) и на правку строк юнита (коротко);
        занято — core отвечает «занята», здесь это _Busy."""
        if not base._APPLY_LOCK.acquire(blocking=False):
            raise _Busy("агент применяет другую конфигурацию шлюза")
        try:
            self.__dict__["_uplink_flock_wait"] = float(flock_wait)
            yield
        finally:
            base._APPLY_LOCK.release()

    @staticmethod
    def _busy_if_locked(e: Exception) -> None:
        """Отказ «повторить позже» (обвязка занята, core не запущен) — _Busy, прочее — как есть."""
        if getattr(e, "later", False) or "занята" in str(e):
            raise _Busy(str(e)) from None

    # ── ключи признания ──────────────────────────────────────────────────────

    def cfg_uplink_keys_only(self, value: dict) -> dict:
        """Только ключи признания — строки юнита; стоящий конфиг аплинка ими
        признаётся, переподнимать нечего. Под замком обвязки: прогон юнита не
        перепишет их старыми. Обвязка занята — busy (сервер повторит)."""
        from awgbot.infra import gwguard
        want = {"GATEWAY_PUBKEY": value.get("pubkey", ""), "GATEWAY_PREV_PUBKEY": value.get("prev_pubkey", "")}
        if self.cfg_uplink_keys() == (want["GATEWAY_PUBKEY"], want["GATEWAY_PREV_PUBKEY"]):
            return {"ok": True, "error": ""}
        try:
            with self._cfg_uplink_locks(LOCK_WAIT_HUMAN):
                self._cfg_uplink_recover_locked()
                try:
                    gwguard.unit_set_env(want)
                except gwguard.GwGuardError as e:
                    self._busy_if_locked(e)
                    raise
        except _Busy as e:
            return {"ok": False, "error": f"юнит не переписан ({e})", "busy": True}
        except (OSError, gwguard.GwGuardError) as e:
            return {"ok": False, "error": f"юнит не переписан ({e})"}
        return {"ok": True, "error": ""}

    # ── транзакция ───────────────────────────────────────────────────────────

    def cfg_uplink_apply(self, value: dict, flock_wait: float | None = None, fresh: bool = False) -> dict:
        """Новый конфиг аплинка одной транзакцией. Возвращает {"ok", "error",
        "state"}: applied | refused (скрипт не принял — ничего не тронуто) |
        reverted (не поднялся — прежний на месте) | revert_failed (не поднялся,
        и прежний не вернулся) | busy (агент или обвязка заняты — ничего не
        тронуто). flock_wait — сколько ждать замка обвязки (тик — 0). fresh —
        первый аплинк шлюза, подключённого командой: интерфейса ещё нет —
        имя по умолчанию скрипта обвязки (awg0)."""
        iface = self.cfg_uplink_if() or (FRESH_UPLINK_IF if fresh else "")
        if not iface:
            return {"ok": False, "error": "аплинк этого устройства не найден", "state": "refused"}
        nxt, txn = self._cfg_uplink_paths()
        try:
            with self._cfg_uplink_locks(LOCK_WAIT_HUMAN if flock_wait is None else flock_wait):
                self._cfg_uplink_recover_locked()
                return self._cfg_uplink_txn(value, iface, nxt, txn)
        except _Busy as e:
            return {"ok": False, "error": str(e), "state": "busy"}

    def _cfg_uplink_drop_stale_before(self, iface: str) -> None:
        """Копия прежнего от сорванной транзакции (commit не убрал её, revert не
        вернул) старше стоящего конфига: прерви следующую транзакцию перезапуск
        до --uplink — откат по журналу поставил бы её поверх нынешнего. Журнала
        уже нет (восстановление прошло под теми же замками) — копию прочь."""
        from awgbot.infra import gwguard
        conf = gwguard.uplink_conf_path(iface)
        before = f"{conf}.before"
        try:
            stale = os.stat(before).st_mtime_ns <= os.stat(conf).st_mtime_ns
        except OSError:
            return                                  # копии нет или стоящего нет — трогать нечего
        if not stale:
            return
        try:
            os.unlink(before)
        except OSError as e:
            log.warning("gateway: устаревшая копия прежнего аплинка %s не убрана: %s", before, e)
            return
        log.warning("gateway: копия прежнего аплинка %s старше стоящего конфига — убрана перед транзакцией", before)

    def _cfg_uplink_txn(self, value: dict, iface: str, nxt: str, txn: str) -> dict:
        from awgbot.infra import gwguard
        self._cfg_uplink_drop_stale_before(iface)
        try:
            conf = wgconf.parse(value.get("conf", ""))
            # прежние строки ключей признания — из юнита (ответ core на ту же правку их несёт, но
            # журнал транзакции обязан встать ДО первого изменения: перезапуск агента дальше этой
            # строки откатит всё и уберёт файлы с ключом)
            env_now = gwguard.unit_env_strict()       # не прочиталось — отказ до любых изменений, а не «строк не было»
            unit_before = {k: env_now.get(k) for k in ("GATEWAY_PUBKEY", "GATEWAY_PREV_PUBKEY")}
            self._cfg_write_private(txn, json.dumps({"iface": iface, "unit": unit_before, "at": time.time()},
                                                    ensure_ascii=False))
            self._cfg_write_private(nxt, wgconf.render(conf, "uplink"))
        except gwguard.GwGuardError as e:
            self._cfg_uplink_tidy()                    # до первого изменения: откатывать нечего
            return {"ok": False, "error": f"конфиг аплинка не записан ({e})", "state": "busy" if e.later else "refused"}
        except (OSError, wgconf.WgConfError) as e:
            self._cfg_uplink_tidy()
            return {"ok": False, "error": f"конфиг аплинка не записан ({e})", "state": "refused"}
        # начало транзакции у core: замок обвязки, ключи признания в юнит, `--uplink`; замок
        # остаётся у core до uplink_finish — поэтому после удавшегося начала итог зовётся всегда
        keys = {"GATEWAY_PUBKEY": value.get("pubkey", ""), "GATEWAY_PREV_PUBKEY": value.get("prev_pubkey", "")}
        try:
            ok, out = gwguard.uplink_begin(nxt, iface, keys, float(self.__dict__.get("_uplink_flock_wait", 0)))
        except gwguard.GwGuardError as e:
            if e.later:                                # занята или core не запущен: до core не дошло — ничего не тронуто
                self._cfg_uplink_tidy()
                return {"ok": False, "error": str(e), "state": "busy"}
            # прочий отказ — исход неизвестный: core мог записать ключи в юнит и начать скрипт
            # (обрыв core посреди `--uplink`). Полный откат; не вышел сейчас — журнал цел, повторит такт
            back = self._cfg_uplink_back(iface, txn)
            log.warning("gateway: начало транзакции аплинка оборвалось (%s) — откат: %s", e, back)
            return {"ok": False, "error": f"конфиг аплинка не записан ({e})",
                    "back_why": self.__dict__.get("_uplink_back_why", ""), "state": _back_state(back)}
        if not ok:
            reason = _reason(out)
            # отказ до установки скрипт называет итогом «uplink: refused» — на диске ничего, но замок
            # у core: итог (без копии — «unchanged») его отпускает
            refused = gwguard.uplink_applied_how(out) == "refused"
            back = self._cfg_uplink_back(iface, txn)
            log.warning("gateway: конфиг аплинка с сервера не применился: %s", reason)
            return {"ok": False, "error": reason, "back_why": self.__dict__.get("_uplink_back_why", ""),
                    "state": "refused" if refused and back == "ok" else _back_state(back)}
        if gwguard.uplink_applied_how(out) == "installed" and not self._cfg_uplink_probe(iface):
            back = self._cfg_uplink_back(iface, txn)
            return {"ok": False, "error": f"аплинк не поднялся за {UPLINK_PROBE_SECONDS} с",
                    "back_why": self.__dict__.get("_uplink_back_why", ""), "state": _back_state(back)}
        # сначала журнал прочь, потом копию: сбой между ними оставит лишь
        # .before (её уберёт следующий --uplink), а не откат юнита при новом конфиге
        self._cfg_uplink_tidy()
        for left in range(COMMIT_TRIES - 1, -1, -1):
            # «позже» (core перегружен, вызов оборвался) — повторяем: журнала уже нет, такт итог не
            # дозовёт, а замок обвязки без итога остался бы у core до предельного срока
            done, out = gwguard.uplink_end(iface, commit=True)
            if done != "later" or not left:
                break
            time.sleep(COMMIT_RETRY_S)
        if done != "ok":
            log.warning("gateway: копия прежнего аплинка не убрана: %s", _reason(out))
        self.__dict__["_uplink_dead_since"] = None
        self.invalidate_static()
        return {"ok": True, "error": "", "state": "applied"}

    def _cfg_uplink_back(self, iface: str, txn: str) -> str:
        """Откат одним вызовом core под его замком: прежний конфиг (если скрипт
        успел поставить новый) и прежние строки юнита из журнала. Исход: `ok` —
        прежнее на месте, файлы транзакции прочь; `failed` — отказ по существу
        (причина — в `_uplink_back_why`), файлы прочь: повтор ничего не даст;
        `later` — core занят или недоступен: журнал остаётся, откат повторит такт."""
        from awgbot.infra import gwguard
        self.__dict__["_uplink_back_why"] = ""
        unit_before = jsonfile.read_dict(txn).get("unit")
        legacy = bool(unit_before) and not isinstance(unit_before, dict)   # журнал прежнего выпуска: текст юнита
        how, out = gwguard.uplink_end(iface, commit=False, restore=unit_before if isinstance(unit_before, dict) else None)
        if how == "later":
            self.__dict__["_uplink_back_why"] = f"откат отложен: {out}"
            self._cfg_uplink_mark_pending(txn)
            log.warning("gateway: откат конфига аплинка отложен: %s", out)
            return how
        if how != "ok":
            # настоящая причина — в итог для человека, а не только в журнал
            self.__dict__["_uplink_back_why"] = _reason(out)
            log.warning("gateway: прежний конфиг аплинка не вернулся: %s", _reason(out))
        elif legacy:
            # конфиг вернулся, а строки юнита (ключи признания) — нет: текстом юнит не откатывается
            how = "failed"
            self.__dict__["_uplink_back_why"] = "обвязка не переписана (журнал прежнего выпуска: строки юнита не возвращены)"
            log.warning("gateway: строки юнита обвязки по журналу прежнего выпуска не возвращены")
        self._cfg_uplink_tidy()
        return how

    def _cfg_uplink_mark_pending(self, txn: str) -> None:
        """Отметка в журнале: откат уже пробовали при живом агенте — такт скажет «отложенный
        откат», а не «прервал перезапуск»."""
        data = jsonfile.read_dict(txn)
        if not data or data.get("pending"):
            return
        data["pending"] = True
        try:
            self._cfg_write_private(txn, json.dumps(data, ensure_ascii=False))
        except OSError as e:
            log.warning("gateway: отметка отложенного отката не записана: %s", e)

    def _cfg_uplink_probe(self, iface: str) -> bool:
        from awgbot.infra import gwguard
        deadline = time.monotonic() + UPLINK_PROBE_SECONDS
        while time.monotonic() < deadline:
            state, age = gwguard.handshake_state(iface)
            if state == "ok" and age is not None and age <= UPLINK_FRESH_SECONDS:
                return True
            time.sleep(3)
        return False

    # ── тик: восстановление и аварийное правило ──────────────────────────────

    def _cfg_uplink_recover_locked(self) -> str:
        """Под замками: журнал есть — транзакция прервана перезапуском; прежний
        конфиг и прежний юнит назад. Текст уведомления или пусто."""
        nxt, txn = self._cfg_uplink_paths()
        if not os.path.exists(txn):
            return ""
        journal = jsonfile.read_dict(txn)
        iface = str(journal.get("iface") or "")
        pending = bool(journal.get("pending"))
        back = self._cfg_uplink_back(iface or self.cfg_uplink_if(), txn)
        if back == "later":
            raise _Busy(self.__dict__.get("_uplink_back_why") or "служба хоста занята")   # журнал цел — следующим тактом
        ok = back == "ok"
        log.warning("gateway: %s — прежний %s", "отложенный откат конфига аплинка" if pending
                    else "применение конфига аплинка прервано перезапуском", "на месте" if ok else "не вернулся")
        if pending:
            return ("⚠️ Отложенный откат конфига аплинка выполнен — прежний на месте" if ok else
                    "🔴 Отложенный откат конфига аплинка не удался: прежний не вернулся. Загляни в «🩺 Здоровье»")
        return ("⚠️ Применение конфига аплинка прервал перезапуск агента — вернул прежний" if ok else
                "⚠️ Применение конфига аплинка прервал перезапуск агента, и прежний не вернулся")

    def cfg_uplink_recover(self) -> str:
        """Журнал транзакции есть, а замки свободны — агент перезапустился
        посреди: откат. Вопрос (если был) остаётся — человек ответит снова.
        Замки заняты — не сейчас (транзакция идёт или обвязка занята)."""
        from awgbot.infra import gwguard
        nxt, txn = self._cfg_uplink_paths()
        if not os.path.exists(txn):
            return ""
        try:
            with self._cfg_uplink_locks(0):
                return self._cfg_uplink_recover_locked()
        except (_Busy, gwguard.GwGuardError) as e:
            log.info("gateway: откат прерванного применения аплинка отложен: %s", e)
            return ""

    def _cfg_unit_mark(self) -> None:
        """Строка AWG_GW_UNIT_RUN=1 в юните обвязки — по ней прогон юнита после
        замка сверяет свои строки с диском. Юнит старого образца получает её
        сразу, не дожидаясь первого полного прогона после обновления агента."""
        from awgbot.infra import gwguard
        text = gwguard.unit_text()
        if not text or "AWG_GW_UNIT_RUN=" in text:
            return
        try:
            with self._cfg_uplink_locks(0):
                try:
                    gwguard.unit_set_env({"AWG_GW_UNIT_RUN": "1"})
                except gwguard.GwGuardError as e:
                    self._busy_if_locked(e)
                    raise
        except (_Busy, OSError, gwguard.GwGuardError) as e:
            log.info("gateway: метка прогона юнита не поставлена: %s", e)

    def cfg_uplink_tick(self) -> dict:
        """Такт агента: восстановление прерванной транзакции, замер аплинка и
        аварийное правило для висящего вопроса. {"answer": ответ серверу или
        None, "notes": [тексты в чат]}."""
        notes = []
        self._cfg_unit_mark()
        note = self.cfg_uplink_recover()
        if note:
            notes.append(note)
        dead = self.cfg_uplink_observe()
        wait = self.cfg_wait().get("uplink")
        value = self.cfg_pending().get("uplink")
        if not dead or not wait or not value or not value.get("conf"):
            return {"answer": None, "notes": notes}
        last = self.__dict__.get("_uplink_emergency_at")
        if last is not None and time.monotonic() - last < EMERGENCY_RETRY_SECONDS:
            return {"answer": None, "notes": notes}
        if self.cfg_keep().get("uplink") == wait.get("server"):
            return {"answer": None, "notes": notes}        # человек отказался — аварийно не ставим
        same = self.cfg_uplink_same_device(value)
        res = self.cfg_uplink_apply(value, flock_wait=0)   # тик монитора не ждёт замков
        if res.get("state") == "busy":
            return {"answer": None, "notes": notes}        # заняты — попробуем следующим тактом
        self.__dict__["_uplink_emergency_at"] = time.monotonic()
        if not res["ok"]:
            notes.append(self.cfg_uplink_fail_note(res))
            return {"answer": None, "notes": notes}        # вопрос висит, попытка повторится
        self.cfg_release("uplink")
        keep = self.cfg_keep()
        if keep.pop("uplink", None) is not None:
            self._cfg_json_set(self._CFG_KEEP_KEY, keep)
        notes.append(self.cfg_uplink_emergency_note(same))
        answer = {"ok": True, "section": "uplink", "accepted": True, "note": {"state": "ok"},
                  "gen": int(wait.get("gen") or 0), "hash": str(wait.get("hash") or ""), "print": wait.get("server", "")}
        return {"answer": answer, "notes": notes}

    # ── тексты итогов ────────────────────────────────────────────────────────

    @staticmethod
    def cfg_uplink_emergency_note(same_device: bool) -> str:
        tail = "ключ устройства тот же" if same_device else "сервер AWG выдал его этому шлюзу"
        return f"⚠️ Аплинк молчал 10 мин — применил новый конфиг с сервера AWG без подтверждения: {tail}"

    @staticmethod
    def cfg_uplink_fail_note(res: dict) -> str:
        import html
        why = html.escape(str(res.get("error") or "ошибка"), quote=False)
        state = res.get("state")
        if state == "reverted":
            return "⚠️ Новый конфиг аплинка не поднялся — вернул прежний"
        if state == "revert_failed":
            back = html.escape(str(res.get("back_why") or res.get("error") or "ошибка"), quote=False)
            return (f"🔴 Новый конфиг аплинка не поднялся, прежний вернуть не удалось: {back}. "
                    "Загляни в «🩺 Здоровье»; связь с сервером AWG может пропасть")
        return f"⚠️ Новый конфиг аплинка не применён: {why}"


class _Busy(Exception):
    """Замок агента или обвязки занят — транзакция не начиналась."""


def _back_state(back: str) -> str:
    """Исход отката → состояние итога транзакции: отложенный откат — тоже «прежний не
    вернулся» (пока): причина в `back_why` говорит, что его повторит такт."""
    return "reverted" if back == "ok" else "revert_failed"


def _reason(out: str) -> str:
    """Причина отказа из вывода скрипта: последняя строка «ОШИБКА…», иначе
    последняя строка, кроме итога «uplink: …»."""
    lines = [ln.strip() for ln in (out or "").splitlines() if ln.strip()]
    for ln in reversed(lines):
        if ln.startswith("ОШИБКА"):
            return ln
    rest = [ln for ln in lines if not ln.startswith("uplink: ")]
    return rest[-1] if rest else "скрипт отказал"
