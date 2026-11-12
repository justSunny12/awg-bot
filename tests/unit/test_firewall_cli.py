"""
CLI файервола: неинтерактивный мастер, которым установщик включает фильтр,
проверка входа (проба таблицы со сроком) и сообщения о ней в чат.

Раньше всё это проверялось чтением исходника — то есть переживало бы любую
поломку поведения. А путь ровно один и исполняется ровно один раз, на чужом
хосте, в момент, когда человек решает ограничить себе SSH.
"""
from __future__ import annotations

import pytest

from awgbot.infra import nftguard
from tools import firewall as fw


class _Core:
    """Таблица файервола со слов core (фасад `nftguard`): идущая проба и её
    срок, постановки принятой таблицы. Принятая при идущей пробе снимает
    пробу — как в core."""

    def __init__(self):
        self.left = 0                 # секунд до конца пробы; 0 — пробы нет
        self.tries: list = []         # (спецификация, срок)
        self.applied: list = []       # спецификации принятой таблицы
        self.ends = 0                 # снятий пробы командой
        self.removed = 0
        self.has_accepted = True      # принятая таблица у core есть (бот уже ставил её)

    def accepted(self):
        return self.has_accepted

    def try_apply(self, spec, seconds):
        self.tries.append((spec, seconds))
        if not self.left:
            self.left = int(seconds)

    def try_left(self):
        return self.left

    def try_end(self):
        self.ends += 1
        had, self.left = bool(self.left), 0
        return had

    def apply(self, spec):
        self.applied.append(spec)
        self.left = 0
        self.has_accepted = True
        return True

    def remove(self, transit_links=()):
        self.removed += 1
        self.left = 0
        return ["фильтр снят, выход пользователей в интернет (NAT) оставлен"]


class _Chat:
    """Bot API со слов `tgsend`: что ушло в чат и что убрано."""

    def __init__(self):
        self.posts: list = []         # (текст, кнопки) — сообщение о начале проверки
        self.sends: list = []         # (текст, кнопки) — итоги
        self.retired: list = []       # номера убранных сообщений
        self.order: list = []         # (вид, порядковый номер вида) — общий порядок
        self.next_id = 555

    def post(self, text, buttons=None, chat_id=None):
        self.posts.append((text, list(buttons or [])))
        self.order.append(("post", len(self.posts)))
        return self.next_id

    def send(self, text, buttons=None, chat_id=None):
        self.sends.append((text, list(buttons or [])))
        self.order.append(("send", len(self.sends)))
        return True

    def retire(self, message_id, chat_id=None):
        self.retired.append(int(message_id))
        return True


