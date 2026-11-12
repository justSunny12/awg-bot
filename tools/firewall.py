"""
tools/firewall.py — `awg-bot firewall …`: файервол хоста в одной точке.

  status                     что включено, что живёт в ядре, есть ли расхождения
  setup                      мастер: вайтлист SSH, прочие порты, проверка входа
                             (фильтр ставится на пробу), потом `confirm`
  confirm [--disable-ufw]    вход проверен: фильтр включён насовсем (и ufw
                             снят, если просили)
  apply                      пересобрать таблицу из conf (после правки руками)
  allow <ip|cidr|имя> …      добавить в вайтлист SSH и применить
  deny  <ip|cidr|имя> …      убрать из вайтлиста: при включённом фильтре —
                             проверкой входа, потом `confirm`
  off                        снять фильтр, enabled: false (SSH откроется всем)
  rollback                   откатить идущую проверку входа сейчас

Проверка входа — страховка от самозапирания. `setup` и `deny` не включают
фильтр и не пишут новый список в настройки сразу: таблица с ними ставится на
пробу — только в ядро и только на срок (срок держит служба хоста). Вход новым
подключением прошёл — `confirm` записывает настройки, и таблица становится
принятой. Не прошёл или `confirm` не прозвучал — по сроку возвращается прежнее,
в настройках ничего не менялось, так что сверка не вернёт фильтр следующим
тактом. Пока проверка идёт, в чате администратора висит её сообщение с
кнопками «Подтвердить», «Откатить сейчас» и «Скрыть»: кнопки делают то же, что
`confirm` и `rollback`, кто первым подтвердил или откатил — того итог. Любой
исход приходит новым сообщением со звуком (итог по сроку — сразу к сроку), а
сообщение о начале проверки при этом убирается.
"""
from __future__ import annotations

import contextlib
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Iterator

from awgbot.common import config, settings
from awgbot.domain import fwtrial
from awgbot.domain.notices import firewall as notes
from awgbot.infra import nftguard
from tools import firewall_trial
from tools.firewall_trial import outcome_to_chat as _outcome_to_chat, who as _who   # noqa: F401 — имена модуля

ROOT = Path(__file__).resolve().parents[1]
RECENT = 3600            # с: `confirm` в этот срок после конца неподтверждённой проверки — о ней, а не «просто так»


@contextlib.contextmanager
def _db() -> Iterator[Any]:
    """База бота или None, если её ещё нет (до первого старта)."""
    from awgbot.infra.db import Database
    if not Path(config.DB_PATH).exists():
        yield None
        return
    db = Database(config.DB_PATH)
    try:
        yield db
    finally:
        db.close()


def _db_facts() -> tuple[list[str], list[str]]:
    """(адреса устройств админа, линки слотов с VPN-транзитом) — из БД бота.
    БД нет или не читается — оба пусты: set админа пуст до старта бота, а
    форвардинг между линками закрыт (бот откроет его своей сверкой)."""
    try:
        with _db() as db:
            if db is None:
                return [], []
            from awgbot.domain.services.gateway_link.peernets import transit_slots
            links = [g.link_if for g in transit_slots(db.gateways())]
            return db.admin_device_addresses(config.ADMIN_ID), links
    except Exception as e:                            # noqa: BLE001
        print(f"[!] БД бота не прочитана ({e}) — список устройств админа пуст и транзит между "
              "линками закрыт до старта бота")
        return [], []


def _spec(allow: list[str] | None = None, filter: bool | None = None):
    """Спецификация по настройкам; `allow` и `filter` — то, что только пробуют."""
    admin, links = _db_facts()
    return nftguard.build_spec(admin, transit_links=links, ssh_allow=allow, filter=filter)


def _parse_entries(raw: str) -> list[str]:
    out: list[str] = []
    for tok in raw.replace(",", " ").split():
        kind, val = nftguard.classify(tok)           # ValueError → наружу
        if val not in out:
            out.append(val)
    return out


def _tty_input(prompt: str) -> str:
    """Ответ — из терминала, а не из stdin: установщик зовёт этот модуль из
    трубы (`curl … | sudo bash`), где stdin занят текстом скрипта. Обычный
    input() ловил там EOF, молча возвращал «нет», и «поставить nftables?»
    отвечало отказом за человека, сказавшего «да»."""
    try:
        with open("/dev/tty", "r+", encoding="utf-8") as tty:
            tty.write(prompt)
            tty.flush()
            return tty.readline().rstrip("\n")
    except OSError:
        return input(prompt)


