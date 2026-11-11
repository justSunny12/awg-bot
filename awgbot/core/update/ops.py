"""ops.py — исполнение команд модуля update.

Архив агента кладётся в свой файл в `/tmp` (0600, новое случайное имя):
установщик читает его уже после того, как агент и core остановлены, и сам
убирает по окончании (`AWG_UPDATE_CLEANUP` — только из `/tmp`). До запуска
установщика файл проверен здесь; не принят или юнит не запустился — удалён.
Принятая подпись ложится рядом файлом `<архив>.sig` (0600) и живёт с архивом:
установщик сохраняет пару для набора шлюза (`.release`), а без файла подписи
набор повёз бы шлюзу архив, который тот с ключами подписи не поставит.

Команды установщика идут временным юнитом (`systemd-run --collect`): в группе
процессов core они были бы сняты вместе с ним на его же остановке. Окружение
юнита — только названное здесь; значения — по форме (шаг набора — латиница и
цифры, sha256 — hex, роль ключа — из перечня проверки подписи), путь архива —
свой. Проверка «есть ли на что откатиться» и уборка снимка данных по сроку
ничего не останавливают и идут обычным запуском с ожиданием итога.
"""
from __future__ import annotations

import logging
import re
import secrets
import threading
from pathlib import Path
from typing import Final, Mapping

from awgbot.core import verify
from awgbot.core.os.host import Host, errno_word, tail
from awgbot.core.os.programs import AWG_BOT
from awgbot.core.update.model import ARCHIVE_MAX, NO_SIG, Accepted, PrevData, PrevState
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.transport.fds import close_all
from awgbot.proto.types import Fd

log = logging.getLogger("awgbot.core")

TMP_DIR: Final = "/tmp"                  # установщик убирает архив только отсюда
SPAWN_S: Final = 20.0                    # запуск временного юнита: работы установщика не ждёт
CHECK_S: Final = 30.0                    # `__update_revert --check` — прежний срок программы
SWEEP_S: Final = 30.0                    # `__prev_data_sweep`: снимок и прежнее окружение убираются на месте
UNIT_APPLY: Final = "awg-bot-selfupdate"
UNIT_COMMIT: Final = "awg-bot-update-commit"     # и фиксация набора, и фиксация по отметке жизни — как прежде
UNIT_REVERT: Final = "awg-bot-update-revert"
SIG_SUFFIX: Final = ".sig"               # принятая подпись — `<архив>.sig`: там её ищет установщик
_HOLD: Final = re.compile(r"[0-9A-Za-z]{0,16}")
_SHA: Final = re.compile(r"[0-9a-f]{64}")
# итог `__prev_data_sweep` — одна строка; версия «?» — в снимке она не записана
_SWEEP: Final = re.compile(r"(?P<state>none|busy)|(?P<state_v>pending|dropped) (?P<ver>\S{1,32})"
                           r"|(?P<state_u>kept) (?P<ver_u>\S{1,32}) (?P<until>[0-9]{1,12})")
_STATES: Final[Mapping[str, PrevState]] = {"none": "none", "pending": "pending", "kept": "kept",
                                           "dropped": "dropped", "busy": "busy"}


def _denied(why: str, sig: str, **more: object) -> ApiError:
    """Отказ проверки — с причиной и в журнал: агенту приходит только код, и без
    строки здесь на хосте не видно, почему выпуск не встал. Версия — та, что
    названа в подписи (подписи нет или она не разбирается — «?»); ни подписи,
    ни путей к файлам в строке нет."""
    try:
        version = verify.parse(sig.encode("utf-8", "replace")).version if sig else "?"
    except verify.Refused:
        version = "?"
    log.warning("обновление отклонено: %s (v%s по подписи)", why, version)
    return ApiError("denied", {"why": why, **more})