@pytest.fixture()
def cli(monkeypatch, tmp_path):
    """Настройки — в памяти, база бота — настоящая во временном каталоге, core и
    Telegram — подставные. Возвращает пространство: store, core, chat, db_path."""
    import types
    from awgbot.common import config, settings
    from awgbot.infra import tgsend
    from awgbot.infra.db import Database
    store = {"app.firewall.enabled": False, "app.firewall.ssh_allow": [],
             "app.firewall.open_tcp": [], "app.firewall.open_udp": []}
    monkeypatch.setattr(settings, "get", lambda k, d=None: store.get(k, d))
    monkeypatch.setattr(settings, "get_int", lambda k, d=0: int(store.get(k, d)))
    monkeypatch.setattr(settings, "get_bool", lambda k, d=False: bool(store.get(k, d)))
    monkeypatch.setattr(settings, "set_value", lambda k, v: store.__setitem__(k, v) or [k])
    monkeypatch.setattr(fw, "_db_facts", lambda: (["10.8.1.2"], []))
    monkeypatch.setattr(fw, "_ensure_nft", lambda: True)

    def build_spec(admin_ips, channel_extra=(), transit_links=(), *, ssh_allow=None, filter=None):
        allow = list(ssh_allow if ssh_allow is not None else store["app.firewall.ssh_allow"])
        return nftguard.GuardSpec(ssh_port=22, ssh_allow4=allow, tunnel_admin4=list(admin_ips),
                                  filter=bool(store["app.firewall.enabled"]) if filter is None else bool(filter))
    monkeypatch.setattr(nftguard, "build_spec", build_spec)
    monkeypatch.setattr(nftguard, "enabled", lambda: bool(store["app.firewall.enabled"]))
    monkeypatch.setattr(nftguard, "render", lambda spec: "TABLE")
    monkeypatch.setattr(nftguard, "ufw_active", lambda: False)
    monkeypatch.setattr(nftguard, "wan_ifaces", lambda: [])
    monkeypatch.setattr(nftguard, "_resolve", lambda name: ["192.0.2.250"])
    core = _Core()
    _port(monkeypatch, core)
    monkeypatch.setattr(nftguard, "status", lambda admin, transit_links=(): {
        "enabled": bool(store["app.firewall.enabled"]), "present": True, "file": True,
        "live_admin": set(admin), "live_allow4": set(), "trial": core.left, "ufw": False, "firewalld": False,
        "spec": build_spec(admin)})
    chat = _Chat()
    for name in ("post", "send", "retire"):
        monkeypatch.setattr(tgsend, name, getattr(chat, name))
    db_path = tmp_path / "bot.db"
    db = Database(str(db_path))
    db.init_schema()
    db.close()
    monkeypatch.setattr(config, "DB_PATH", str(db_path))
    monkeypatch.setenv("SUDO_USER", "admin")
    # ожидание базы и таблицы перед проверкой — без настоящих секунд: часы идут скачками
    import itertools
    from tools import firewall_trial
    ticks = itertools.count(0, 5)
    monkeypatch.setattr(firewall_trial, "time", types.SimpleNamespace(monotonic=lambda: float(next(ticks)),
                                                                      sleep=lambda s: None))
    monkeypatch.setattr(fw, "_tty_input", lambda p: pytest.fail(f"спросили в неинтерактиве: {p}"))
    return types.SimpleNamespace(store=store, core=core, chat=chat, db_path=db_path)


def _port(monkeypatch, core):
    """Порт службы хоста модуля файервола — над подставной таблицей `core`:
    постановка без фильтра поверх принятой — снятие фильтра."""
    import types
    from awgbot.core.fw.model import HostPut, HostState
    from awgbot.domain.services import agentports_firewall

    def view(spec):
        # список входа таблицы так, как его записали: имя — именем, а не адресом, в который оно разрешилось
        named = {net for note in spec.ssh_notes for net in note.nets}
        allow = [a for a in spec.ssh_allow4 if a not in named] + [note.name for note in spec.ssh_notes]
        return types.SimpleNamespace(filter=bool(spec.filter), ssh_allow4=allow)

    def host_put(self, spec):
        had = core.left > 0
        if not spec.filter and core.has_accepted:
            core.remove()
        else:
            core.apply(view(spec))
        return HostPut(changed=True, try_ended=had)
    monkeypatch.setattr(agentports_firewall._Core, "host_put", host_put)
    monkeypatch.setattr(agentports_firewall._Core, "host_try", lambda self, spec, s: core.try_apply(view(spec), s))
    monkeypatch.setattr(agentports_firewall._Core, "host_try_end", lambda self: core.try_end())
    monkeypatch.setattr(agentports_firewall._Core, "host_state", lambda self: HostState(
        table=True, accepted=core.accepted(), in_file=True, nat=True, try_left=core.try_left()))


def _trial(cli):
    """Запись идущей проверки входа в базе бота."""
    from awgbot.domain import fwtrial
    from awgbot.infra.db import Database
    db = Database(str(cli.db_path))
    try:
        return fwtrial.current(db)
    finally:
        db.close()


def _last(cli):
    """Запись последней закончившейся проверки входа."""
    from awgbot.domain import fwtrial
    from awgbot.infra.db import Database
    db = Database(str(cli.db_path))
    try:
        return fwtrial.last(db)
    finally:
        db.close()


def _expire(cli, *, past: bool):
    """Проверка кончилась без нас: в core её нет; `past` — и срок записи вышел."""
    import json
    import time
    from awgbot.domain import fwtrial
    from awgbot.infra.db import Database
    cli.core.left = 0
    db = Database(str(cli.db_path))
    try:
        rec = fwtrial.current(db)
        rec["until"] = time.time() + (-60 if past else 120)
        db.set_state(fwtrial.KEY, json.dumps(rec))
    finally:
        db.close()