def _ask(prompt: str, default: str = "") -> str:
    try:
        v = _tty_input(f"{prompt}{f' [{default}]' if default else ''}: ").strip()
    except EOFError:
        v = ""
    return v or default


def _yes(prompt: str) -> bool:
    return _ask(f"{prompt} [y/N]").lower() == "y"


def _print_spec(spec: nftguard.GuardSpec) -> None:
    print("  SSH из туннеля   : только устройствам админа")
    print(f"  порт SSH         : {spec.ssh_port}")
    print(f"  вайтлист v4      : {', '.join(spec.ssh_allow4) or '—'}")
    print(f"  вайтлист v6      : {', '.join(spec.ssh_allow6) or '—'}")
    if spec.unresolved:
        print(f"  НЕ резолвятся    : {', '.join(spec.unresolved)}")
    print(f"  SSH открыт всем  : {'ДА' if spec.ssh_open else 'нет'}")
    print(f"  подсети туннеля  : {', '.join(spec.tunnel_nets4) or '—'}")
    print(f"  устройства админа: {', '.join(spec.tunnel_admin4) or '—'}")
    print(f"  порты awg (udp)  : {', '.join(map(str, spec.udp_ports)) or 'НЕ НАЙДЕНЫ'}")
    print(f"  прочие tcp/udp   : {spec.open_tcp or '—'} / {spec.open_udp or '—'}")


def _flag(args: list[str], name: str) -> str | None:
    """Значение флага `--name X` или None. Пустая строка — флаг без значения."""
    for i, a in enumerate(args):
        if a == name:
            return args[i + 1] if i + 1 < len(args) else ""
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
    return None


def _fw_cb(key: str, val: str = "") -> str:
    """callback_data кнопки раздела «🛡 SSH-доступ» — той же формы, что рисует бот."""
    from awgbot.bot.callbacks import SetCB
    return SetCB(sec="fw", act="do", key=key, val=val).pack()


def _hide_cb() -> str:
    from awgbot.bot.callbacks import HideCB
    return HideCB().pack()


def _ready() -> bool:
    """База бота и принятая таблица на месте — проверку входа можно начинать."""
    return firewall_trial.ready(_place)


def _place() -> bool:
    """Таблица по текущим настройкам — принятая (ставит модуль файервола)."""
    admin, links = _db_facts()
    with _db() as db:
        return fwtrial.place(db, admin, links)


def _try(allow: list[str], seconds: int = fwtrial.SECONDS) -> int:
    """Начать проверку входа: таблица с фильтром и вайтлистом `allow` — на пробу.
    Настройки не меняются до `confirm`."""
    if not _ready():
        return 1
    admin, links = _db_facts()
    with _db() as db:
        if db is None:
            print("[ОШИБКА] базы бота ещё нет — запусти службу (systemctl start awg-bot) и повтори")
            return 1
        ended = fwtrial.poll(db)
        if ended is not None:
            # прошлая проверка кончилась, а такт о ней ещё не сказал: её итог — в чат до новой,
            # иначе её сообщение с кнопкой отката осталось бы висеть рядом с новым
            _outcome_to_chat(*ended)
        try:
            rec = fwtrial.start(db, allow, seconds, admin, links, by=_who())
        except fwtrial.TrialBusy:
            print("[ОШИБКА] проверка входа уже идёт: awg-bot firewall confirm — подтвердить, "
                  "awg-bot firewall rollback — откатить")
            return 1
        # Сообщение в чат — сразу и само: правила могли отрезать именно этот SSH,
        # а Telegram от него не зависит — оттуда пробу можно откатить, не дожидаясь срока.
        from awgbot.infra import tgsend
        msg = tgsend.post(notes.trial_started(rec), [(notes.CONFIRM_BUTTON, _fw_cb("confirm", str(rec["id"]))),
                                                     (notes.ROLLBACK_BUTTON, _fw_cb("rollback", str(rec["id"]))),
                                                     (notes.HIDE_BUTTON, _hide_cb())])
        fwtrial.attach(db, rec, msg)
    print(f"\n⏱ Проверка входа: {notes.span(seconds)}. Проверь вход НОВЫМ подключением.")
    print(f"   Проходит — подтверди:  {notes.CONFIRM_COMMAND}")
    print("   Откатить сейчас:      awg-bot firewall rollback")
    if msg:
        print("   То же — кнопками под сообщением в чате бота.")
    if not msg:
        print("   (сообщение в чат не ушло — бот ещё не отвечает?)")
    print("Не подтвердишь — по сроку вернётся прежнее; в настройках до подтверждения ничего не меняется.")
    return 0


