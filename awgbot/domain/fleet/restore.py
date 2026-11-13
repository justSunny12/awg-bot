"""restore.py — часть пакета fleet (см. __init__): восстановление бэкапа =
переход на выпуск бэкапа.

Версия бэкапа V против установленной C: V = C — как раньше; иначе нужен
выпуск vV с GitHub, и только тот, на котором снят бэкап: sha256 ассета =
digest метки. Бэкап без digest (сборка не из выпуска) — только на той же
версии. Списку выпусков из сохранённого не верим: в нём выпуски ниже
установленного могут быть без метаданных, а сравнить digest надо с тем, что
GitHub отдаёт сейчас, — запрос в сеть при осмотре. Снятый выпуск годится, с
предупреждением в вопросе; удалённый тег — отказ.

Функции модульные: их зовут и осмотр бэкапа в боте (в потоке), и терминал
(`tools.restore_release` до остановки сервиса).
"""
from __future__ import annotations

import logging
import os

from awgbot.common import config
from awgbot.agent.updates.github.release import UpdateError, parse_version
from awgbot.domain.notices import fleet as notes_
from awgbot.domain.releases import github

log = logging.getLogger(__name__)

SAME, UP, DOWN = "same", "up", "down"
RELEASE_FILE = "restore-pending.release.tgz"     # выпуск бэкапа, скачанный ботом до запуска restore
SIG_SUFFIX = ".sig"                               # подпись выпуска — рядом с архивом: там её ищет restore
# почему перехода на выпуск бэкапа нет — коды plan_release_why
NOT_RELEASE, GITHUB_DOWN, NO_RELEASE, OTHER_DIGEST = "not_release", "github_down", "no_release", "other_digest"
META_BAD, OTHER_GENERATION, UP_REQUIRES = "meta_bad", "other_generation", "up_requires"


def same_version(ver: str, cur: str, *, releases: bool = False) -> bool:
    """Версия бэкапа та же, что у кода. Обе стороны — сборки из выпуска
    (releases: у метки бэкапа и у установки есть digest выпуска) — строго
    полный номер X.Y.Z.P: хотфикс — тоже переход. Иначе (локальная сборка
    X.Y.Z.N) — по X.Y.Z, как раньше; не разобрана одна из двух (рабочая копия
    без версии) — без перехода."""
    want, have = parse_version(str(ver or "")), parse_version(str(cur or ""))
    if want is None or have is None:
        return True
    return want == have if releases else want[:3] == have[:3]


def plan_release(label: dict, installed: str | None = None, meta_cache: dict | None = None, *,
                 installed_release: bool = False) -> dict:
    """{"kind": same|up|down, "tag", "version", "from", "digest", "withdrawn",
    "release" (Release или None), "error" (отказ словами, без HTML)}.
    meta_cache — кэш метаданных проверки обновлений (тот же digest — без
    повторного запроса за ассетом метаданных). installed_release — у
    установки есть digest выпуска (meta.installed_digest): тогда «та же
    версия» — полный номер (same_version)."""
    out, why, data = plan_release_why(label, installed, meta_cache, installed_release=installed_release)
    if why:
        out["error"] = refusal_words(why, out["version"], data)
    return out


def refusal_words(why: str, ver: str, data: dict) -> str:
    """Слова отказа перехода по его коду (`plan_release_why`)."""
    if why == NOT_RELEASE:
        return notes_.restore_not_release(ver)
    if why == GITHUB_DOWN:
        return notes_.restore_github_down(ver)
    if why == NO_RELEASE:
        return notes_.restore_no_release(ver)
    if why == OTHER_DIGEST:
        return notes_.restore_other_digest(ver)
    if why == META_BAD:
        return notes_.restore_meta_bad(ver)
    if why == OTHER_GENERATION:
        return notes_.restore_other_generation(ver, data["generation"], data["here"])
    return notes_.restore_up_requires(ver, data["requires"])


