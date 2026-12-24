#!/bin/sh
LIM_DIR=/etc/lim
LIM_RUN=/run/lim
LIM_MAPPER_DIR=/dev/mapper
LIM_PASSFIFO=/lib/cryptsetup/passfifo
LIM_DONE_MARKER=/.done

lim_tang_retry_seconds() {
    sed -n -E 's/.*"retry_seconds"[[:space:]]*:[[:space:]]*([0-9]+).*/\1/p' "$1" | head -n 1
}

lim_tang_proxy() {
    [ -f "$1" ] || return 0
    sed -n -E 's/^ALL_PROXY=(socks5h:\/\/[^[:space:]]+)$/\1/p' "$1" | head -n 1
}

lim_tang_relay_address() {
    sed -n -E 's/.*"relay_address"[[:space:]]*:[[:space:]]*"([^"]*)".*/\1/p' "$1" | head -n 1
}

lim_tang_target_field() {
    cut -d ' ' -f "$1" "$LIM_DIR/tang-unlock-target"
}

lim_tang_device() {
    echo "/dev/disk/by-uuid/$(lim_tang_target_field 1)"
}

lim_tang_unlocked() {
    [ -e "$LIM_MAPPER_DIR/$(lim_tang_target_field 3)" ]
}

lim_tang_uptime() {
    cut -d . -f 1 /proc/uptime
}

lim_tang_retry() {
    lim_attempt=$1
    lim_done=$2
    lim_interval=$3
    until "$lim_done"; do
        lim_next=$(($(lim_tang_uptime) + lim_interval))
        "$lim_attempt" && return 0
        lim_pause=$((lim_next - $(lim_tang_uptime)))
        [ "$lim_pause" -ge 1 ] || lim_pause=1
        sleep "$lim_pause"
    done
    return 0
}

lim_tang_limited() {
    if command -v setsid > /dev/null; then
        setsid timeout "$@" &
    else
        timeout "$@" &
    fi
    lim_try=$!
    lim_code=0
    wait "$lim_try" || lim_code=$?
    if kill -0 "-$lim_try" 2> /dev/null; then
        kill -KILL "-$lim_try"
    fi
    return "$lim_code"
}

lim_tang_pass() {
    lim_limit=$(($(lim_tang_retry_seconds "$LIM_DIR/transport-config") - 1))
    [ "$lim_limit" -ge 1 ] || lim_limit=1
    lim_tang_limited "$lim_limit" \
        clevis luks pass -d "$(lim_tang_device)" -s "$(lim_tang_target_field 2)"
}

lim_tang_deliver_passfifo() {
    [ -p "$LIM_PASSFIFO" ] || return 1
    lim_key=$(lim_tang_pass) || return 1
    printf '%s' "$lim_key" > "$LIM_PASSFIFO"
}

lim_tang_deliver_open() {
    lim_key=$(lim_tang_pass) || return 1
    printf '%s' "$lim_key" | cryptsetup open --key-file - "$(lim_tang_device)" \
        "$(lim_tang_target_field 3)" || return 1
    : > "$LIM_DONE_MARKER"
    killall cryptsetup 2> /dev/null
    return 0
}

lim_tang_unlock_start() {
    [ -f "$LIM_DIR/tang-unlock-target" ] || return 0
    lim_proxy=$(lim_tang_proxy "$LIM_DIR/proxy.env")
    if [ -n "$lim_proxy" ]; then
        NO_PROXY=$(lim_tang_relay_address "$LIM_DIR/transport-config")
        export ALL_PROXY="$lim_proxy" NO_PROXY
    fi
    mkdir -p "$LIM_RUN"
    lim_tang_retry "$1" lim_tang_unlocked "$(lim_tang_retry_seconds "$LIM_DIR/transport-config")" &
    echo "$!" > "$LIM_RUN/tang-unlock.pid"
}

lim_tang_unlock_stop() {
    [ -f "$LIM_RUN/tang-unlock.pid" ] && kill "$(cat "$LIM_RUN/tang-unlock.pid")" 2> /dev/null
    rm -f "$LIM_RUN/tang-unlock.pid"
    return 0
}