def test_setup_with_allow_and_yes_asks_nothing_and_changes_no_settings(cli):
    """Установщик зовёт мастер из трубы: любой вопрос там уходит в никуда. Фильтр
    ставится на ПРОБУ: настройки не меняются до `confirm` — иначе сверка бота
    вернула бы непроверенный фильтр следующим тактом, даже после отката."""
    assert fw.cmd_setup(["--allow", "203.0.113.7, home.example.org", "--yes"]) == 0
    assert cli.store["app.firewall.enabled"] is False and cli.store["app.firewall.ssh_allow"] == [], \
        "проверка входа записала настройки до подтверждения"
    assert cli.core.applied == [], "принятая таблица не тронута"
    (spec, seconds), = cli.core.tries
    # CLI нормализует записи так же, как таблица: адрес → /32, имя как есть
    assert spec.filter is True and spec.ssh_allow4 == ["203.0.113.7/32", "home.example.org"]
    assert seconds == fw.fwtrial.SECONDS
    rec = _trial(cli)
    assert rec["allow"] == ["203.0.113.7/32", "home.example.org"] and rec["was"] is None
    assert rec["msg"] == cli.chat.next_id, "номер сообщения о проверке не запомнен — итог его не уберёт"


def test_the_check_message_says_what_changes_and_who_started_it(cli):
    """Администратор, увидевший сообщение в чате, должен понять, его ли это
    действие, не открывая терминал: канал, пользователь, что именно меняется и
    сколько ждать. Под сообщением — подтверждение и откат с номером этой
    проверки и «Скрыть»: подтверждение первым — это то, ради чего проверка."""
    from awgbot.bot.callbacks import HideCB, SetCB
    assert fw.cmd_setup(["--allow", "203.0.113.7 198.51.100.0/24", "--yes"]) == 0
    (text, buttons), = cli.chat.posts
    head = text.splitlines()[0]
    assert head.startswith("<b>") and "(SSH, user: admin)" in head, head
    assert "Доступ ограничен адресами:\n<code>203.0.113.7/32</code>\n<code>198.51.100.0/24</code>" in text, \
        "адреса — по одному на строку, моноширинным"
    assert "3 минуты" in text, "срок — в минутах"
    assert buttons == [("✅ Подтвердить", SetCB(sec="fw", act="do", key="confirm", val="1").pack()),
                       ("↩️ Откатить сейчас", SetCB(sec="fw", act="do", key="rollback", val="1").pack()),
                       ("Скрыть", HideCB().pack())], buttons
    assert "Проверь вход новым подключением и подтверди изменения" in text, text


def test_the_buttons_of_the_second_check_carry_its_own_number(cli):
    """Кнопки второй проверки — с её номером: с номером первой «Подтвердить»
    второй ничего бы не подтвердил, а под сообщением висели бы кнопки к закрытой."""
    from awgbot.bot.callbacks import SetCB
    assert fw.cmd_setup(["--allow", "203.0.113.7", "--yes"]) == 0
    assert fw.cmd_rollback([]) == 0
    assert fw.cmd_setup(["--allow", "198.51.100.9", "--yes"]) == 0
    _text, buttons = cli.chat.posts[-1]
    assert [b[1] for b in buttons[:2]] == [SetCB(sec="fw", act="do", key="confirm", val="2").pack(),
                                           SetCB(sec="fw", act="do", key="rollback", val="2").pack()], buttons


def test_the_terminal_points_to_the_chat_buttons_only_when_the_message_went(cli, monkeypatch, capsys):
    """Подсказка «то же — кнопками в чате» верна, только если сообщение ушло;
    не ушло — терминал говорит об этом, а не отсылает к кнопкам, которых нет."""
    from awgbot.infra import tgsend
    assert fw.cmd_setup(["--allow", "203.0.113.7", "--yes"]) == 0
    out = capsys.readouterr().out
    assert "То же — кнопками под сообщением в чате бота." in out and "не ушло" not in out, out
    assert fw.cmd_rollback([]) == 0
    monkeypatch.setattr(tgsend, "post", lambda text, buttons=None, chat_id=None: 0)
    capsys.readouterr()
    assert fw.cmd_setup(["--allow", "203.0.113.7", "--yes"]) == 0
    out = capsys.readouterr().out
    assert "кнопками" not in out and "сообщение в чат не ушло" in out, out
    assert "awg-bot firewall confirm" in out and "awg-bot firewall rollback" in out, "команды терминала пропали"


