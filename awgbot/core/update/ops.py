"""ops.py — исполнение операций модуля update.

Архив агента кладётся в свой файл (0600, новое случайное имя) в своём каталоге под `/tmp`
(0700, случайное имя, создан новым): имена внутри не видны и не заняты заранее никем, кроме
root. Установщик читает архив уже после того, как агент и служба хоста остановлены, и сам
убирает его по окончании (`AWG_UPDATE_CLEANUP` — путь архива в этом каталоге, только из
`/tmp`; каталог — вместе с ним). До запуска установщика файл проверен здесь; не принят или
юнит не запустился — каталог убран целиком. Принятая подпись ложится рядом новым файлом
`<архив>.sig` (0600) и живёт с архивом: установщик сохраняет пару для набора шлюза, а без
файла подписи набор повёз бы шлюзу архив, который тот с ключами подписи не поставит.

Обновление идёт только вперёд: версия принятого архива (из проверенной подписи, без
ключей — из архива) сверяется с установленной по всем цифрам номера, как у установщика
(`version_lt`): старше — отказ, архив и подпись убраны; та же версия понижением не
считается. Установщик сверяет ещё раз сам — вторым рубежом.

Команды установщика идут временным юнитом (`systemd-run --collect`): в группе
процессов службы хоста они были бы сняты вместе с ней на её же остановке. Окружение
юнита — только названное здесь; значения — по форме (шаг набора — латиница и
цифры, sha256 — hex, роль ключа — из перечня проверки подписи), путь архива —
свой. Проверка «есть ли на что откатиться» и уборка снимка данных по сроку
ничего не останавливают и идут обычным запуском с ожиданием итога.

Восстановление из резервной копии (`awg-bot restore`) идёт тем же временным
юнитом, на установленном коде. Файл называет агент, а каталог копий — его: проверка имени
там ничего не гарантирует (между ней и чтением root-скриптом каталог подменят ссылкой).
Поэтому принимается только файл прямо в каталоге резервных копий приложения, и служба хоста
сама открывает его без следования ссылкам, обычным файлом, и копирует в свой файл (0600) в
своём каталоге под `/tmp` (0700) — сценарию восстановления уходит путь её копии
(`AWG_RESTORE_CLEANUP` — он же: копию с каталогом убирает установщик по окончании, а сверх него —
сам юнит по выходе, `ExecStopPost=`, при любом исходе сценария, перед этим доведя прерванное по журналу
замены; юнит не запустился — служба хоста; имя юнита — в его окружении, `AWG_RESTORE_UNIT`). Копию из чата (`restore-pending.tgz.enc`) сценарий узнаёт по
имени и берёт план из вопроса рядом с ней — план копируется рядом тем же правилом, а
подлинники обоих служба хоста убирает из каталога копий, когда юнит поставлен (прежде их
убирал сценарий по окончании). Другого файла восстановление не берёт: копию из чата или терминала
агент перешифровывает одноразовым ключом, и без ключа в плане сценарию её не открыть; оба файла —
агента (владелец — владелец каталога копий) и без второй жёсткой ссылки: чужой файл, на который агент
сослался бы ссылкой, root не прочтёт. Выпуск копии здесь не сверяется: копию со старшего выпуска
отвергает сценарий восстановления до остановки служб.

Занятость установки: замок установки держит живой процесс (pid в отметке установщика) либо
архив как раз проверяется здесь и уходит юниту. Отметку пишет установщик; служба хоста
только читает её и пробует pid сама — агент чужих процессов не пробует. Отметка лежит в
каталоге данных агента: читается без следования ссылкам, неблокирующим открытием и только
обычным файлом (канал на её месте не держит поток).

Установка, откат набора и восстановление останавливают службу хоста, а шаг задания, оборванный
посреди, оставил бы хост наполовину переделанным: идёт задание — им `busy{why: job, kind}`, идёт
установка — заданию `busy{why: update}` (вход заданий `admit` реестр зовёт под своим замком). `_busy`
берётся раньше чтения заданий, а вход проверяет его под замком реестра — пара неделима.
"""
from __future__ import annotations