def _apply() -> None:
    """Таблица по текущим настройкам — принятая."""
    _place()
    print(f"✓ таблица {nftguard.TABLE} применена, файл {nftguard.RULES_FILE}")


# ── команды ──────────────────────────────────────────────────────────────────

def cmd_status(_args) -> int:
    admin, links = _db_facts()
    st = nftguard.status(admin, transit_links=links)
    print(f"firewall.enabled : {'да' if st['enabled'] else 'НЕТ (фильтр выключен, таблица держит только NAT)'}")
    print(f"таблица в ядре   : {'есть' if st['present'] else 'НЕТ'}")
    print(f"файл = желаемому : {'да' if st['file'] else 'НЕТ (apply пересоберёт)'}")
    if st["present"] and not st["trial"]:
        want = set(st["spec"].tunnel_admin4) if st["enabled"] else set()
        live = st["live_admin"] or set()
        mark = "совпадает" if want == live else f"РАСХОЖДЕНИЕ (ядро: {', '.join(sorted(live)) or '—'})"
        print(f"set устройств    : {mark}")
    left = int(st["trial"])
    print(f"проверка входа   : {f'ИДЁТ, осталось {left} с — нужен confirm' if left else 'нет'}")
    print(f"ufw              : {'АКТИВЕН (второй владелец правил)' if st['ufw'] else 'выключен/нет'}")
    print("желаемое:")
    _print_spec(st["spec"])
    return 0


def _ensure_nft() -> bool:
    """На чистом хосте nftables может не быть — предложить поставить, как
    делал прежний harden_firewall.sh. Без nft мастеру делать нечего."""
    import shutil
    if shutil.which("nft"):
        return True
    print("nft (пакет nftables) не найден — без него файервол не собрать.")
    if not shutil.which("apt-get") or not _yes("Установить nftables через apt сейчас?"):
        print("поставьте вручную: apt install nftables — и повторите setup")
        return False
    rc = subprocess.run(["apt-get", "install", "-y", "nftables"]).returncode
    if rc != 0 or not shutil.which("nft"):
        print("[ОШИБКА] nftables так и не появился")
        return False
    return True


