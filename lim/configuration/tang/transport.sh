#!/bin/sh
LIM_DIR=/etc/lim
LIM_RUN=/run/lim
LIM_WG_INTERFACE=wg-lim
LIM_TOR_WAIT_SECONDS=120

lim_wg_address_lines() {
    sed -n -E 's/#.*//; s/^[[:space:]]*Address[[:space:]]*=[[:space:]]*(.*)$/\1/p' \
        "$LIM_DIR/wg0.conf" | tr ',' ' '
}

lim_wg_allowed_ips() {
    sed -n -E 's/#.*//; s/^[[:space:]]*AllowedIPs[[:space:]]*=[[:space:]]*(.*)$/\1/p' \
        "$LIM_DIR/wg0.conf" | tr ',' ' '
}

lim_wg_strip_config() {
    sed -E '/^[[:space:]]*(Address|DNS|MTU|Table|PreUp|PostUp|PreDown|PostDown|SaveConfig)[[:space:]]*=/d' \
        "$LIM_DIR/wg0.conf" > "$LIM_RUN/wg-stripped.conf"
}

lim_wg_up() {
    mkdir -p "$LIM_RUN"
    modprobe wireguard || return 1
    ip link add "$LIM_WG_INTERFACE" type wireguard || return 1
    (umask 077; lim_wg_strip_config)
    wg setconf "$LIM_WG_INTERFACE" "$LIM_RUN/wg-stripped.conf" || return 1
    rm -f "$LIM_RUN/wg-stripped.conf"
    for address in $(lim_wg_address_lines); do
        ip address add "$address" dev "$LIM_WG_INTERFACE" || return 1
    done
    ip link set "$LIM_WG_INTERFACE" up || return 1
    for network in $(lim_wg_allowed_ips); do
        ip route add "$network" dev "$LIM_WG_INTERFACE" || return 1
    done
}

lim_tor_raise_clock() {
    floor=$(cat "$LIM_DIR/tor-clock-floor")
    if [ "$(date +%s)" -lt "$floor" ]; then
        date -s "@$floor" > /dev/null 2>&1
    fi
}

lim_tor_wait_bootstrap() {
    waited=0
    while [ "$waited" -lt "$LIM_TOR_WAIT_SECONDS" ]; do
        grep -q 'Bootstrapped 100%' "$LIM_RUN/tor-tang.log" 2> /dev/null && return 0
        sleep 1
        waited=$((waited + 1))
    done
    return 1
}

lim_tor_up() {
    mkdir -p "$LIM_RUN" /var/lib/tor-tang
    chmod 0700 /var/lib/tor-tang "$LIM_DIR/tor-auth"
    ip link set lo up || return 1
    lim_tor_raise_clock
    tor -f "$LIM_DIR/tor-client-torrc" --RunAsDaemon 1 || return 1
    lim_tor_wait_bootstrap
}

lim_tang_transport_up() {
    if [ -f "$LIM_DIR/wg0.conf" ]; then
        lim_wg_up
    elif [ -f "$LIM_DIR/tor-client-torrc" ]; then
        lim_tor_up
    else
        return 1
    fi
}

lim_tang_transport_down() {
    ip link del "$LIM_WG_INTERFACE" 2> /dev/null
    for proc_dir in /proc/[0-9]*; do
        [ "$(readlink "$proc_dir/exe" 2> /dev/null)" = "/usr/bin/tor" ] && kill "${proc_dir#/proc/}"
    done
    return 0
}

lim_tang_transport_digest() {
    mkdir -p "$LIM_RUN"
    digest=$(sha256sum "$LIM_DIR/transport-config")
    echo "${digest%% *}" > "$LIM_RUN/transport-config.sha256"
}