import logging
import posixpath
import re
import secrets
import threading
from datetime import datetime
from pathlib import Path
import json
import os
from typing import Final, Mapping, Sequence

from awgbot.core import verify
from awgbot.core.os.host import Host, errno_word, read_failed, tail
from awgbot.core.os.jobs import Jobs
from awgbot.core.update._res import (ARCHIVE_PREFIX, BACKUPS, PENDING, PENDING_PLAN, RESTORE_PREFIX, RUNNING,
                                     SIG_SUFFIX, TMP_DIR, UNIT_APPLY, UNIT_COMMIT, UNIT_RESTORE, UNIT_REVERT,
                                     WORK_PREFIX)
from awgbot.core.update.model import ARCHIVE_MAX, SIG_MAX, Accepted, PrevData, PrevState, UpdateState, Version
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.transport.fds import close_all
from awgbot.proto.types import Fd, Moment

log = logging.getLogger("awgbot.core")

SPAWN_S: Final = 20.0                    # запуск временного юнита: работы установщика не ждёт
RESTORE_STOP_S: Final = 900              # останов юнита восстановления: ловушка и возврат по журналу — до десятка
                                         # остановов и запусков частей и интерфейсов, у каждого свой срок до 90 с
CHECK_S: Final = 30.0                    # `__update_revert --check`
SWEEP_S: Final = 30.0                    # `__prev_data_sweep`: снимок и прежнее окружение убираются на месте
RUNNING_MAX: Final = 64                  # байт отметки установщика: pid и время
COPY_MAX: Final = 4 << 30                # байт файла восстановления: копия несёт базу агента
PLAN_MAX: Final = 1 << 20                # байт плана из вопроса рядом с копией из чата
_HOLD: Final = re.compile(r"[0-9A-Za-z]{0,16}")
_SHA: Final = re.compile(r"[0-9a-f]{64}")
_VERSION: Final = re.compile(r"[0-9]{1,6}(?:\.[0-9]{1,6}){2,3}")    # номер версии без «v»: 4.2.0, 4.9.0.12
# итог `__prev_data_sweep` — одна строка; версия «?» — в снимке она не записана
_SWEEP: Final = re.compile(r"(?P<state>none|busy)|(?P<state_v>pending|dropped) (?P<ver>\S{1,32})"
                           r"|(?P<state_u>kept) (?P<ver_u>\S{1,32}) (?P<until>[0-9]{1,12})")
_STATES: Final[Mapping[str, PrevState]] = {"none": "none", "pending": "pending", "kept": "kept",
                                           "dropped": "dropped", "busy": "busy"}


def older(version: str, installed: str) -> bool:
    """`version` строго старше `installed` — по всем цифрам номера (X.Y.Z или X.Y.Z.P), как
    `version_lt` установщика (`sort -V`): «5.0.0» старше «5.0.0.1». Номер не по форме —
    не сравнивается (не старше): форму версии архива уже проверила подпись."""
    if _VERSION.fullmatch(version) is None or _VERSION.fullmatch(installed) is None:
        return False
    return tuple(int(x) for x in version.split(".")) < tuple(int(x) for x in installed.split("."))


def _signed_version(sig: str) -> str:
    """Версия, названная в подписи (подписи нет или она не разбирается — «?»): для строки
    журнала. Ни подписи, ни путей к файлам в строке нет."""
    try:
        return verify.parse(sig.encode("utf-8", "replace")).version if sig else "?"
    except verify.Refused:
        return "?"


def _denied(why: str, sig: str, **more: object) -> ApiError:
    """Отказ проверки — с причиной и в журнал: агенту приходит только код, и без
    строки здесь на хосте не видно, почему выпуск не встал."""
    log.warning("обновление отклонено: %s (v%s по подписи)", why, _signed_version(sig))
    return ApiError("denied", {"why": why, **more})