def cmd_setup(_args) -> int:
    """Мастер. Неинтерактивный вызов из установщика — `--allow "<список>" --yes`
    (пустой список означает осознанно открытый SSH), `--rollback-seconds N`
    задаёт время на проверку входа: при установке человек ещё занят и трёх
    минут ему мало."""
    args = list(_args or [])
    allow_flag = _flag(args, "--allow")
    assume_yes = "--yes" in args
    try:
        rb_seconds = int(_flag(args, "--rollback-seconds") or fwtrial.SECONDS)
    except ValueError:
        print("[ОШИБКА] --rollback-seconds: число секунд"); return 1
    print("═══ Файервол хоста: единственная точка — таблица awg_bot_guard ═══\n")
    if not _ensure_nft():
        return 1
    if allow_flag is not None:
        try:
            allow = _parse_entries(allow_flag)
        except ValueError as e:
            print(f"[ОШИБКА] {e}"); return 1
        spec = _spec(allow, True)
        _print_spec(spec)
        if spec.unresolved:
            print(f"[!] не резолвятся: {', '.join(spec.unresolved)} — в таблицу не попадут")
        if not assume_yes and not _yes("Поставить на проверку входа?"):
            return 1
        return _try(allow, rb_seconds)
    cur = settings.get("app.firewall.ssh_allow", []) or []
    print("ВАШИ адреса для SSH (IP, CIDR или имя DynDNS; через запятую/пробел).")
    print("Из туннеля SSH открыт устройствам админа всегда — этот список про вход")
    print("СНАРУЖИ. Не сводите его к туннелю: упавший awg оставит без входа.")
    print(f"Сейчас: {', '.join(cur) or '— (SSH открыт всем)'}")
    raw = _ask("Вайтлист (Enter — оставить; '-' — очистить)")
    if raw == "-":
        allow: list[str] = []
    elif raw:
        try:
            allow = _parse_entries(raw)
        except ValueError as e:
            print(f"[ОШИБКА] {e}")
            return 1
    else:
        allow = list(cur)
    if not allow and not _yes("Вайтлист пуст: SSH останется ОТКРЫТ ДЛЯ ВСЕХ (только ключи). Так и оставить?"):
        return 1

    def ports(key: str) -> list[int]:
        curp = settings.get(key, []) or []
        raw = _ask(f"{key.split('.')[-1]} — прочие порты хоста (Enter — {curp or '—'}; '-' — очистить)")
        if raw == "-":
            return []
        if not raw:
            return [int(p) for p in curp]
        try:
            return [int(p) for p in raw.replace(",", " ").split()]
        except ValueError:
            print("[ОШИБКА] порты — числа"); raise
    try:
        open_tcp = ports("app.firewall.open_tcp")
        open_udp = ports("app.firewall.open_udp")
    except ValueError:
        return 1

    # прочие порты — в настройки сразу: запереть вход они не могут. Вайтлист и
    # «фильтр включён» — только после подтверждения входа.
    settings.set_value("app.firewall.open_tcp", open_tcp)
    settings.set_value("app.firewall.open_udp", open_udp)

    spec = _spec(allow, True)
    print("\nБудет поставлено на проверку входа:")
    _print_spec(spec)
    print("\n" + nftguard.render(spec))
    if spec.unresolved:
        print(f"[!] не резолвятся: {', '.join(spec.unresolved)} — в таблицу не попадут")
    if not spec.udp_ports:
        print("[!] ListenPort не найден ни в одном conf — входящий порт AWG НЕ будет открыт — пользователи не подключатся")
        if not _yes("Продолжить?"):
            return 1
    if nftguard.ufw_active():
        print("[i] ufw активен: до `confirm --disable-ufw` он остаётся вторым слоем;")
        print("    пакет должен пройти оба — это временно и безопасно.")
    if not _yes("Поставить на проверку входа?"):
        return 1
    return _try(allow)


def cmd_confirm(args) -> int:
    admin, links = _db_facts()
    with _db() as db:
        outcome, rec = fwtrial.confirm(db, admin, links) if db is not None else (fwtrial.NONE, None)
        done = fwtrial.last(db) if db is not None and outcome == fwtrial.NONE else None
    if outcome == fwtrial.CONFIRMED:
        print("✓ вход подтверждён: настройки записаны, фильтр включён насовсем")
    elif outcome == fwtrial.NONE:
        print("проверки входа нет — подтверждать нечего")
        if done is not None and done.get("outcome") != fwtrial.CONFIRMED \
                and time.time() - float(done.get("until") or 0) < RECENT:
            # проверка кончилась только что (срок, другое действие, откат) — человек подтверждает её
            print("[!] последняя проверка входа не подтверждена — изменения НЕ применены (итог — в чате). "
                  "Повтори команду заново")
            return 1
        if not nftguard.enabled():
            print("[!] фильтр не включён. Включить: awg-bot firewall setup")
            return 1
    elif outcome == fwtrial.EXPIRED:
        print("[!] срок проверки входа вышел — изменения НЕ применены, возвращено прежнее. Повтори команду заново")
    else:
        print("[!] проверку входа прервало другое действие (сменилась таблица файервола или список адресов) — "
              "изменения НЕ применены. Повтори команду заново")
    _outcome_to_chat(outcome, rec)
    if outcome not in (fwtrial.CONFIRMED, fwtrial.NONE):
        return 1
    if nftguard.ufw_active():
        if "--disable-ufw" in args or _yes("ufw активен — выключить (таблица awg_bot_guard уже держит всё)?"):
            rc = subprocess.run(["ufw", "disable"], capture_output=True)
            print("✓ ufw выключен" if rc.returncode == 0 else
                  f"[!] ufw disable: {rc.stderr.decode(errors='replace').strip()}")
        else:
            print("[i] ufw оставлен — два владельца правил; выключить позже: ufw disable")
    return cmd_status(args)


def cmd_apply(_args) -> int:
    if not nftguard.enabled():
        print("firewall.enabled=false — сначала `awg-bot firewall setup`")
        return 1
    _apply()
    return 0


