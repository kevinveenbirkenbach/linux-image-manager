# 004 - Tang release window as an Infinito role

## User Story

As the operator of lim-encrypted servers, I want an Infinito role that runs a
Tang server reachable only over WireGuard or Tor and opens it per server only
when the outage pattern says the device is still mine, so that servers from
requirement 003 come back by themselves after a power cut or a planned reboot,
while a single stolen device stays locked and raises an alarm, as long as
the thief cannot place a device on the site LAN.

## Decisions (operator-confirmed 2026-12-16; do not re-litigate)

1. **Own repository**: the role lives in its own wrapper repository named
   `i8-role-svc-luks-unlock`, an `svc-*` role configured through the Infinito
   inventory. Rejected: rebuilding lim's unlock logic in Ansible, and a lim
   mode without a role, because neither gives a reproducible deployment.
2. **Runs on its own**: a systemd service and timer of the role decide, with
   no operator approval per unlock. Rejected: a passkey approval per unlock,
   because the operator wants recovery without a click.
3. **Release window**: Tang is closed for every server by default. The
   watcher opens it for one server for a configured number of minutes only
   when that server and the probe of its site were both down, the probe is
   back and the probe sees the server's waiting initramfs on the site LAN
   (power cut), or when the unlocked server announced a planned reboot
   before going down. The probe is an always-on device in the server's LAN;
   it counts the server as present only when dropbear answers on the
   server's LAN address with the pinned host key and the expected MAC. A
   server that goes down while its site stays up, or that is not present on
   the site LAN, gets no window and an alarm. Changed 2026-12-16 after
   review: the first version opened the window on the outage pattern alone,
   so a thief who cut the site's power, took the server and restored power
   got a window for a device far from its site. The site is wherever the
   server runs, with its own probe there; Tang and the watcher sit elsewhere
   and are reached over WireGuard or Tor. The planned-reboot window has no
   presence check: only the root-only watcher key of decision 7 can open it,
   and its minutes, plus at most one grace period after a served request,
   both raised while the server has not confirmed its latest transport
   config (decision 8), bound it. Changed again 2026-12-16 after review: the
   dropbear host key and the MAC can be copied from stolen boot media onto a
   decoy left on the site LAN, so presence alone proves nothing. A power-cut
   window therefore opens only the relay path: the server's initramfs reaches
   its Tang instance over the site LAN through the site probe, which forwards
   over its own WireGuard tunnel, and the instance answers a power-cut
   recovery only from that tunnel. A stolen server away from the site LAN
   cannot reach Tang on that path, even with a decoy on the site LAN that
   passes the presence check. The presence check stays as the trigger that a
   waiting server exists. Only a planned-reboot window opens the server's
   direct WireGuard or Tor path. Limit: the relay accepts any client on the
   site LAN during a power-cut window, so a thief who keeps a device on that
   LAN and holds the Clevis data from the stolen disk's LUKS header can
   recover the key through it. The theft protection therefore holds only as
   long as nobody but the operator can place a device on the site LAN.
4. **Strict protection package**: one Clevis keyslot per server and Tang
   server, Tang keys and WireGuard keys as `systemd-creds` created by the
   Ansible deploy, unlock only over WireGuard or Tor, at most a configured
   number of windows per server and day, an alarm on every window, every
   served recovery request and every refusal, and no window on any anomaly
   (unknown peer key,
   unexpected site, limit reached). Recovery requests that the firewall
   refuses raise at most one alarm per server, way in and hour, which names
   the address it came from, and the rules count them, so refused packets
   cannot bury the other alarms (added 2026-12-23).