def _restore_denied(why: str, name: str = "denied", **more: object) -> ApiError:
    """Отказ запуска восстановления — с причиной и в журнал. Пути в строку не
    идут: не прошедший проверку путь назвал вызывающий."""
    log.warning("восстановление не запущено: %s", why)
    return ApiError(name, {"why": why, **more})


def _word(e: ApiError | OSError) -> str:
    """Причина для строки журнала: слово errno или имя отказа — без путей."""
    return errno_word(e) if isinstance(e, OSError) else e.name


def _keyed(fd: int) -> bool:
    """План из вопроса несёт ключ копии: без него сценарий копию не откроет. Читается с начала, не
    сдвигая дескриптор (его затем копирует `take`)."""
    raw, off = b"", 0
    while len(raw) <= PLAN_MAX:
        chunk = os.pread(fd, 65536, off)
        if not chunk:
            break
        raw, off = raw + chunk, off + len(chunk)
    try:
        plan = json.loads(raw.decode("utf-8")) if len(raw) <= PLAN_MAX else None
    except (ValueError, RecursionError):               # вложенность глубже стека разборщика — тоже не план
        return False
    key = plan.get("copy_key") if isinstance(plan, dict) else None
    return isinstance(key, str) and bool(key)


def _spawn_failed(program: str, **more: object) -> ApiError:
    return ApiError("failed", {"why": "spawn", "program": program, **more})