def _edited_allow(add: list[str], remove: list[str]) -> list[str]:
    cur = list(settings.get("app.firewall.ssh_allow", []) or [])
    for v in add:
        if v not in cur:
            cur.append(v)
    return [v for v in cur if v not in remove]


def cmd_allow(args) -> int:
    try:
        entries = _parse_entries(" ".join(args))
    except ValueError as e:
        print(f"[ОШИБКА] {e}"); return 1
    if not entries:
        print("укажите адреса"); return 1
    cur = _edited_allow(entries, [])
    settings.set_value("app.firewall.ssh_allow", cur)
    print(f"вайтлист: {', '.join(cur)}")
    if nftguard.enabled():
        _apply()                             # добавление запереть не может — без проверки входа
    else:
        print("firewall.enabled=false — записано в conf, применится после `setup`")
    return 0


def cmd_deny(args) -> int:
    try:
        entries = _parse_entries(" ".join(args))
    except ValueError as e:
        print(f"[ОШИБКА] {e}"); return 1
    if not entries:
        print("укажите адреса"); return 1
    was = list(settings.get("app.firewall.ssh_allow", []) or [])
    absent = [v for v in entries if v not in was]
    if absent:
        print(f"нет в вайтлисте: {', '.join(absent)}")
    cur = _edited_allow([], entries)
    if cur == was:
        return 1                             # убирать нечего — проверку входа не начинаем
    if not cur and nftguard.enabled():
        # как и в чате: без адресов включённый фильтр открывает вход всем — это не «убрать адрес»
        print("[ОШИБКА] это последний адрес: без адресов фильтр открывает вход со всех адресов. "
              "Выключить фильтр целиком — awg-bot firewall off")
        return 1
    print(f"вайтлист: {', '.join(cur) or '— (SSH открыт всем)'}")
    if nftguard.enabled():
        return _try(cur)                     # удаление может запереть — проверкой входа; в настройки — после confirm
    settings.set_value("app.firewall.ssh_allow", cur)
    return 0


def cmd_off(_args) -> int:
    with _db() as db:
        ended = fwtrial.cancel(db, by=_who()) if db is not None else None
    if ended is not None:                            # шла проверка входа — она снята вместе с фильтром
        firewall_trial.off_to_chat(ended[1])
        print("проверка входа снята")
    links = _db_facts()[1]
    with _db() as db:
        done = fwtrial.remove(db, links)
    for line in done:
        print(f"  {line}")
    settings.set_value("app.firewall.enabled", False)
    print("firewall.enabled: false — вход открыт со всех адресов (доступ не потерян).")
    print("Старые слои (ufw и т.п.) не возвращаются сами.")
    return 0


def cmd_rollback(_args) -> int:
    with _db() as db:
        outcome, rec = fwtrial.rollback(db, by=_who()) if db is not None else (fwtrial.NONE, None)
    if fwtrial.announced(rec):
        print("проверки входа нет — откатывать нечего")
        return 0
    if outcome == fwtrial.ROLLED:
        print("ОТКАТ: проверка входа снята, возвращено прежнее; в настройках ничего не менялось")
    elif outcome == fwtrial.EXPIRED:
        print("срок проверки входа уже вышел — прежнее возвращено и без отката")
    else:
        print("проверку входа уже прервала другая смена таблицы файервола — откатывать нечего")
    _outcome_to_chat(outcome, rec)                   # итог ещё не сообщался: проверка кончилась этим вызовом
    return 0


COMMANDS = {
    "status": cmd_status, "setup": cmd_setup, "confirm": cmd_confirm,
    "apply": cmd_apply, "allow": cmd_allow, "deny": cmd_deny,
    "off": cmd_off, "rollback": cmd_rollback,
}


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if config.ROLE == "gateway":
        from tools import firewall_gw
        if not argv or argv[0] not in firewall_gw.GW_COMMANDS:
            print(firewall_gw.GW_DOC.strip())
            return 2
        try:
            return firewall_gw.GW_COMMANDS[argv[0]](argv[1:])
        except Exception as e:                        # noqa: BLE001
            print(f"[ОШИБКА] {e}")
            return 1
    if not argv or argv[0] not in COMMANDS:
        print(__doc__.strip())
        return 2
    settings.init(config.CONF_DIR)
    try:
        return COMMANDS[argv[0]](argv[1:])
    except nftguard.GuardError as e:
        print(f"[ОШИБКА] {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