class Update:
    def __init__(self, host: Host, *, awg_bot: str = AWG_BOT, keys_dir: Path = verify.KEYS_DIR,
                 tmp_dir: str = TMP_DIR) -> None:
        """`awg_bot` — установщик поставки (полный путь, из помощников хоста);
        `keys_dir` — ключи подписи установленной поставки."""
        self._host: Final = host
        self._bin: Final = awg_bot
        self._keys: Final = keys_dir
        self._tmp: Final = tmp_dir
        self._busy: Final = threading.Lock()

    # ── установка выпуска ────────────────────────────────────────────────────
    def apply(self, archive: Fd, sig: str, hold: str, sha256: str) -> Accepted:
        try:                                             # дескриптор — свой экземпляр: закрыть при любом исходе
            if _HOLD.fullmatch(hold) is None:
                raise invalid("hold", "shape")
            if _SHA.fullmatch(sha256) is None:
                raise invalid("sha256", "shape")
            if not self._busy.acquire(blocking=False):
                raise ApiError("busy", {"why": "update"})
            try:
                return self._apply(archive, sig, hold, sha256)
            finally:
                self._busy.release()
        finally:
            close_all((archive,))

    def _apply(self, archive: int, sig: str, hold: str, sha256: str) -> Accepted:
        self._present()
        path = f"{self._tmp}/awg-bot-update-{secrets.token_hex(8)}.tgz"
        try:
            self._host.take(archive, path, limit=ARCHIVE_MAX, mode=0o600)
        except OSError as e:
            raise ApiError("failed", {"why": "store", "os": errno_word(e)}) from None
        try:
            got, role = self._checked(path, sig, sha256)
            if role:
                self._keep_sig(path, sig, got.version)
            env = {"AWG_UPDATE_CLEANUP": path}
            if hold:
                env["AWG_UPDATE_HOLD"] = hold
            if got.sha256 == sha256:
                # тот самый архив, что агент сверил с выпуском: установщик второй раз GitHub не спрашивает
                env["AWG_BOT_VERIFIED_SHA256"] = got.sha256
            if role:
                env["AWG_BOT_SIGNED"] = role
            unit = self._detach(UNIT_APPLY, [self._bin, "update", path], env)
        except BaseException:
            self._drop(path)
            raise
        log.info("обновление: v%s (sha256 %s…, %s) — установщик запущен юнитом %s", got.version, got.sha256[:12],
                 f"подпись ключом {role}" if role else "без подписи", unit)
        return got

    def _checked(self, path: str, sig: str, sha256: str) -> tuple[Accepted, str]:
        """Архив в файле `path` против подписи; ответ — принятое и роль ключа
        (пусто — принят без подписи). Не принят — `denied` с причиной."""
        try:
            keys = verify.trusted(self._keys)
        except verify.Refused as e:
            if e.why != "no_keys":
                raise _denied(e.why, sig) from None
            keys = None
        if keys is not None and not sig:
            raise _denied(NO_SIG, sig)
        try:
            with self._host.open(path) as f:
                if keys is not None:
                    seen = verify.verify(f, sig.encode("utf-8", "replace"), keys)
                    return Accepted(seen.version, seen.sha256, True), seen.role
                have = verify.sha256_of(f)
                if have != sha256:
                    raise _denied("sha_mismatch", sig, signed=False)
                f.seek(0)
                version = verify.archive_version(f)
        except verify.Refused as e:
            raise _denied(e.why, sig) from None
        except OSError as e:
            raise ApiError("failed", {"why": "read", "os": errno_word(e)}) from None
        # переходное состояние: ключей подписи в установленной поставке ещё нет
        log.warning("обновление: в поставке нет ключей подписи — v%s принят без подписи, по sha256 %s…",
                    version, have[:12])
        return Accepted(version, have, False), ""

    def _keep_sig(self, path: str, sig: str, version: str) -> None:
        """Принятая подпись — файлом рядом с архивом. Не легла — обновление идёт:
        пара сохранится без подписи, как прежде, набор шлюза соберётся из кода."""
        try:
            self._host.write(path + SIG_SUFFIX, sig.encode("utf-8"), mode=0o600)
        except (ApiError, OSError) as e:
            log.warning("обновление: подпись v%s рядом с архивом не легла (%s) — пара для набора шлюза будет "
                        "без подписи", version, e)

    def _drop(self, path: str) -> None:
        try:
            self._host.remove(path)
        except (ApiError, OSError) as e:
            log.warning("обновление: архив в %s не убран (%s)", self._tmp, e)
        try:
            if self._host.exists(path + SIG_SUFFIX):
                self._host.remove(path + SIG_SUFFIX)
        except (ApiError, OSError) as e:
            log.warning("обновление: подпись в %s не убрана (%s)", self._tmp, e)

    # ── служебные команды установщика ────────────────────────────────────────
    def alive(self) -> None:
        self._present()
        self._detach(UNIT_COMMIT, [self._bin, "__update_guard", "--alive"], {})

    def commit(self) -> None:
        self._present()
        self._detach(UNIT_COMMIT, [self._bin, "__update_commit"], {})

    def revert(self) -> None:
        self._present()
        self._detach(UNIT_REVERT, [self._bin, "__update_revert"], {})

    def revert_ready(self) -> bool:
        self._present()
        try:
            done = self._host.run([self._bin, "__update_revert", "--check"], timeout=CHECK_S, ok=(0, 2))
        except ApiError as e:
            log.warning("обновление: проверка отката не ответила (%s %r)", e.name, e.data)
            raise
        return done.code == 0

    def prev_sweep(self) -> PrevData:
        self._present()
        try:
            done = self._host.run([self._bin, "__prev_data_sweep"], timeout=SWEEP_S)
        except ApiError as e:
            log.warning("обновление: уборка снимка данных не ответила (%s %r)", e.name, e.data)
            raise
        m = _SWEEP.fullmatch(done.out.strip())
        if m is None:
            log.warning("обновление: уборка снимка данных ответила не по форме: %r", tail(done.out))
            raise ApiError("failed", {"cmd": "awg-bot", "why": "output"})
        version = m["ver"] or m["ver_u"] or ""
        got = PrevData(_STATES[m["state"] or m["state_v"] or m["state_u"]], "" if version == "?" else version,
                       int(m["until"] or 0))
        if got.state == "dropped":
            log.info("обновление: снимок данных v%s убран по сроку", got.version or "?")
        return got

    # ── общее ────────────────────────────────────────────────────────────────
    def _present(self) -> None:
        if not self._host.exists(self._bin):
            raise ApiError("failed", {"cmd": "awg-bot", "why": "absent"})

    def _detach(self, prefix: str, argv: list[str], env: Mapping[str, str]) -> str:
        """Команда установщика временным юнитом; имя юнита — со случайным хвостом
        (повтор не упрётся в «юнит уже есть»). Не запустился — `failed`."""
        unit = f"{prefix}-{secrets.token_hex(4)}"
        setenv = [f"--setenv={key}={value}" for key, value in env.items()]
        try:
            self._host.run(["systemd-run", "--collect", "--quiet", *setenv, f"--unit={unit}", *argv], timeout=SPAWN_S)
        except ApiError as e:
            if e.name == "unavailable":                  # systemd-run нет на хосте — тот же исход: не запустился
                raise ApiError("failed", {"cmd": "systemd-run", "why": "absent"}) from None
            raise
        return unit