class Update:
    def __init__(self, host: Host, jobs: Jobs, *, awg_bot: str, agent_data: str, state: str | None,
                 installed: str, keys_dir: Path = verify.KEYS_DIR, tmp_dir: str = TMP_DIR) -> None:
        """`jobs` — реестр заданий службы хоста; `awg_bot` — установщик поставки (полный путь хоста); `agent_data` — каталог данных
        агента (каталог резервных копий); `state` — каталог состояния службы хоста (в нём
        отметка установщика; `None` — каталога нет, установщика тоже); `installed` — версия
        установленной поставки; `keys_dir` — ключи подписи установленной поставки;
        `tmp_dir` — куда ложится архив (установщик убирает его только из `/tmp`)."""
        self._host: Final = host
        self._jobs: Final = jobs
        self._bin: Final = awg_bot
        self._keys: Final = keys_dir
        self._installed: Final = installed
        self._tmp: Final = tmp_dir.rstrip("/") or "/"
        self._data: Final = agent_data.rstrip("/")
        self._backups: Final = f"{self._data}/{BACKUPS}"
        self._state: Final = None if state is None else state.rstrip("/")
        self._running: Final = f"{self._state}/{RUNNING}"
        self._busy: Final = threading.Lock()        # архив проверяется и уходит юниту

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
                self._idle()
                return self._apply(archive, sig, hold, sha256)
            finally:
                self._busy.release()
        finally:
            close_all((archive,))

    def _apply(self, archive: int, sig: str, hold: str, sha256: str) -> Accepted:
        self._present()
        try:
            work = self._host.mkdtemp(self._tmp, WORK_PREFIX)
        except OSError as e:
            raise ApiError("failed", {"why": "store", "detail": errno_word(e)}) from None
        path = f"{work}/{ARCHIVE_PREFIX}{secrets.token_hex(8)}.tgz"
        try:
            self._host.take(archive, path, limit=ARCHIVE_MAX, mode=0o600)
        except OSError as e:
            self._drop(work)
            raise ApiError("failed", {"why": "store", "detail": errno_word(e)}) from None
        except BaseException:
            self._drop(work)
            raise
        try:
            got, role = self._checked(path, sig, sha256)
            if older(got.version, self._installed):
                raise _denied("older", sig, installed=self._installed, version=got.version)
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
            self._drop(work)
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
            raise _denied("no_sig", sig)
        try:
            with self._host.open(path) as f:
                if keys is not None:
                    seen = verify.verify(f, sig.encode("utf-8", "replace"), keys)
                    return Accepted(Version(seen.version), seen.sha256, True), seen.role
                have = verify.sha256_of(f)
                if have != sha256:
                    raise _denied("sha_mismatch", sig, signed=False)
                f.seek(0)
                version = verify.archive_version(f)
        except verify.Refused as e:
            raise _denied(e.why, sig) from None
        except OSError as e:
            raise read_failed(path, e) from None
        # сборка без ключей подписи: архив принят по sha256, который агент сверил с выпуском
        log.warning("обновление: в поставке нет ключей подписи — v%s принят без подписи, по sha256 %s…",
                    version, have[:12])
        return Accepted(Version(version), have, False), ""

    def _keep_sig(self, path: str, sig: str, version: str) -> None:
        """Принятая подпись — новым файлом рядом с архивом (каталог свой, имя в нём занять
        некому). Не легла — обновление идёт: пара сохранится без подписи, набор шлюза
        соберётся из кода."""
        folder, name = posixpath.split(path + SIG_SUFFIX)
        try:
            self._host.place(folder, name, sig.encode("utf-8"), mode=0o600, owner=None, limit=SIG_MAX)
        except (ApiError, OSError) as e:
            log.warning("обновление: подпись v%s рядом с архивом не легла (%s) — пара для набора шлюза будет "
                        "без подписи", version, _word(e))

    def _drop(self, work: str) -> None:
        """Свой каталог под `/tmp` — целиком: архив и подпись либо копия восстановления."""
        try:
            for name in self._host.names(work):
                self._host.remove(f"{work}/{name}")
            self._host.rmdir(work)
        except (ApiError, OSError) as e:
            log.warning("обновление: временные файлы в %s не убраны (%s)", self._tmp, _word(e))

    # ── занятость установки ──────────────────────────────────────────────────
    def state(self) -> UpdateState:
        busy = self._busy.locked() or self._install_running()
        return UpdateState(busy, tuple(dict.fromkeys(j.kind for j in self._jobs.running())))

    def admit(self) -> None:
        """Вход заданий (зовёт реестр под своим замком): идёт установка или архив как раз
        принимается — `busy{why: update}`; отметка установщика не читается — `failed{why: read}`."""
        if self._busy.locked() or self._install_running():
            raise ApiError("busy", {"why": "update"})

    def _idle(self) -> None:
        """Под замком `_busy`: идёт задание — `busy{why: job, kind}`; идёт установка — `busy{why: update}`."""
        kinds = [j.kind for j in self._jobs.running()]
        if kinds:
            raise ApiError("busy", {"why": "job", "kind": kinds[0]})
        if self._install_running():
            raise ApiError("busy", {"why": "update"})

    def _install_running(self) -> bool:
        """Замок установки занят: pid установщика в его отметке жив (скрипт восстановления
        и установщик всё равно возьмут замок сами). Отметки нет, она пуста или pid не по
        форме — свободен; есть, а не прочитана — `failed{why: read}`: «не узнать» — не
        «свободно»."""
        if self._state is None:
            return False
        try:
            raw = self._host.read_in(self._state, RUNNING, limit=RUNNING_MAX)
        except FileNotFoundError:
            return False
        except OSError as e:
            raise read_failed(self._running, e) from None
        except ApiError as e:
            if e.name == "limit":                        # не отметка установщика — замка она не держит
                return False
            raise
        first = raw.split()[:1]
        try:
            pid = int(first[0]) if first else 0
        except ValueError:
            return False
        return pid > 1 and self._host.exists(f"/proc/{pid}")

    # ── служебные команды установщика ────────────────────────────────────────
    def alive(self) -> None:
        self._present()
        self._detach(UNIT_COMMIT, [self._bin, "__update_guard", "--alive"], {})

    def commit(self) -> None:
        self._present()
        self._detach(UNIT_COMMIT, [self._bin, "__update_commit"], {})

    def revert(self) -> None:
        self._present()
        if not self._busy.acquire(blocking=False):
            raise ApiError("busy", {"why": "update"})
        try:
            self._idle()
            self._detach(UNIT_REVERT, [self._bin, "__update_revert"], {})
        finally:
            self._busy.release()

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
            raise ApiError("failed", {"why": "output", "program": "awg-bot", "detail": tail(done.out)})
        version = m["ver"] or m["ver_u"] or ""
        until = m["until"]
        got = PrevData(_STATES[m["state"] or m["state_v"] or m["state_u"]],
                       Version("" if version == "?" else version),
                       Moment(datetime.fromtimestamp(int(until)).astimezone().isoformat(timespec="seconds"))
                       if until else None)
        if got.state == "dropped":
            log.info("обновление: снимок данных v%s убран по сроку", got.version or "?")
        return got

    # ── восстановление из резервной копии ────────────────────────────────────
    def restore(self, copy: str) -> str:
        name = self._backup_name(copy)
        opened = self._open_copy(name)
        try:
            self._present()
            if not self._busy.acquire(blocking=False):   # архив установки как раз проверяется и уходит юниту
                raise _restore_denied("update", "busy")
            try:
                try:
                    self._idle()
                except ApiError as e:
                    log.warning("восстановление не запущено: %s", e.data.get("why"))
                    raise
                work = self._stage(opened)
                staged = f"{work}/{name}"
                try:
                    # По выходе юнит сам доводит прерванное по журналу замены (сценарий, убитый KILL посреди
                    # замены, оставил бы хост наполовину заменённым, а части — стоящими) и убирает каталог копии
                    # (иначе в `/tmp` осталась бы расшифровываемая копия с ключом в плане). Срок останова — на
                    # ловушку сценария и на этот возврат: их шаги — остановы и запуски частей и интерфейсов
                    unit = self._detach(UNIT_RESTORE, [self._bin, "restore", "--yes", staged],
                                        {"AWG_RESTORE_CLEANUP": staged}, unit_env="AWG_RESTORE_UNIT",
                                        after=[["-" + self._bin, "restore", "--settle"], ["/bin/rm", "-rf", "--", work]],
                                        stop_s=RESTORE_STOP_S)
                except BaseException:
                    self._drop(work)
                    raise
            finally:
                self._busy.release()
        finally:
            close_all(tuple(fd for _, fd, _ in opened))
        if name == PENDING:
            self._unpend()
        log.info("восстановление: копия %s — `awg-bot restore` запущен юнитом %s", name, unit)
        return unit

    def _backup_name(self, path: str) -> str:
        """Имя файла восстановления: прямо в каталоге копий (без подкаталогов и обхода), и только
        копия, приготовленная агентом (`restore-pending.tgz.enc`). Иначе — `denied{why: copy}`."""
        if (not path or posixpath.normpath(path) != path or posixpath.dirname(path) != self._backups
                or posixpath.basename(path) != PENDING):
            raise _restore_denied("copy")
        return posixpath.basename(path)

    def _open_copy(self, name: str) -> list[tuple[str, int, int]]:
        """Файл восстановления (и план рядом с копией из чата) — открытыми дескрипторами:
        `(имя, дескриптор, предел)`; закрывает вызывающий. Файл открывается в каталоге копий
        без следования ссылкам на любом звене и только обычным: нет его, ссылка, канал, не
        файл, ссылка на месте каталога копий, владелец не тот, что у каталога копий, вторая жёсткая ссылка,
        плана нет или в нём нет ключа копии — `denied{why: copy}`."""
        owner = self._host.owner(self._backups)
        opened: list[tuple[str, int, int]] = []
        try:
            for member, limit in ((name, COPY_MAX), (PENDING_PLAN, PLAN_MAX)):
                try:
                    opened.append((member, self._host.open_in(self._backups, member), limit))
                except OSError:
                    raise _restore_denied("copy") from None
                st = os.fstat(opened[-1][1])
                if owner is None or st.st_uid != owner or st.st_nlink != 1:
                    raise _restore_denied("copy")
            if not _keyed(opened[-1][1]):
                raise _restore_denied("copy")
        except BaseException:
            close_all(tuple(fd for _, fd, _ in opened))
            raise
        return opened

    def _stage(self, opened: list[tuple[str, int, int]]) -> str:
        """Открытое `_open_copy` — копиями (0600) в свой каталог под `/tmp`; ответ — путь
        каталога. Копия не легла (место, предел) — `failed{why: store}`, своего каталога не
        остаётся."""
        try:
            work = self._host.mkdtemp(self._tmp, RESTORE_PREFIX)
        except OSError as e:
            raise ApiError("failed", {"why": "store", "detail": errno_word(e)}) from None
        try:
            for member, fd, limit in opened:
                self._host.take(fd, f"{work}/{member}", limit=limit, mode=0o600)
        except OSError as e:
            self._drop(work)
            raise ApiError("failed", {"why": "store", "detail": errno_word(e)}) from None
        except ApiError as e:
            self._drop(work)
            if e.name == "limit":
                raise ApiError("failed", {"why": "store", "detail": "EFBIG"}) from None
            raise
        return work

    def _unpend(self) -> None:
        """Подлинники копии из чата и плана — прочь из каталога копий: сценарий восстановления
        уберёт свои копии, а прежде убирал эти (ссылка на их месте убирается сама)."""
        for member in (PENDING, PENDING_PLAN):
            try:
                self._host.unlink_in(self._backups, member)
            except (ApiError, OSError) as e:
                log.warning("восстановление: %s в каталоге копий не убран (%s)", member, _word(e))

    # ── общее ────────────────────────────────────────────────────────────────
    def _present(self) -> None:
        """Установщика нет на хосте — юнит не с чем запускать: `failed{why: spawn}`."""
        if not self._host.exists(self._bin):
            raise _spawn_failed("awg-bot", detail="absent")

    def _detach(self, prefix: str, argv: list[str], env: Mapping[str, str], *, unit_env: str = "",
                after: Sequence[Sequence[str]] = (), stop_s: int = 0) -> str:
        """Команда установщика временным юнитом; имя юнита — со случайным хвостом
        (повтор не упрётся в «юнит уже есть»). `unit_env` — переменная окружения с именем юнита;
        `after` — команды юнита после выхода основной при любом её исходе (`ExecStopPost=`, по
        порядку); `stop_s` — срок его останова (`TimeoutStopSec=`). Не запустился —
        `failed{why: spawn}`; `systemd-run` не ответил в срок — отказ срока как есть (поставлен ли
        юнит, не известно)."""
        unit = f"{prefix}-{secrets.token_hex(4)}"
        setenv = [f"--setenv={key}={value}" for key, value in {**env, **({unit_env: unit} if unit_env else {})}.items()]
        props = [f"--property=ExecStopPost={' '.join(cmd)}" for cmd in after]
        if stop_s:
            props.append(f"--property=TimeoutStopSec={stop_s}")
        try:
            self._host.run(["systemd-run", "--collect", "--quiet", *setenv, *props, f"--unit={unit}", *argv],
                           timeout=SPAWN_S)
        except ApiError as e:
            if e.name == "unavailable":                  # systemd-run нет на хосте — тот же исход: не запустился
                raise _spawn_failed("systemd-run", detail="absent") from None
            if e.name == "failed" and e.data.get("why") in ("exit", "spawn"):
                raise _spawn_failed("systemd-run", **{k: v for k, v in e.data.items()
                                                      if k in ("code", "detail")}) from None
            raise
        return unit