def test_rollback_seconds_reaches_the_check(cli):
    """Во время установки человек ещё занят: три минуты на «проверь вход» мало,
    и перестань ключ доезжать — проверка кончится посреди процесса."""
    assert fw.cmd_setup(["--allow", "203.0.113.7", "--yes", "--rollback-seconds", "900"]) == 0
    assert cli.core.tries[0][1] == 900
    assert "15 минут" in cli.chat.posts[0][0]


def test_bad_rollback_seconds_is_refused(cli):
    assert fw.cmd_setup(["--allow", "203.0.113.7", "--yes", "--rollback-seconds", "мусор"]) == 1
    assert cli.core.tries == [] and cli.chat.posts == [] and _trial(cli) is None


def test_empty_allow_is_an_explicit_choice(cli):
    """Пустой список — осознанно открытый SSH (вход только по ключам), а не
    повод отказаться: иначе установка на хосте без статического адреса
    упиралась бы в тупик."""
    assert fw.cmd_setup(["--allow", "", "--yes"]) == 0
    assert cli.core.tries[0][0].ssh_allow4 == [] and _trial(cli)["allow"] == []
    assert "Доступ открыт со всех адресов" in cli.chat.posts[0][0]


def test_bad_address_leaves_the_firewall_off(cli):
    assert fw.cmd_setup(["--allow", "мусор", "--yes"]) == 1
    assert cli.store["app.firewall.enabled"] is False and cli.core.tries == [] and cli.chat.posts == []


def test_the_wizard_asks_and_puts_the_answer_on_a_check(cli, monkeypatch):
    """Мастер в терминале: адреса и порты — вопросами; прочие порты пишутся
    сразу (запереть вход они не могут), вайтлист и «фильтр включён» — только
    после подтверждения."""
    answers = iter(["203.0.113.7", "8443", "-", "y"])
    monkeypatch.setattr(fw, "_tty_input", lambda prompt: next(answers))
    monkeypatch.setattr(nftguard, "build_spec", lambda admin, channel_extra=(), transit_links=(), *, ssh_allow=None,
                        filter=None: nftguard.GuardSpec(ssh_port=22, ssh_allow4=list(ssh_allow or []),
                                                        udp_ports=[51820], filter=bool(filter)))
    assert fw.cmd_setup([]) == 0
    assert cli.store["app.firewall.open_tcp"] == [8443] and cli.store["app.firewall.open_udp"] == []
    assert cli.store["app.firewall.enabled"] is False and cli.store["app.firewall.ssh_allow"] == []
    assert cli.core.tries[0][0].ssh_allow4 == ["203.0.113.7/32"] and len(cli.chat.posts) == 1


def test_without_an_accepted_table_the_check_puts_it_first(cli):
    """Установщик зовёт мастер сразу после запуска службы: принятой таблицы у
    core может ещё не быть, а без неё пробе некуда возвращаться. Не дождавшись,
    CLI ставит принятую по текущим настройкам (без фильтра) и только потом пробу."""
    cli.core.has_accepted = False
    assert fw.cmd_setup(["--allow", "203.0.113.7", "--yes"]) == 0
    (accepted,) = cli.core.applied
    assert accepted.filter is False and accepted.ssh_allow4 == [], "принятая — по настройкам, без пробуемого"
    assert cli.core.tries and cli.core.left > 0, "проба поставлена после принятой"
    assert cli.store["app.firewall.enabled"] is False


def test_without_the_bot_database_no_check_starts(cli, capsys):
    """Базы ещё нет (бот ни разу не стартовал): записать проверку некуда —
    её исход никто бы не узнал, и confirm подтверждать было бы нечего."""
    cli.db_path.unlink()
    assert fw.cmd_setup(["--allow", "203.0.113.7", "--yes"]) == 1
    assert cli.core.tries == [] and cli.chat.posts == []
    assert "базы бота ещё нет" in capsys.readouterr().out