5. **Kill switch**: one inventory flag marks a server as lost; the next deploy
   removes its WireGuard peer and Tor client key and rotates the Tang keys.
   Two lost states exist (added 2026-12-18 after issue #27): the inventory
   flag and a lost mark in a role-owned state file. The deploy treats a
   server as lost when the inventory flag or the state mark says so, and
   applies the kill switch.
6. **Tamper reports close the door**: a tamper report from requirement 003
   marks the server as lost until the operator clears it; the next deploy
   then applies the kill switch. The watcher writes that mark into the
   role-owned state file, never into the inventory (added 2026-12-18 after
   issue #27). One role command deletes the mark and refuses while the
   inventory flag is still set; after it, the next deploy with the flag unset
   exports new keys. It also refuses until a deploy has taken the old keys
   away, because a mark cleared before that deploy would keep them (added
   2026-12-23). Rejected: a tamper report that only alarms while the
   operator sets the flag by hand, because nothing rotates until the operator
   acts; and a watcher that writes the inventory itself, because it would
   need write access to the inventory.
7. **One watcher channel**: the watcher listens on its WireGuard address and
   on its onion service for messages from an unlocked server: a planned
   reboot announcement, a tamper report, and the failed-update report of
   requirement 003, which only alarms and neither marks the server lost nor
   closes a window (added 2026-12-17 after the PR 26 review), and the
   transport config confirmation of decision 8 (added 2026-12-18). A
   message counts only when it
   arrives through that server's own watcher key: a second WireGuard peer key
   or Tor client key that lives only in the encrypted root, never the
   initramfs transport key; the role installs the sending side on each
   server. Changed 2026-12-16 after review: the first version accepted the
   initramfs transport key, which sits unencrypted on the boot partition, so
   anyone who once copied it could forge a planned reboot and unlock a stolen
   device. An onion service cannot tell its authorized clients apart, so over
   Tor each server's watcher key is the only client authorization of a
   watcher onion service of its own; over WireGuard the watcher key is a peer
   of its own with its own address.
8. **A lost answer always gets its retry** (added 2026-12-17 after the
   PR 26 review): once a window has served a recovery request, it closes a
   grace period after that request, even when this runs past its minutes by
   up to one grace period. Rejected: a hard cap at the minutes, which drops
   the retry of an answer lost near the end. Until a server confirms the
   latest transport config, the role raises that server's window minutes
   and grace period to twice the longest retry interval of the config it
   last confirmed and every config exported after it, so lowering the
   interval, minutes and grace period never strands a server that has not
   yet run `lim boot-update`. Rejected: refusing only a grace period below the
   previously exported interval, which cannot see whether a server applied
   a newer config, and only warning, which leaves the gap open.
9. **Probe channel bound to its site** (added 2026-12-18 after issue #27):
   each site probe reports presence to the watcher over its own WireGuard
   peer with its own per-probe watcher key, built like the servers' watcher
   channel of decision 7; a probe message through any other key or route is
   refused with an alarm (changed 2026-12-29: that holds for the watcher keys;
   the firewall drops the rest before the watcher, see decision 13).
   The watcher opens a power-cut window only while the probe's WireGuard
   tunnel endpoint, its public IP or a pinned DDNS name resolved at
   check time, matches the site entry in the inventory; a probe whose
   endpoint does not match gets no window and an alarm. A dynamic IP
   change only costs the window: the server falls back to the manual dropbear
   unlock. Rejected: the same probe channel without a site binding, because
   stealing the server and the probe together would defeat the power-cut
   window; and a gateway MAC pin, because a MAC can be copied.
10. **Closed means a firewall drop** (added 2026-12-18 after issue #27): a
    closed window or path is a firewall rule (nftables drop) in front of that
    Tang instance's port and relay path; the instance keeps running so its
    log stays readable. Each server's WireGuard peer reaches only its own
    Tang port.
11. **TPM-bound credentials where a TPM exists** (added 2026-12-18 after
    issue #27): the inventory states per Tang host whether it has a TPM2.
    With one, the role creates the `systemd-creds` files with
    `--with-key=host+tpm2` and the deploy fails when the TPM is unavailable,
    instead of `--with-key=auto`, which falls back to the disk key when the
    TPM device is not visible (changed 2026-12-18 after the PR 32 review).
    The kill switch needs no TPM, so it runs before the credential step
    and a missing TPM never keeps a lost server's old Tang keys or its peer
    in the running tunnel. A reboot before the next complete deploy brings
    that peer back, without any key to ask for (added 2026-12-23).
    Limit: without a TPM the host key lies on the same disk, so theft of the
    whole Tang host then exposes the keys. When the inventory changes this
    later, the deploy stops and names both ways out: set it back, or delete
    the keys and bind every disk again. Keys that were once sealed with the
    host key alone can still lie on that disk (added 2026-12-23).
12. **One account per path to the watcher** (added 2026-12-23 after a review
    of the role): the watcher knows a sender only by its route, so on every
    host only one account gets onto that route. On a probe and on a server
    with WireGuard only root opens a connection to the watcher, nothing is
    forwarded into the tunnel, and the tunnel starts only behind these
    rules. On a server with Tor only root and the Tor user reach the Tor
    client. On the Tang host only the Tor user connects to the ports behind
    the onions and only the tunnel reaches the watcher port. systemd holds
    all these ports from the boot on, so no other account can listen there
    while the watcher restarts. Only a deploy that changes their unit, and
    the first deploy after a reboot, let go of them for a moment; if another
    account takes one then, the deploy stops and an alarm follows. A server
    that never answered a deploy gets a key that nobody holds in place of its
    watcher key, so its path stays shut and the deploy goes on.
13. **A transport key at the watcher port raises an alarm** (added 2026-12-29):
    the firewall drops every packet from the initramfs peer of a server to the
    watcher port, and the first try in an hour gives one alarm that names the
    server, so a copied transport key is noticed before it asks Tang. Rejected:
    a silent drop, which shows the copy only at the recovery request, and
    letting the packets through so that the watcher refuses them, which opens
    the watcher to a machine that may be stolen.

## Approach

```mermaid
flowchart TD
    subgraph P["🧭 0 · Preparation"]
        P1["📋 Requirements 003 and 004 approved"] --> P2{"🏗️ Repository created?"}
    end
    P2 -- "✅ yes" --> A1
    subgraph A["📦 A · Role skeleton"]
        A1["🧩 svc role: Tang, WireGuard, Tor onion with client auth"]
        A2["🔐 Keys as systemd-creds from the deploy"]
        A1 --> A2
        A2 --> AT{"🧪 Lint and unit tests green?"}
        AT -- "🔴 no: fix" --> A1
    end
    AT -- "🟢 yes" --> B1
    subgraph B["⏱️ B · Watcher and window"]
        B1["📡 Probe servers and site probes"]
        B2["🪟 Open or keep closed per pattern, rate limit"]
        B3["📣 Alarm on window, served request, refusal"]
        B1 --> B2 --> B3
        B3 --> BT{"🧪 Unit tests of the decision table green?"}
        BT -- "🔴 no: fix" --> B1
    end
    BT -- "🟢 yes" --> C1
    subgraph C["🚀 C · End to end"]
        C1["🖥️ Power cut: server and probe down, window opens, guest unlocks"]
        C2["🚫 Single outage, lost flag, tamper report: guest stays locked"]
        C1 --> C2
        C2 --> CT{"🧪 E2E green?"}
        CT -- "🔴 no: fix" --> A1
        CT -- "🟢 yes" --> CF{"💬 Operator feedback?"}
        CF -- "✏️ changes" --> A1
    end
    CF -- "👍 fits" --> D1["🏁 Review, commit with operator OK, hand-over"]
```

## Acceptance Criteria

### Deployment

- [x] The role deploys Tang listening only on the WireGuard address; each
  Tor onion service forwards to its Tang instance's port on that address, so
  a port scan of every address that `ip -o addr` lists on the host finds a
  Tang port only on the WireGuard address (in the role `test_listening.py` and
  `test_every_tang_onion_leads_to_the_instance_of_its_own_server`).
- [ ] Each server gets its own Tang instance with its own keys, on its own
  port of the WireGuard address and its own onion service, reachable only
  through that server's WireGuard peer, its onion client authorization or
  its site probe's relay tunnel, so a
  window enables exactly one server and every served recovery request names
  its server.
- [x] The role deploys a relay on each site probe: it listens on the site
  LAN for that site's servers and forwards to their Tang instances over the
  probe's own WireGuard tunnel. Each instance has a relay path, answered only
  from that probe's tunnel address, and a direct path over the server's
  WireGuard peer or onion service, and a window enables exactly one of them
  (`test_listening.py`, `test_power_cut.py`, `test_announced.py`,
  `test_a_window_opens_one_path_of_one_server`).
- [x] The role writes the exported transport config as a root-owned file
  with mode 0600 and copies it only over SSH, as requirement 003 decision 8
  decides, checked by the file's owner and mode after the deploy
  (`test_exported_transport_config_belongs_to_root_alone`; the role copies
  nothing itself, it names the files the operator copies).
- [x] The deploy exports per server the Tang advertisement for requirement
  003's `--tang-adv` and the transport config for its
  `--tang-transport-config`, so binding never needs an open window; the
  transport config also carries the relay address of the server's site
  probe, its window minutes, grace period and Clevis retry interval, the
  single source requirement 003 checks against. The deploy refuses an
  inventory whose retry interval is not shorter than both the window
  minutes and the grace period, naming the server and the three values, and
  it lists every server whose exported transport config changed since the
  last deploy, since the change reaches a server only with its next
  `lim --type boot-update`
  (`test_config_carries_relay_and_timing_of_the_server`,
  `test_retry_not_shorter_than_window_and_grace_is_refused`,
  `test_unannounced.py`, `test_cleared_mark_and_a_deploy_give_new_keys`).
- [x] The role keeps per server an ordered list of the transport configs it
  exported, each with its sha256 and retry interval: the server's active
  entry, which is the one it last confirmed through the watcher channel
  with the sha256 that the boot unit of requirement 003 reports, and every
  entry exported after it; a server that never confirmed keeps every
  export, with no active entry. A confirmation matches the newest entry
  with that sha256, makes it the active entry and drops every entry before
  it; a sha256 that matches no kept entry raises an alarm and changes
  nothing. Each window of the server uses as minutes and as grace period
  the larger of the configured value and twice the longest retry interval
  of all kept entries, the active one included, so an initramfs that
  retries at any interval it may still run neither misses a window between
  two attempts nor loses its retry after a served request. Once the latest
  export is the active entry, the configured values apply again
  (`test_history.py`,
  `test_window_uses_raised_timing_until_latest_export_is_confirmed`,
  `test_unknown_confirmation_alarms_and_changes_nothing`).
- [ ] Tang keys, the WireGuard private key and the Tor client keys exist on
  disk only as `systemd-creds` files: after the deploy the role's key
  directories hold only `.cred` files, and Tang reads its keys through
  `LoadCredentialEncrypted=` from its runtime credentials directory.
- [x] On a Tang host the inventory marks as having a TPM2, Tang keys, the
  WireGuard private key and the Tor client keys are created with
  `systemd-creds --with-key=host+tpm2`, and the deploy fails naming the host
  when the TPM is unavailable; a test covers both the TPM-bound creation and
  the unavailable-TPM failure. On a host marked without a TPM the role
  creates them with `--with-key=host`, and its README states that theft
  of the whole Tang host exposes the keys. A deploy whose TPM setting differs
  from the one the existing keys were made with stops right after the kill
  switch and makes no key (`test_made.py`,
  `test_new_seal_stops_after_the_kill_switch_and_makes_no_key`).
- [x] The deploy refuses an inventory that lists one host as more than one of
  Tang host, server and probe, and names that host.
- [x] The firewall rules the role renders contain for each server one rule
  set that lets that server's WireGuard peer reach only its own Tang port,
  checked by the rendered nftables file (`test_reach.py`,
  `test_each_server_peer_reaches_only_its_own_tang_port`).
- [x] Every setting (servers with LAN address, MAC and pinned dropbear host
  key, site probes with their relay addresses, per-probe watcher key, site
  endpoint of each probe (public IP or pinned DDNS name), window minutes,
  grace period, Clevis retry interval,
  daily limit, alarm target,
  watcher channel address) comes from the inventory; a missing one fails the
  deploy naming the key (`test_missing_setting_fails_naming_the_key`,
  `test_missing_setting_fails_the_deploy_naming_the_key`).

### Watcher channel

- [ ] An announcement, tamper report, failed-update report or transport
  config confirmation sent through a server's own watcher key is accepted,
  and logged when it changes something. The key names the server: a message
  through another server's key counts for the owner of that key only. The
  initramfs transport key and any other route do not reach the watcher; a
  try with the transport key gives the alarm of decision 13.
- [ ] Over Tor, each server's watcher key is the only client authorization
  of that server's own watcher onion service, and a message on it counts for
  that server only; over WireGuard, the watcher key is a peer of its own
  whose address names the server.
- [x] The watcher key is deployed into the encrypted root only; the built
  initramfs contains no watcher key, checked by its content list, and the
  kill switch removes and rotates it together with the transport keys
  (`test_initramfs.py`, `test_images.py`,
  `test_kill_switch_revokes_the_watcher_key`,
  `test_server_with_a_revoked_key_makes_a_new_one`).
- [ ] Each server gets a systemd unit from the role that announces a planned
  reboot before `reboot.target` and that requirement 003's tamper check uses
  to send its report and its transport config confirmation.
- [x] On a probe and on a server with WireGuard no user but root gets a
  connection to the watcher, and no other machine gets one through them. On a
  server with Tor no user but root and the Tor user reaches the Tor client.
  On the Tang host no user but the Tor user connects to the ports behind the
  onions, and any other try counts as a refused recovery request; nothing but
  the tunnel reaches the watcher port. Real connections against the rendered
  rules check this (`test_node.py`, `test_reach.py`,
  `test_tor_client_of_a_server_answers_on_a_socket_closed_to_others`).
- [x] The ports of the watcher keep listening while it is stopped and while the
  firewall loads new rules, and a watcher that ends at every start raises an
  alarm; a booted system checks all three.
- [x] The deploy registers exactly one public key of the right form per
  server and refuses anything else, also a key that is already in use for
  something else. A server that sends no such key keeps its registered one;
  the deploy goes on for all others and fails at the end, naming that server
  (`test_register.py`, `test_deploy_without_one_machine_stops_and_names_it`).
- [x] Idle connections of one sender keep no other sender from the watcher:
  when all places are taken, the oldest connection of the sender with the most
  places closes, and a message that has already arrived still gets its answer
  (`test_idle_connections_of_one_sender_leave_room_for_another`,
  `test_the_oldest_connection_of_the_crowd_makes_room`,
  `test_message_that_has_arrived_is_not_dropped_for_a_newcomer`).

### Probe channel

- [ ] Each site probe reaches the watcher over a WireGuard peer of its own
  with its own per-probe watcher key; a presence report through that key is
  accepted, and logged when it changes something. The same report through a
  server's watcher key is refused with an alarm, checked by the watcher's unit
  test; the initramfs transport key and any other route do not reach the
  watcher (decision 13).
- [x] The watcher compares the probe's WireGuard tunnel endpoint (public IP,
  or the pinned DDNS name resolved at check time) with the site endpoint in
  the inventory before it opens a power-cut window; a mismatch opens no
  window and raises an alarm naming the probe and both values
  (`test_endpoint_mismatch_alarm_names_probe_and_both_values`,
  `test_presence.py`,
  `test_power_cut_opens_the_relay_only_with_the_probe_at_home`).
- [ ] The per-probe watcher key and the site endpoint come from the
  inventory, and a missing one fails the deploy naming the key. A text that is
  no WireGuard key stops the Tang host's deploy while its tunnel stays up.

### Window

- [x] A decision table test covers each pattern: power cut with the server
  present on the site LAN opens the relay path only, power cut without that
  presence stays closed, announced reboot opens the direct path only, single
  outage stays closed, lost flag stays closed, tamper report stays closed,
  probe endpoint mismatch stays closed, probe message via the wrong key is
  refused, daily limit reached stays closed (`test_decision_table`,
  `test_message_through_any_other_route_is_refused`).
- [x] During a power-cut window the instance refuses a recovery request on
  the direct path with an alarm, so a copied transport key away from the
  site gains nothing from a decoy that passes the presence check
  (`test_a_window_opens_one_path_of_one_server` counts the alarm,
  `test_power_cut_opens_the_relay_only_with_the_probe_at_home`).
- [x] The presence check counts the server as present only when its LAN
  address answers with the pinned dropbear host key and the expected MAC; a
  wrong host key or MAC counts as absent and raises an alarm
  (`test_presence.py`, `test_waiting.py`,
  `test_foreign_device_seen_while_a_window_is_open_still_raises_an_alarm`).
- [x] A window with no served recovery request closes after its minutes.
  Once its Tang instance has served the first recovery request, the window
  closes a configured grace period after that request, even when this runs
  past its minutes by up to one grace period, so Clevis can always retry a
  lost answer. The watcher reads served
  requests from that instance's log, because Tang answers before Clevis
  unlocks and no unlock message exists (`test_window.py`,
  `test_served_request_moves_close_to_grace_after_it`,
  `test_every_answer_of_tang_is_handled_once_and_a_silent_connection_ends`).
- [x] A tamper report or a set lost flag closes that server's open window at
  once, without waiting for its minutes or its grace period
  (`test_tamper_report_closes_open_window_at_once_and_marks_lost`,
  `test_lost_flag_closes_open_window_on_next_tick`, which comes within 30
  seconds).
- [ ] Every opened window, served recovery request, refused message, tamper
  report and failed-update report produces one alarm with server, reason and
  time. Of the recovery requests that the firewall refuses, the first one per
  server, way in and hour produces an alarm with the address it came from and
  the others in that hour none, and the rules count every one since they were
  last loaded. A peer that tries a port its tunnel address has no use for is
  dropped without a count, except at the watcher port (decision 13).
  A failed-update report of requirement 003 neither marks the server as
  lost nor closes its window; only a tamper report does.
- [x] A recovery request that Tang answers while the watcher restarts raises
  its alarm once the watcher runs again, and the grace period starts at the
  time of the answer
  (`test_lines_written_while_the_watcher_restarts_are_handled_once`,
  `test_grace_starts_when_tang_answered_not_when_the_watcher_reads_it`).
- [x] A server that moved to another site and waits there opens no window
  before its new probe has seen it running
  (`test_server_that_moved_to_another_site_had_no_power_cut`,
  `test_tick_closes_the_relay_window_of_a_server_that_moved_to_another_site`).

### Kill switch

- [ ] Setting the lost flag and deploying removes the server's WireGuard
  peers, Tor client keys and watcher key and rotates the Tang keys of its
  instance by deleting the old ones, so the instance cannot recover the old
  binding: Tang keeps rotated keys for recovery unless they are gone. The
  server's next boot falls back to the dropbear prompt. The Tang keys and the
  peers in the running tunnel go before the credential step, so both are gone
  even when that deploy then fails on an unavailable TPM; the onion services
  of the server close later in the same deploy.
- [x] A tamper report makes the watcher write the server's lost mark into
  the role-owned state file, and the next deploy with the inventory flag
  unset still applies the kill switch, checked by the unit test of the
  deploy's lost check (inventory flag OR state mark). The watcher holds no
  write access to the inventory
  (`test_lost_check_is_inventory_flag_or_state_mark`,
  `test_deploy_takes_keys_and_peers_of_the_lost_server`; the inventory lies on
  the machine that deploys, out of the watcher's reach).
- [x] The role command that clears the lost mark deletes it from the state
  file and exits non-zero while the inventory flag of that server is still
  set or its old keys still exist, leaving the mark in place; after a
  successful clear and a deploy with the flag unset, the deploy exports new
  keys (`test_clear_lost.py`,
  `test_lost_mark_stays_until_a_deploy_took_the_keys`,
  `test_cleared_mark_and_a_deploy_give_new_keys`).
- [ ] After the operator clears the flag, the next deploy exports a new
  advertisement and transport config, and `lim --type boot-update` with them
  replaces the binding as requirement 003 specifies: it binds and checks the
  new Clevis keyslot first and removes the stale one after, so the server
  keeps one keyslot per Tang server. When both addresses of the Tang server
  are new, the old keyslot stays until a person removes it, as requirement
  003 says.

### Tests

- Unit
  - [ ] The window decision table, the rate limit, the close after the
    grace period of the first served recovery request, also past the window
    minutes, minutes and grace period raised to twice the longest retry
    interval of the active and every later entry, a confirmation that
    makes the newest entry with its sha256 active, drops the entries before
    it and lowers both once the latest export is active, a revert export
    with a repeated sha256, an unknown confirmation sha256
    that raises an alarm and changes nothing, a confirmation through any
    route but the server's own watcher key refused, and the immediate close
    of an open window on a tamper report or lost flag, and a failed-update
    report that neither closes the window nor sets the lost flag, are
    covered without network.
  - [x] The deploy's credential step on a Tang host marked with a TPM2
    creates the credentials with `--with-key=host+tpm2` when the TPM is
    visible and fails naming the host when it is not, after the kill switch
    of a lost server has run; a host marked without a TPM gets
    `--with-key=host`. The TPM device is faked, so no TPM is needed.
- Integration
  - [ ] n/a for a container: the QEMU machines of the role's CI job `machines`
    run a real systemd and firewall and check the listening sockets, the
    credential files, the closed default window, the refusal in front of a
    closed instance with its alarm and the mode 0600 of the exported
    transport config (`test_listening.py`, `test_files.py`, `test_closed.py`).
- E2E
  - [x] With requirement 003's QEMU guest on the probe's LAN, a simulated
    power cut unlocks the guest
    (`test_guest_unlocks_itself_through_the_probe_after_a_power_cut`).
  - [ ] Each of these keeps the guest locked, and its alarm names the
    refusing rule: a single outage, the lost flag, a tamper report, a planned
    reboot announcement forged with the initramfs transport key, a
    simulated power cut with the guest moved off the site LAN, and a
    simulated power cut with a decoy holding the guest's host key and MAC on
    the site LAN while the guest asks Tang over its direct path, a simulated
    power cut whose probe reports from a tunnel endpoint that differs from the
    site entry, and a presence report sent through a key other than the
    probe's own.