def plan_release_why(label: dict, installed: str | None = None, meta_cache: dict | None = None, *,
                     installed_release: bool = False) -> tuple[dict, str, dict]:
    """То же, что plan_release, но отказ — кодом и данными к нему, а не словами:
    (итог без слов отказа, код или пусто, данные). Коды — те же, что у причин
    отказа перехода в договоре модуля обновлений агента."""
    cur = str(installed or config.INSTALLED_VERSION)
    ver = str(label.get("version") or "")
    out = {"kind": SAME, "tag": f"v{ver}" if ver and not ver.startswith("v") else ver, "version": ver,
           "from": cur, "digest": str(label.get("digest") or ""), "withdrawn": "", "release": None, "error": ""}
    if same_version(ver, cur, releases=installed_release and bool(out["digest"])):
        return out, "", {}
    want, have = parse_version(ver), parse_version(cur)
    out["kind"] = UP if want > have else DOWN
    digest = out["digest"]
    hexd = digest[7:] if digest.startswith("sha256:") else ""
    if not hexd:
        return out, NOT_RELEASE, {}
    try:
        # метаданные тега бэкапа — всегда, даже на предрелизной сборке
        releases = (github.list_releases(meta_cache=dict(meta_cache), meta_tag=out["tag"]) if meta_cache
                    else github.list_releases(meta_tag=out["tag"]))
    except UpdateError:
        return out, GITHUB_DOWN, {}
    rel = next((r for r in releases if r.version == want), None)
    if rel is None:
        return out, NO_RELEASE, {}
    if not rel.sha256 or rel.sha256 != hexd:
        return out, OTHER_DIGEST, {}
    if rel.meta_bad or not rel.usable():
        return out, META_BAD, {}
    from awgbot.infra import awglock
    gen, here = rel.awg_generation(), awglock.generation()
    if gen and here and gen != here:
        # другое поколение AmneziaWG — переход требует переезда профилей, а
        # восстановление его не ведёт
        return out, OTHER_GENERATION, {"generation": gen, "here": here}
    req = rel.requires("main")
    if out["kind"] == UP and req and have < tuple(req):
        # выпуск бэкапа ставится только с минимума — через него прыгать нельзя
        return out, UP_REQUIRES, {"requires": ".".join(str(x) for x in req)}
    out.update(release=rel, withdrawn=rel.withdrawn)
    return out, "", {}


def version_lines(rel: dict) -> list[str]:
    """Строки плана по итогу plan_release: строка версии и, у снятого выпуска, хвост."""
    if not rel or rel.get("kind") == SAME or rel.get("error"):
        return []
    out = [notes_.restore_version_line(rel["kind"], rel.get("from") or "", rel.get("version") or "")]
    if rel.get("withdrawn"):
        out.append(notes_.restore_withdrawn_line(rel.get("version") or "", rel["withdrawn"]))
    return out


def public(rel: dict) -> dict:
    """Итог plan_release без объекта выпуска — в план вопроса и в JSON."""
    return {k: v for k, v in (rel or {}).items() if k != "release"}


def fetch_release(rel: dict, dest_dir: str | None = None, name: str = RELEASE_FILE) -> str:
    """Скачать ассет выпуска бэкапа со сверкой sha256 (download_asset сверяет
    с digest ассета, равным digest метки) в каталог бэкапов, 0600. Путь;
    сеть или sha256 — UpdateError. name — имя файла: терминал качает в свой
    временный каталог под своим именем и с файлом бота не сталкивается.

    Подпись выпуска ложится рядом (`<путь>.sig`, 0600): её проверяет `awg-bot
    restore` ключами установленной поставки до остановки сервиса. У выпуска
    подписи нет — прежний файл подписи прочь: чужая подпись рядом с новым
    архивом не должна выглядеть его подписью (отказ всё равно будет, но словами
    «подпись от другого архива» вместо «подписи нет»)."""
    release = rel.get("release")
    if release is None:
        raise UpdateError(notes_.restore_github_down(rel.get("version") or ""))
    try:
        blob = github.download_asset(release)
    except UpdateError as e:
        log.warning("выпуск бэкапа %s не скачался: %s", release.tag, e)
        raise UpdateError(notes_.restore_fetch_failed(rel.get("version") or "")) from e
    d = dest_dir or str(config.BACKUP_DIR)
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, name)
    sig = bytes(getattr(blob, "sig", b"") or b"")
    _drop(path + SIG_SUFFIX)
    _write_private(path, blob)
    if sig:
        _write_private(path + SIG_SUFFIX, sig)
    return path


def _write_private(path: str, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)


def _drop(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


class FleetRestoreMixin:
    """Набор после восстановления."""

    def fleet_after_restore(self, version: str) -> None:
        """Сервер перешёл на выпуск бэкапа: выпуск набора — его версия,
        прежний ход ничего не значит; шлюзы пойдут следом по hello (вне хода,
        по одному). Остаётся только идущий ход на ту же версию: законченный
        (в том числе rollback_failed) держал бы следование шлюзов."""
        from .state import ACTIVE_RUN
        run = self.fleet_run()
        if run and (str(run.get("tag") or "").lstrip("v") != str(version).lstrip("v")
                    or run.get("state") not in ACTIVE_RUN):
            self.fleet_run_set({})
        self.fleet_release_set("")                     # выпуск набора — версия сервера