def test_a_finished_check_is_reported_before_the_next_one_starts(cli):
    """Прошлая проверка кончилась, а такт бота о ней ещё не сказал: её итог
    уходит в чат раньше сообщения о новой, а её сообщение с кнопкой отката
    убирается — иначе в чате две кнопки отката, одна из которых — к ничему."""
    fw.cmd_setup(["--allow", "203.0.113.7", "--yes"])
    _expire(cli, past=True)
    cli.chat.next_id = 556
    assert fw.cmd_setup(["--allow", "198.51.100.9", "--yes"]) == 0
    (text, _b), = cli.chat.sends
    assert "не получено подтверждение" in text and cli.chat.retired == [555]
    assert len(cli.chat.posts) == 2 and _trial(cli)["id"] == 2 and _trial(cli)["msg"] == 556
    events = cli.chat.order
    assert events.index(("send", 1)) < events.index(("post", 2)), "итог прошлой пришёл после новой проверки"


def test_a_second_check_while_one_runs_is_refused(cli, capsys):
    """Вторая проверка рядом с идущей перепутала бы, что подтверждают и к чему
    возвращаются."""
    assert fw.cmd_setup(["--allow", "203.0.113.7", "--yes"]) == 0
    assert fw.cmd_setup(["--allow", "198.51.100.9", "--yes"]) == 1
    assert len(cli.core.tries) == 1 and len(cli.chat.posts) == 1
    assert _trial(cli)["allow"] == ["203.0.113.7/32"], "идущая проверка подменена второй"
    assert "уже идёт" in capsys.readouterr().out


def test_confirm_while_the_check_runs_writes_the_settings_and_replaces_the_message(cli):
    """Подтверждение — единственный путь, которым фильтр попадает в настройки.
    Итог приходит НОВЫМ сообщением (правка беззвучна), сообщение о начале
    убирается — под ним не остаётся кнопки отката."""
    from awgbot.bot.callbacks import HideCB
    fw.cmd_setup(["--allow", "203.0.113.7", "--yes"])
    assert fw.cmd_confirm([]) == 0
    assert cli.store["app.firewall.enabled"] is True and cli.store["app.firewall.ssh_allow"] == ["203.0.113.7/32"]
    assert len(cli.core.applied) == 1 and cli.core.left == 0, "принятая таблица поставлена, проба кончилась"
    (text, buttons), = cli.chat.sends
    assert text.startswith("<b>Изменён ") and "(SSH, user: admin)" in text
    assert buttons == [("Скрыть", HideCB().pack())]
    assert cli.chat.retired == [cli.chat.next_id]
    assert _trial(cli) is None


@pytest.mark.parametrize("past, word", [(True, "не получено подтверждение"), (False, "прервано другим действием")],
                         ids=["expired", "cut"])
def test_confirm_after_the_check_ended_changes_nothing(cli, past, word, capsys):
    """Срок вышел (или пробу сняла другая постановка таблицы) — в ядре уже
    принятая без пробуемых правил: «вход работает» о них ничего не говорит, и
    подтверждать нечего. Настройки не тронуты, код возврата — отказ."""
    fw.cmd_setup(["--allow", "203.0.113.7", "--yes"])
    _expire(cli, past=past)
    assert fw.cmd_confirm([]) == 1
    assert cli.store["app.firewall.enabled"] is False and cli.store["app.firewall.ssh_allow"] == []
    assert cli.core.applied == []
    (text, _buttons), = cli.chat.sends
    assert "<b>не применены</b>" in text and word in text and "Возвращён доступ со всех адресов" in text
    assert cli.chat.retired == [cli.chat.next_id]
    assert "изменения НЕ применены" in capsys.readouterr().out


