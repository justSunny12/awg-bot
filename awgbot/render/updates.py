"""updates.py — тексты событий обновления сервера AWG: доступна новая версия,
итог обновления после перезапуска (со списком изменений под катом), откат
сторожем, снимок данных прежней версии убран, установка прервалась.

Слова — от прежних функций текста (`domain/notices/updates`,
`domain/notices/fleet`, `bot/texts/updates`, строка обвязки обновления); у итога
самообновления заголовок выделен, как у итога хода. Репозиторий выпусков — настройка установки: `render`
настроек не читает, он приходит полем события (нет поля — репозиторий проекта).
"""
from __future__ import annotations

from typing import Final

from awgbot.proto import events as ev
from awgbot.render.events import Shown, template
from awgbot.render.units import plural_ru
from awgbot.render.words import esc_q, text, ver

# Лимит сообщения Telegram — 4096 символов. Changelog кладём в сворачиваемую
# цитату; если тело релиза + шапка не влезают, режем тело по границе строки.
TG_LIMIT: Final = 4096
CHANGELOG_URL: Final = "https://github.com/justSunny12/awg-bot/blob/main/docs/CHANGELOG.md"
REPO: Final = "justSunny12/awg-bot"
# обновлённый сервер не вышел на связь: причина — у агента либо у бота, жизнь подтверждают оба
JOURNAL: Final = "<code>journalctl -u awg-agent -u awg-bot -o short-iso</code>"
# строки набора пишет агент — и на сервере AWG, и на шлюзе (службы бота на шлюзе нет)
AGENT_JOURNAL: Final = "<code>journalctl -u awg-agent -o short-iso</code>"
# самообновление идёт отдельным юнитом, а не службой: почему оно не встало, видно в журнале этого юнита
SELF_JOURNAL: Final = "<code>journalctl -u awg-bot-selfupdate* -o short-iso</code>"

# прежняя версия вернулась со своими данными: сделанное на новой осталось в ней. Говорится только там, где что-то
# возвращалось, — отдельной строкой после причины
LOST: Final = "Изменения, сделанные в процессе обновления, могли быть утеряны"


def release_url(tag: str, repo: str = "") -> str:
    """Страница релиза на GitHub — список изменений версии. Админ читает
    релиз, а не коммиты и диффы."""
    return f"https://github.com/{repo or REPO}/releases/tag/{tag}"


def changelog_title(tag: str) -> str:
    """Заголовок раскрываемого блока со списком изменений — один на все экраны."""
    return f"{esc_q(ver(tag))} — список изменений"


def changelog_link(tag: str = "", repo: str = "") -> str:
    """Хвост обрезанного списка изменений — ссылка на страницу релиза; без
    тега — на журнал целиком."""
    url = release_url(tag, repo) if tag else CHANGELOG_URL
    return f'<a href="{esc_q(url)}">Весь список изменений — на GitHub</a>'


def changelog_block(body: str, header: str, tag: str = "", repo: str = "") -> str:
    """<blockquote expandable> с телом релиза, усечённым под лимит Telegram.

    Тело экранируем целиком ДО обрезки (рвать нечего — тегов внутри нет), режем
    по границам строк под остаток бюджета. Обрезали — честный хвост. Возвращает
    готовую цитату (или пустую строку, если тела нет)."""
    # бюджет под содержимое цитаты = лимит − шапка − теги
    lines = changelog_lines(body, TG_LIMIT - len(header) - len("<blockquote expandable></blockquote>"), tag, repo)
    return "<blockquote expandable>" + "\n".join(lines) + "</blockquote>" if lines else ""


def changelog_lines(body: str, budget: int, tag: str = "", repo: str = "") -> list[str]:
    """Список изменений строками HTML не длиннее `budget` знаков; не вошёл целиком — срез по строкам и ссылка на весь."""
    body = (body or "").strip()
    if not body:
        return []
    lines = [esc_q(line) for line in body.split("\n")]
    if sum(map(len, lines)) + len(lines) - 1 <= budget - len(changelog_link(tag, repo)) - 19:
        return lines
    left = budget - len(changelog_link(tag, repo)) - 19               # «…», переводы строк и запас
    kept = []
    for line in lines:
        left -= len(line) + 1
        if left < 0:
            break
        kept.append(line)
    return [*kept, "…", changelog_link(tag, repo)]


def _with_changes(head: str, body: str, tag: str, repo: str) -> str:
    """Строка-заголовок и под ней список изменений раскрываемой цитатой; списка нет — одна строка, без пустого хвоста."""
    header = head + "\n"
    block = changelog_block(body, header, tag, repo)
    return header + block if block else head


def available(tag: str, body: str, installed: str, repo: str = "") -> str:
    """Уведомление о доступной новой версии — цели набора обновлений. Тело — её
    changelog; пропущенные ступени не перечисляются: старшая версия включает
    правки младших. installed — от чего («сейчас»): выпуск набора."""
    return _with_changes(f"⬆️ <b>Доступна {esc_q(ver(tag))}</b> · сейчас {esc_q(ver(installed))}", body, tag, repo)


def applied(tag: str, body: str, repo: str = "") -> str:
    """Итог успешного self-update (после рестарта): остаётся в истории.
    Changelog установленной версии — под катом, как в уведомлении."""
    return _with_changes(f"✅ <b>Обновлено до {esc_q(ver(tag))}</b>", body, tag, repo)


