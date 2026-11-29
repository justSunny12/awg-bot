# install/lib/release.sh — часть awg-bot.sh: архив последнего выпуска и его
# подпись для набора шлюза ($RELEASE_DIR: кладут первая установка и обновление,
# берёт tools/gwkit.py) и запуск проверки подписи кодом установленной поставки
# (release_verify_run и разбор его ответа — ими же пользуются ворота подписи
# обновления, update_signature_gate в update.sh).
#
# Не запускается сам: awg-bot.sh читает его при разборе вслед за rollback.sh —
# пути, утилиты и роль установки — оттуда.

RELEASE_DIR="$INSTALL_DIR/.release"              # awg-bot.tgz, awg-bot.tgz.sig, version — пара последнего выпуска

# ── подпись выпуска: модуль проверки установленной поставки ──────────────────
release_verify_run() {  # release_verify_run АРГУМЕНТЫ… — verify.py установленной поставки; stdout и stderr — одним текстом; пути — абсолютные
    ( cd "$INSTALL_DIR" && "$INSTALL_DIR/venv/bin/python" -I "$INSTALL_DIR/awgbot/core/verify.py" "$@" ) 2>&1
}
release_describe() {  # release_describe TGZ → SIG_VER, SIG_SHA (версия и sha256 архива, без проверки); отказ — die
    local out rc=0
    out="$(release_verify_run --describe "$1")" || rc=$?
    if [[ $rc -eq 0 && "$out" =~ ^([0-9][0-9.]*)\ ([0-9a-f]{64})$ ]]; then
        SIG_VER="${BASH_REMATCH[1]}"; SIG_SHA="${BASH_REMATCH[2]}"; return 0
    fi
    case "$out" in
        "подпись выпуска не "*) die "$out — код НЕ подменён, сервис не трогали" ;;
    esac
    die "подпись не проверить: модуль проверки установленной поставки не запустился — код НЕ подменён, сервис не трогали"
}
release_key_note() {  # release_key_note РОЛЬ → SIG_KEY (роль ключа словами); запасной — заметно
    SIG_KEY="основной"
    [[ "$1" == "spare" ]] || return 0
    SIG_KEY="запасной"
    # запасным подписывается только выпуск со сменой утраченного основного ключа
    warn "ВНИМАНИЕ: выпуск подписан ЗАПАСНЫМ ключом. Так подписывается только выпуск со сменой утраченного основного ключа — если о смене ключа не объявлялось, не продолжай (Ctrl+C) и разберись"
}

# ── архив последнего выпуска — для набора шлюза ──────────────────────────────
# Набор шлюза собирается только из архива выпуска: код установки — не архив выпуска (другой tar,
# другое время), подпись выпуска к нему не подходит. Поэтому архив, которым ставилась версия, и его
# подпись (если она была и принята) остаются в $RELEASE_DIR — их кладут и первая установка, и
# обновление; tools/gwkit.py берёт пару, когда версия архива — версия сервера. Прежняя пара заменяется.
release_keep() {  # конец второй половины обновления и первая установка; отказ сохранить — не помеха им
    local tgz="${AWG_UPDATE_TGZ:-}" sig="" new="$RELEASE_DIR.new"
    if is_gateway_role; then release_drop; return 0; fi        # наборы собирает сервер AWG
    if [[ -n "$tgz" && "${AWG_UPDATE_SIG:-0}" == "1" && -f "$tgz.sig" ]]; then sig="$tgz.sig"; fi
    if [[ -z "$tgz" || ! -f "$tgz" ]]; then
        release_drop                       # архива этой версии нет — пара прежней версии набору не годится
        return 0
    fi
    rm -rf "$new" 2>/dev/null || true
    if ( umask 077
         mkdir -p "$new" && chmod 700 "$new" && cp "$tgz" "$new/awg-bot.tgz" || exit 1
         if [[ -n "$sig" ]]; then cp "$sig" "$new/awg-bot.tgz.sig" || exit 1; fi
         printf '%s\n' "$(tree_version "$INSTALL_DIR")" > "$new/version" ) \
       && rm -rf "$RELEASE_DIR" && mv "$new" "$RELEASE_DIR"; then
        if [[ -n "$sig" ]]; then
            log "архив выпуска с подписью сохранён для набора шлюза: $RELEASE_DIR"
        else
            log "архив выпуска сохранён для набора шлюза без подписи: $RELEASE_DIR"
        fi
    else
        rm -rf "$new" 2>/dev/null || true
        warn "архив выпуска не сохранён в $RELEASE_DIR — набора шлюза не будет до следующего обновления"
    fi
    return 0
}

release_drop() {  # пара, из которой набор собирать нельзя, — прочь; не убралась — строкой, шаги после идут
    [[ -e "$RELEASE_DIR" ]] || return 0
    rm -rf "$RELEASE_DIR" 2>/dev/null || warn "прежний архив выпуска не убран из $RELEASE_DIR"
    return 0
}

release_first_keep() {  # release_first_keep TGZ — первая установка: архив поставки и его подпись, если её приняли ключи поставки
    # Подпись при первой установке ничто не проверяло (установщик ставит и без неё): здесь её сверяют
    # ключами уже разложенной поставки. Отвергнута или не проверилась — пары нет вовсе: архив без
    # подписи шлюз с установленным агентом не примет, а набор из него выглядел бы годным
    local tgz="${1:-}" sig=0 out rc=0
    if is_gateway_role; then release_drop; return 0; fi        # до сверки: на шлюзе пары нет и проверять нечего
    case "$tgz" in ""|/*) ;; *) tgz="$PWD/$tgz" ;; esac
    if [[ -n "$tgz" && -f "$tgz" && -f "$tgz.sig" ]]; then
        out="$(release_verify_run "$tgz" "$tgz.sig")" || rc=$?
        if [[ $rc -eq 0 && "$out" == "ok "* ]]; then
            sig=1
        else
            case "$out" in
                "подпись выпуска не принята: "*)
                    warn "подпись выпуска не принята (${out#подпись выпуска не принята: }) — набора шлюза не будет до следующего обновления" ;;
                "подпись выпуска не проверена: "*)
                    warn "подпись выпуска не проверена (${out#подпись выпуска не проверена: }) — набора шлюза не будет до следующего обновления" ;;
                *)  warn "подпись выпуска не проверить: модуль проверки поставки не запустился — набора шлюза не будет до следующего обновления" ;;
            esac
            release_drop
            return 0
        fi
    fi
    AWG_UPDATE_TGZ="$tgz" AWG_UPDATE_SIG="$sig" release_keep
}