def test_confirm_without_a_check_and_without_the_filter_is_a_refusal(cli, capsys):
    """Проверки нет, а фильтр не включён (проверка кончилась раньше — срок,
    другое действие): «подтверждено» было бы неправдой — код отказа."""
    assert fw.cmd_confirm([]) == 1
    assert cli.chat.sends == [] and cli.chat.retired == [] and cli.core.applied == []
    out = capsys.readouterr().out
    assert "подтверждать нечего" in out and "фильтр не включён" in out


def test_confirm_without_a_check_with_the_filter_on_is_fine(cli, capsys):
    cli.store["app.firewall.enabled"] = True
    assert fw.cmd_confirm([]) == 0
    assert cli.chat.sends == [] and cli.core.applied == []
    assert "подтверждать нечего" in capsys.readouterr().out


def test_confirm_right_after_an_unconfirmed_check_is_a_refusal_even_with_the_filter_on(cli, capsys):
    """Проверка (сужение списка при включённом фильтре) только что кончилась
    без подтверждения — человек подтверждает именно её: «ок» был бы ложью,
    изменения не применены."""
    cli.store.update({"app.firewall.enabled": True, "app.firewall.ssh_allow": ["203.0.113.7/32", "198.51.100.9/32"]})
    fw.cmd_deny(["198.51.100.9"])
    fw.cmd_rollback([])
    capsys.readouterr()
    assert fw.cmd_confirm([]) == 1
    out = capsys.readouterr().out
    assert "последняя проверка входа не подтверждена" in out and "НЕ применены" in out
    assert "проверка входа   :" not in out, "после отказа не идёт к статусу"
    assert cli.store["app.firewall.ssh_allow"] == ["203.0.113.7/32", "198.51.100.9/32"]


def test_confirm_long_after_an_unconfirmed_check_is_as_before(cli, capsys):
    import json
    from awgbot.domain import fwtrial
    from awgbot.infra.db import Database
    cli.store["app.firewall.enabled"] = True
    db = Database(str(cli.db_path))
    try:
        db.set_state(fwtrial.LAST, json.dumps({"id": 1, "outcome": fwtrial.EXPIRED, "until": 1000.0}))
    finally:
        db.close()
    assert fw.cmd_confirm([]) == 0
    assert "проверка входа   : нет" in capsys.readouterr().out


def test_confirm_without_the_database_says_so(cli, capsys):
    cli.db_path.unlink()
    assert fw.cmd_confirm([]) == 1
    assert cli.chat.sends == [] and "подтверждать нечего" in capsys.readouterr().out


def test_rollback_now_ends_the_check_and_tells_the_admin(cli, capsys):
    """Молчаливый откат — худший исход: человек уверен, что фильтр включён."""
    fw.cmd_setup(["--allow", "203.0.113.7", "--yes"])
    assert fw.cmd_rollback([]) == 0
    assert cli.core.ends == 1 and cli.core.left == 0
    assert cli.store["app.firewall.enabled"] is False and cli.store["app.firewall.ssh_allow"] == []
    (text, _b), = cli.chat.sends
    assert text == ("Изменения в списке адресов, которым разрешён SSH-доступ к серверу, <b>не применены</b> — "
                    "отмена из SSH\n\nВозвращён доступ со всех адресов"), text
    assert _last(cli)["ended_by"] == {"channel": "ssh", "user": "admin"}
    assert cli.chat.retired == [cli.chat.next_id]
    assert "ОТКАТ" in capsys.readouterr().out


def test_rollback_without_a_check_touches_nothing(cli, capsys):
    assert fw.cmd_rollback([]) == 0
    assert cli.core.ends == 0 and cli.chat.sends == []
    assert "откатывать нечего" in capsys.readouterr().out


def test_rollback_after_confirm_says_nothing_to_the_chat(cli, capsys):
    """Итог подтверждённой проверки уже в чате — второй о ней же был бы ложной тревогой."""
    fw.cmd_setup(["--allow", "203.0.113.7", "--yes"])
    fw.cmd_confirm([])
    sent = len(cli.chat.sends)
    assert fw.cmd_rollback([]) == 0
    assert len(cli.chat.sends) == sent and cli.store["app.firewall.enabled"] is True
    assert "проверки входа нет" in capsys.readouterr().out