PREV_DAYS: Final = 7          # срок снимка после фиксации (PREV_DATA_DAYS установщика)
PREV_FAR_DAYS: Final = 30     # дальний предел (PREV_DATA_FAR_DAYS): шлюз без сессии с сервером не ниже себя


def prev_data_dropped(version: str, gateway: bool = False, far: bool = False) -> str:
    """Снимок данных прежней версии убран по сроку (суточный такт уборки):
    возврата командой больше нет. `version` — чьи данные были в снимке;
    пусто — в снимке она не записана, строка идёт без неё. У шлюза команды
    возврата нет — он возвращается только вместе с сервером AWG; `far` — убран
    по дальнему пределу (обычный срок ждал сессии с сервером)."""
    v = f" {esc_q(ver(version))}" if str(version or "").strip() else ""
    days = PREV_FAR_DAYS if far else PREV_DAYS
    if gateway:
        back = f"на{v}" if v else "на прежнюю версию"
        return (f"Снимок данных{v} убран: прошло {days} дней после обновления — вернуться вместе с сервером AWG "
                f"{back} больше нельзя")
    return (f"Снимок данных{v} убран: прошло {days} дней после обновления — "
            f"<code>awg-bot rollback</code> больше недоступен")


def not_applied(tag: str, installed: str) -> str:
    """Самообновление не встало: работает прежняя версия; списка изменений нет — изменений не случилось."""
    return (f"⚠️ <b>Обновление до {esc_q(ver(tag))} не применилось</b>, работает {esc_q(ver(installed))}. "
            f"Журнал: {SELF_JOURNAL}")


def guard_window(minutes: int) -> str:
    """«за N минут» окна сторожа."""
    return f"{int(minutes)} {plural_ru(int(minutes), 'минуту', 'минуты', 'минут')}"


def rolled_back(tag: str, prev: str, minutes: int) -> str:
    """Сторож вернул прежнюю версию сервера AWG вне хода: в ходе это говорит его итог (`render/running.py`)."""
    return (f"⚠️ Обновление до {esc_q(ver(tag))} отменено: обновлённый сервер AWG не вышел на связь за "
            f"{guard_window(minutes)} — вернул {esc_q(ver(prev))}. Журнал: {JOURNAL}\n{LOST}")


# установка прервалась (обвязка обновления, `install/lib/updpost.sh`, `prevreturn.sh`): что вернулось
ABORTED_WHAT: Final = {
    "partial": "Код уже подменён, но довести установку не удалось. Сервис поднят на том, что есть.",
    "reverted": ("Довести установку не удалось — вернул прежнюю версию: и код, и окружение. Сервис поднят.\n\n"
                f"{LOST}."),
    "reverted_with_data": ("Довести установку не удалось — вернул прежнюю версию: код, окружение, юниты и данные на "
                           f"момент обновления. Сервис поднят.\n\n{LOST}."),
}


def install_aborted(what: str, gateway: bool = False) -> str:
    """У шлюза команды обновления нет: повторит сервер AWG."""
    again = ("обновление повторит сервер AWG." if gateway
             else "повторить: <code>sudo awg-bot update &lt;архив&gt;</code>.")
    return ("⚠️ <b>Обновление прервалось.</b>\n\n" + what + "\n\n"
            f"Посмотреть причину: {AGENT_JOURNAL if gateway else JOURNAL}, " + again)


# ── шаблоны ──────────────────────────────────────────────────────────────────

def _tag(s: Shown) -> str:
    """Тег выпуска по версии поля: поле несёт версию без буквы «v», страница релиза — по тегу с ней."""
    return "v" + text(s, "version")


@template(ev.evt_softwareUpdate_available)
def _available(s: Shown) -> str:
    return available(_tag(s), text(s, "body"), text(s, "installed"), text(s, "repo"))


@template(ev.evt_softwareUpdate_applied)
def _applied(s: Shown) -> str:
    return applied(_tag(s), text(s, "body"), text(s, "repo"))


@template(ev.evt_softwareUpdate_not_applied)
def _not_applied(s: Shown) -> str:
    return not_applied(text(s, "version"), text(s, "installed"))


@template(ev.evt_softwareUpdate_prev_data_dropped)
def _prev_data_dropped(s: Shown) -> str:
    return prev_data_dropped(text(s, "version"), s.get("gateway") is True, s.get("far") is True)


@template(ev.evt_softwareUpdate_rolled_back)
def _rolled_back(s: Shown) -> str:
    window = s.get("window")
    return rolled_back(text(s, "version"), text(s, "prev"), int(window) // 60 if isinstance(window, int) else 0)


@template(ev.evt_softwareUpdate_install_aborted, variants=["partial"])
def _aborted_partial(s: Shown) -> str:
    return install_aborted(ABORTED_WHAT["partial"], s.get("gateway") is True)


@template(ev.evt_softwareUpdate_install_aborted, variants=["reverted"])
def _aborted_reverted(s: Shown) -> str:
    return install_aborted(ABORTED_WHAT["reverted"], s.get("gateway") is True)


@template(ev.evt_softwareUpdate_install_aborted, variants=["reverted_with_data"])
def _aborted_with_data(s: Shown) -> str:
    return install_aborted(ABORTED_WHAT["reverted_with_data"], s.get("gateway") is True)