def test_rollback_after_the_term_tells_the_real_outcome_once(cli, capsys):
    """Срок вышел, а такт бота ещё не сказал: rollback сообщает настоящий исход
    (не «откатано») — ровно один раз."""
    fw.cmd_setup(["--allow", "203.0.113.7", "--yes"])
    _expire(cli, past=True)
    assert fw.cmd_rollback([]) == 0
    (text, _b), = cli.chat.sends
    assert "не получено подтверждение" in text and cli.chat.retired == [cli.chat.next_id]
    assert "срок проверки входа уже вышел" in capsys.readouterr().out
    assert fw.cmd_rollback([]) == 0
    assert len(cli.chat.sends) == 1, "итог той же проверки — второй раз"


def test_off_during_a_check_ends_it_and_removes_the_filter(cli):
    fw.cmd_setup(["--allow", "203.0.113.7", "--yes"])
    assert fw.cmd_off([]) == 0
    assert cli.core.ends == 1, "идущая проверка не снята"
    assert cli.core.removed == 1 and cli.store["app.firewall.enabled"] is False
    assert len(cli.chat.sends) == 1 and cli.chat.retired == [cli.chat.next_id], "сообщение проверки осталось в чате"
    assert cli.chat.sends[0][0] == ("Изменения в списке адресов, которым разрешён SSH-доступ к серверу, "
                                    "<b>не применены</b> — отмена из SSH\n\nВозвращён доступ со всех адресов")
    assert _last(cli)["ended_by"] == {"channel": "ssh", "user": "admin"}
    assert _trial(cli) is None


def test_off_without_a_check_only_removes_the_filter(cli):
    cli.store["app.firewall.enabled"] = True
    assert fw.cmd_off([]) == 0
    assert cli.core.removed == 1 and cli.core.ends == 0 and cli.chat.sends == []
    assert cli.store["app.firewall.enabled"] is False


def test_deny_with_the_filter_on_goes_through_a_check(cli):
    """Удаление адреса может запереть — значит, проверкой входа; список в
    настройках прежний до подтверждения."""
    cli.store["app.firewall.enabled"] = True
    cli.store["app.firewall.ssh_allow"] = ["203.0.113.7/32", "198.51.100.9/32"]
    assert fw.cmd_deny(["198.51.100.9"]) == 0
    assert cli.store["app.firewall.ssh_allow"] == ["203.0.113.7/32", "198.51.100.9/32"]
    assert cli.core.tries[0][0].ssh_allow4 == ["203.0.113.7/32"] and cli.core.applied == []
    text = cli.chat.posts[0][0]
    assert "Удалены адреса:\n<code>198.51.100.9/32</code>" in text and "Добавлены" not in text
    assert fw.cmd_confirm([]) == 0
    assert cli.store["app.firewall.ssh_allow"] == ["203.0.113.7/32"]


def test_deny_of_an_absent_address_starts_nothing(cli, capsys):
    cli.store["app.firewall.enabled"] = True
    cli.store["app.firewall.ssh_allow"] = ["203.0.113.7/32"]
    assert fw.cmd_deny(["198.51.100.9"]) == 1
    assert cli.core.tries == [] and cli.chat.posts == []
    assert "нет в вайтлисте: 198.51.100.9/32" in capsys.readouterr().out


def test_deny_of_the_last_address_with_the_filter_on_is_refused(cli, capsys):
    """Без адресов включённый фильтр открывает вход всем — это не «убрать адрес»."""
    cli.store["app.firewall.enabled"] = True
    cli.store["app.firewall.ssh_allow"] = ["203.0.113.7/32"]
    assert fw.cmd_deny(["203.0.113.7"]) == 1
    assert cli.core.tries == [] and cli.store["app.firewall.ssh_allow"] == ["203.0.113.7/32"]
    assert "последний адрес" in capsys.readouterr().out


def test_deny_with_the_filter_off_writes_at_once(cli):
    """Фильтр выключен — запереть нечем: список правится сразу, без проверки."""
    cli.store["app.firewall.ssh_allow"] = ["203.0.113.7/32", "198.51.100.9/32"]
    assert fw.cmd_deny(["198.51.100.9"]) == 0
    assert cli.store["app.firewall.ssh_allow"] == ["203.0.113.7/32"]
    assert cli.core.tries == [] and cli.chat.posts == []


def test_allow_writes_at_once_and_applies_without_a_check(cli):
    """Добавление запереть не может — проверка входа на нём была бы пугалкой."""
    cli.store["app.firewall.enabled"] = True
    cli.store["app.firewall.ssh_allow"] = ["203.0.113.7/32"]
    assert fw.cmd_allow(["198.51.100.9"]) == 0
    assert cli.store["app.firewall.ssh_allow"] == ["203.0.113.7/32", "198.51.100.9/32"]
    assert len(cli.core.applied) == 1 and cli.core.tries == [] and cli.chat.posts == []


def test_apply_puts_the_accepted_table_without_a_check(cli):
    assert fw.cmd_apply([]) == 1, "фильтр выключен — сначала setup"
    assert cli.core.applied == []
    cli.store["app.firewall.enabled"] = True
    assert fw.cmd_apply([]) == 0
    assert len(cli.core.applied) == 1 and cli.core.tries == []


def test_status_shows_the_running_check(cli, capsys):
    assert fw.cmd_status([]) == 0
    assert "проверка входа   : нет" in capsys.readouterr().out
    fw.cmd_setup(["--allow", "203.0.113.7", "--yes"])
    capsys.readouterr()
    assert fw.cmd_status([]) == 0
    out = capsys.readouterr().out
    assert f"проверка входа   : ИДЁТ, осталось {fw.fwtrial.SECONDS} с — нужен confirm" in out, out


def test_a_core_refusal_is_a_clean_error(cli, monkeypatch, capsys):
    """core не ответил или отказал — строка «[ОШИБКА] …» и код 1, а не трасса;
    проверки нет — нет и записи о ней, и сообщения в чате."""
    from awgbot.common import config, settings

    from awgbot.domain.services import agentports_firewall

    def refuse(self, spec, seconds):
        raise nftguard.GuardError("служба хоста не отвечает")
    monkeypatch.setattr(agentports_firewall._Core, "host_try", refuse)
    monkeypatch.setattr(config, "ROLE", "main")
    monkeypatch.setattr(settings, "init", lambda d: None)
    assert fw.main(["setup", "--allow", "203.0.113.7", "--yes"]) == 1
    assert "[ОШИБКА] служба хоста не отвечает" in capsys.readouterr().out
    assert _trial(cli) is None and cli.chat.posts == []


# ── awg-bot ssh … на шлюзе ───────────────────────────────────────────────────

def test_gw_ssh_cli_refuses_on_the_server_and_reports_the_owner(monkeypatch, capsys):
    from awgbot.common import config
    from awgbot.domain.gwssh import SshOwnerRefusal
    from awgbot.infra import sshd
    from tools import gwssh
    monkeypatch.setattr(config, "ROLE", "main")
    assert gwssh.main(["status"]) == 2
    assert "агента шлюза" in capsys.readouterr().out
    monkeypatch.setattr(config, "ROLE", "gateway")
    assert gwssh.main([]) == 2 and "port <N>" in capsys.readouterr().out

    class Svc:
        def ssh_port_change(self, port):
            raise SshOwnerRefusal(sshd.SshdOwner("omv", "OMV: Службы → SSH → «Порт»", 22), 22)

        def ssh_screen(self):
            return {"port": 22, "sshd_down": False, "ports": [22], "env_port": 22, "owner": "omv",
                    "owner_port": 22, "admin_ips": ["10.9.1.2"], "new_plumbing": True, "filter": True,
                    "allow": ["home2.dyn.example"], "resolved": ["198.51.100.4"], "unresolved": [],
                    "server": "203.0.113.10", "table_ports": {"tunnel_in": 22, "input": 22},
                    "omv_rules": 0, "ufw": False}
    monkeypatch.setattr(gwssh, "_svc", lambda: Svc())
    assert gwssh.main(["port", "2222"]) == 1
    out = capsys.readouterr().out
    assert "[ОТКАЗ]" in out and "Службы → SSH" in out
    assert gwssh.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "владелец конфига: OMV" in out and "фильтр включён" in out and "home2.dyn.example" in out
