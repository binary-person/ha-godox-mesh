"""Constants for the Godox Bluetooth Mesh integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "godox_mesh"
INTEGRATION_TITLE: Final = "Godox Bluetooth Mesh"

#: The readback patch in tools/lk8620/ makes a light report this BLE firmware
#: version, so a version query distinguishes a patched light from stock (66+).
#: The integration no longer flashes anything; this only reports what it finds.
PATCHED_FIRMWARE_VERSION: Final = 1

# derives-from: ST-04 @c486a9f28f
#: Shown first in the light's effect list. Home Assistant gives no other way to
#: clear a running effect, and a light that handles colour-temperature commands
#: leaves effect mode when it receives one (ST-04) -- so this maps onto one.
EFFECT_OFF: Final = "Off"

#: Dispatcher signal, formatted with the node's unique id, sent when a light's
#: effect changes. The effect-speed control listens so it can re-advertise its
#: range: each effect accepts a different number of speeds, and a slider whose
#: maximum does not follow the running effect cannot tell the user that.
SIGNAL_EFFECT_CHANGED: Final = "godox_mesh_effect_changed_{node_id}"

#: Dispatcher signal, formatted the same way, sent when the effect-speed control
#: changes. Speed rides the effect frame, so -- like tint -- the light re-sends
#: the running effect on this signal, and the change takes effect at once rather
#: than waiting for the effect to be picked again.
SIGNAL_EFFECT_SPEED_CHANGED: Final = "godox_mesh_effect_speed_changed_{node_id}"

#: Dispatcher signal, formatted the same way, sent when a light's green/magenta
#: tint changes. Tint has no command of its own -- it rides the
#: colour-temperature frame -- so the light re-sends that frame on this signal,
#: rather than the tint control having to find the light and guess its state.
SIGNAL_TINT_CHANGED: Final = "godox_mesh_tint_changed_{node_id}"

#: Entry option: drive colour through CIE xy instead of hue/saturation, on the
#: models that accept the xy command. Off by default -- hue and saturation
#: are what a dashboard colour wheel speaks natively, and xy is only worth the
#: swap to someone entering coordinates from a colour meter.
#:
#: It has to be a swap rather than an addition. Home Assistant resolves a
#: colour wheel's ``hs_color`` against the first mode a light advertises from
#: RGB, RGBW, RGBWW, then XY -- so a light advertising HS or RGBW alongside XY
#: never reaches its xy command from the wheel at all.
CONF_USE_XY: Final = "use_xy"

#: Dispatcher signal, formatted with the node's unique id, sent when one of the
#: xy coordinate controls moves. Like the tint, a coordinate has no command of
#: its own -- x and y travel together in one frame -- so the light re-sends it.
SIGNAL_XY_CHANGED: Final = "godox_mesh_xy_changed_{node_id}"

#: Dispatcher signal, formatted with the node's unique id, sent when a light is
#: switched between its normal and selfie colour-temperature ranges. The light
#: re-advertises its bounds and re-sends on the matching command.
SIGNAL_CCT_RANGE_CHANGED: Final = "godox_mesh_cct_range_changed_{node_id}"

# derives-from: ST-11 @1486b88e70
#: ``F0`` byte 4 while the dimming-curve select is unset: no curve. Most
#: families store the byte only when it is below 4, so the light keeps its own
#: curve; SL RF lights reset to linear on it, and there is no value that keeps
#: theirs (ST-11).
DIMMING_CURVE_UNSET: Final = 0xFF

#: Dispatcher signal, formatted with the node's unique id, sent when the
#: dimming-curve select changes. The curve rides the colour-temperature frame
#: (ST-11), so -- like the tint -- the light re-sends that frame.
SIGNAL_DIMMING_CURVE_CHANGED: Final = "godox_mesh_dimming_curve_changed_{node_id}"

#: Dispatcher signal, formatted with the node's unique id, sent when a control
#: used while the light entity shows off has switched the light on (PW-05).
#: The light entity follows: it shows itself on, at the brightness carried.
SIGNAL_LIT_BY_COMMAND: Final = "godox_mesh_lit_by_command_{node_id}"

#: The gel select's option for "not in gel mode". Like the effect list's
#: ``EFFECT_OFF`` it can be picked, and then the light entity sends its colour
#: or colour temperature, which leaves gel mode (ST-04).
GEL_NONE: Final = "none"

#: Dispatcher signal, formatted with the node's unique id, sent by the gel
#: select when it enters gel mode (a gel picked) or leaves it (``GEL_NONE``
#: picked). The light entity follows: a gel ends a running effect, and leaving
#: gel mode while on sends the light's colour.
SIGNAL_GEL_CHANGED: Final = "godox_mesh_gel_changed_{node_id}"

#: Dispatcher signal, formatted the same way, sent by the light entity when a
#: colour, colour temperature or effect it sent has left gel mode. The gel
#: select follows: it shows ``GEL_NONE``.
SIGNAL_GEL_LEFT: Final = "godox_mesh_gel_left_{node_id}"

MANUFACTURER: Final = "Godox"

# Config entry data (identity and secrets — changes rarely).
CONF_MESH: Final = "mesh"
CONF_NODES: Final = "nodes"
CONF_NODE_ADDRESS: Final = "node_address"
CONF_MESH_STATE_JSON: Final = "mesh_state_json"
CONF_MODEL: Final = "model"
# The 4-hex Godox radioId (e.g. "003F"), the key into per-model capabilities.
CONF_RADIO_ID: Final = "radio_id"
# Poll the light for its actual state instead of assuming the last command took
# effect. It needs no firmware patch, but what a poll can see depends on the MCU
# family (ST-08, ST-09), so it is off by default except for models with a live
# hardware record (model-notes.json ``defaults``, carried into the capability
# table as ``readback_default``). Battery is read separately (CONF_READ_BATTERY).
# derives-from: ST-08 @985732b5ab
# derives-from: ST-09 @bd6bfb9617
# derives-from: docs/consolidated/models/model-notes.json @4c463bb904
CONF_READBACK: Final = "readback"
# Some lights report a colour temperature that is not their real setting after
# it is changed on the light's own panel: the SL200III Bi does this (a fixed
# 5600 K across panel changes, stale or constant -- the captures cannot tell),
# the SL60II Bi does not, and nothing in the reply distinguishes them. So the
# integration
# reports what it is given, and this lets a user switch colour-temperature
# polling off if their light is one of the wrong ones; the SL200III Bi's
# default is off (model-notes.json).
# derives-from: RB-16 @678520a107
CONF_POLL_CCT: Final = "poll_cct"
# Whether to trust the light's reported brightness. On by default; a user can
# switch it off to keep the commanded brightness if their light reports a wrong
# level.
CONF_POLL_BRIGHTNESS: Final = "poll_brightness"
# How "off" is sent. Default (False): off is the current mode at 0 % brightness
# and on is the last brightness again, so on a light that reports brightness a
# poll can read on/off from it, because brightness is in the status record and
# power is not (RB-10, RB-11, PW-07). Panel changes are included only on the
# families that report one (ST-09); PW-07 and RB-11 were tested on the
# SH79F6442P, and PW-07 is read from code in the published families. True: the vendor power command (FE 01 / FE 00), whose state no
# poll can see -- and on most families a light switched off with it comes back
# on after a mains power cycle, since the flag is never saved (ST-05). The light
# entity shows it on again when it answers after being unavailable, where the
# model's firmware boots on; that needs a reading on, or nothing is counted.
# derives-from: PW-07 @285f8b8b60
# derives-from: RB-10 @f671c98ed2
# derives-from: RB-11 @f2ffe05ab7
# derives-from: ST-09 @bd6bfb9617
# derives-from: ST-05 @a965c71b40
CONF_POWER_COMMANDS: Final = "power_commands"
# Whether a turn-on from off also sends the power command (FE 00) in the default
# off-by-brightness mode, to bring back a light switched off by the power command
# elsewhere: the vendor app, an older version of this integration, or the light's
# own power button. Off by default. With power commands it is always sent.
CONF_POWER_ON_FIRST: Final = "power_on_first"
# After FE 00, wait this long before the next command, so the light has finished
# switching on before it is sent anything else. Not measured: a margin, since
# what an MCU does while the flag changes is per family (PW-05, PW-06).
# derives-from: PW-05 @83da0ab41e
# derives-from: PW-06 @4d2bf55cdd
POWER_ON_SETTLE_SECONDS: Final = 0.1
# A status reply is ignored when a command to the same light was issued after
# this long before its probe: until the MCU's report lands the record still
# holds the previous state or the command's echo (RB-04). The timing was
# measured on the SH79F6442P; other families report on their own schedule
# (ST-09) -- C2 and C8 only after their save delay -- and get the same guard.
# derives-from: RB-04 @bc82b7060c
# derives-from: ST-09 @bd6bfb9617
POLL_COMMAND_GUARD_SECONDS: Final = 0.5
# A status reply is taken as the answer to a probe only within this long of it.
# Replies arrive in about 60 ms; a later one is an answer to something older.
# derives-from: docs/live/sl60iibi.md#polling-around-a-command @ee982bf335
PROBE_ANSWER_WINDOW_SECONDS: Final = 2.0
# How often (seconds) to poll a light for its live state, when readback is on.
# Per-node; the entry-wide value, if any, is only a migration fallback.
CONF_POLL_INTERVAL: Final = "poll_interval"
DEFAULT_POLL_INTERVAL: Final = 10
MIN_POLL_INTERVAL: Final = 5
MAX_POLL_INTERVAL: Final = 3600

# How long a Bluetooth discovery waits for an advert that carries the model id
# before naming the light. These lights alternate advert packets and discovery
# often fires on the one without the manufacturer data, so a brief wait lets the
# discovered card show the model rather than the bare advertised name. The mesh
# packet is broadcast every few seconds, so this rarely runs to the end; on
# timeout the light is named from what triggered discovery.
DISCOVERY_MODEL_WAIT_SECONDS: Final = 15
# Each node has its own device key, needed only to re-bind the application key.
CONF_DEVICE_KEY: Final = "device_key"
# The node's own BLE address, captured when it was provisioned/joined. Any node
# on the mesh can be the proxy the integration connects through, so knowing each
# node's address lets it fail over to a reachable one when the usual gateway is
# off, without waiting for a Network-ID advert.
CONF_MAC: Final = "mac"

# Bluetooth Mesh service UUIDs, expanded from their 16-bit forms.
MESH_PROVISIONING_SERVICE_UUID: Final = "00001827-0000-1000-8000-00805f9b34fb"
# The longest one provisioning stage (giving the light the network key, then
# binding the application key) may take before it is reported as failed. One
# connection attempt is allowed 20 s (ble.CONNECT_TIMEOUT) and an exchange 10 s
# per reply; a light that answers is done well within this, and one that is not
# in pairing mode, or out of reach, fails here rather than after every attempt.
PROVISION_STAGE_SECONDS: Final = 45
MESH_PROXY_SERVICE_UUID: Final = "00001828-0000-1000-8000-00805f9b34fb"

# Names the light is known to advertise. Used to sort likely Godox devices to
# the top of the picker, never to reject a device: the mesh proxy beacon does
# not always carry a local name, and model names vary across the range.
# The device name Godox's own app filters on. Model names are deliberately not
# listed here: a per-model name list only ever recognises the models someone
# thought to add, and the range is 190 lights.
GODOX_DEVICE_NAME: Final = "gd_led"
GODOX_NAME_HINTS: Final = ("gd_", "godox")

# The device speaks whole percent. 0 means "off" rather than "dimmest", so the
# scale starts at 1 — see homeassistant.util.color.brightness_to_value.
BRIGHTNESS_SCALE: Final = (1, 100)

# Mesh sequence numbers must never be reused, or the node's replay protection
# list silently drops the PDU. Claim a block up front so an unclean shutdown
# costs a harmless gap instead of a dead light.
SEQUENCE_BLOCK_SIZE: Final = 256

# Holding the proxy connection open keeps a brightness slider responsive; the
# handshake costs a beacon echo plus two filter PDUs on every reconnect. Held
# long enough that normal use rarely pays for a reconnect, but not forever, so
# the adapter's connection slot is released when the lights are idle.
IDLE_DISCONNECT_SECONDS: Final = 300.0

# bleak-retry-connector's per-address retry count. Held at one attempt: every
# retry it does is to the *same* node (the gateway is chosen before the connect),
# so retrying there only delays trying a different node. One try, then the link
# re-selects the head of the gateway list -- which drops the node that just
# failed and picks up any that advertised in the meantime -- and a node re-tries
# on its own next advertisement anyway.
MESH_CONNECT_MAX_ATTEMPTS: Final = 1

# A command that fails while the proxy connection still reports connected does
# not drop it -- a node that cannot be reached (unpowered, out of range) must not
# cost the shared connection every other light rides on. But a *run* of failures with nothing
# succeeding in between means the connection has most likely wedged silently
# (the disconnect never surfaced), so after this many the link forces a clean
# reconnect. A single sibling command succeeding resets the count, so one
# unreachable light among healthy ones never trips it.
MAX_CONSECUTIVE_FAILURES: Final = 3

# A mesh node whose most recent advertisement is younger than this is treated as
# "fresh" and tried before one still lingering in Home Assistant's device cache
# after it went quiet. Only a ranking hint -- a stale node is still tried, just
# second -- so erring short is safe; a node that is genuinely connected stops
# advertising and would look stale, which is why freshness never *excludes* a
# candidate, and the currently-used node is protected by stickiness regardless.
FRESH_ADVERT_SECONDS: Final = 60.0

# A connection that drops on its own within this many seconds of opening did not
# hold a useful session -- the node "will not hold". Such a node is deprioritised
# so a steadier sibling is tried first. A drop after a longer session is treated
# as a one-off blip, and the node is reconnected to as normal.
SHORT_HOLD_SECONDS: Final = 60.0

# How long a node that dropped quickly is kept below steadier nodes in the
# gateway order. It is only a ranking penalty -- the node is still used when it
# is the only one reachable, and stickiness keeps a settled sibling once chosen.
DROP_PENALTY_SECONDS: Final = 180.0

# Consecutive probes with nothing at all heard from a light before it is shown
# "unavailable". The Bluetooth chip answers from RAM whether the light is on or
# off (RB-01), so silence means the node was not reached -- unpowered or out of
# range. Counting probes rather than timeouts absorbs a light busy resending a
# long reply (RB-14): the next probe, an interval later, is answered. Only the
# readings that are on (state readback, battery) are counted, so a light with
# none on stays available.
# derives-from: RB-01 @7146695752
# derives-from: RB-14 @275a13c9ae
FAILED_POLLS_BEFORE_UNAVAILABLE: Final = 3

# Battery reading is its own option, separate from state readback: the light
# writes its battery record itself on every battery model whose firmware has
# been read (ST-08), whatever its other records do. A changing charge has not
# been seen on hardware yet: both live records are mains lights, which answer
# the chip's boot record, 100 %. One poll a minute by default, per light.
# derives-from: ST-08 @985732b5ab
# derives-from: docs/live/sl60iibi.md#the-records @eb24704de8
CONF_READ_BATTERY: Final = "read_battery"
CONF_BATTERY_INTERVAL: Final = "battery_interval"
DEFAULT_BATTERY_INTERVAL: Final = 60
MIN_BATTERY_INTERVAL: Final = 10
MAX_BATTERY_INTERVAL: Final = 3600

# A light's availability is fed by every reading that is on -- state probes
# and battery polls alike; this signal tells its entities it changed.
SIGNAL_AVAILABILITY_CHANGED: Final = "godox_mesh_availability_changed_{node_id}"

# The device only acknowledges proxy filter configuration during the original
# provisioning session, so on every later connection the library's default
# five-second wait per filter PDU is ten seconds of guaranteed dead time. Wait
# briefly for an acknowledgement that may come, then get on with it.
PROXY_CONFIG_ACK_TIMEOUT: Final = 0.5
BEACON_WAIT_TIMEOUT: Final = 2.0


# Each of these lights is a two-element mesh node: element 0 holds the vendor
# model and most SIG models, element 1 the Light CTL Temperature server. A node
# occupies that many consecutive unicast addresses, so the allocator must
# advance by the element count or a second light collides with the first light's
# element 1.
ELEMENTS_PER_NODE: Final = 2

# Per-node element count, recorded from the device's own Provisioning
# Capabilities PDU. ELEMENTS_PER_NODE above is only the fallback used before a
# node has told us, and for entries written before this was stored.
CONF_NUM_ELEMENTS: Final = "num_elements"

# Addresses of lights removed from Home Assistant. Removing one does not take it
# off the mesh, so its addresses are never handed out again.
CONF_RETIRED_ADDRESSES: Final = "retired_addresses"

# Settings that entries before v0.2.0 kept entry-wide; the entry migration to
# minor version 2 moves them into each light.
LEGACY_ENTRY_WIDE_SETTINGS: Final = (
    CONF_READBACK,
    CONF_POLL_CCT,
    CONF_POLL_BRIGHTNESS,
    CONF_POWER_COMMANDS,
    CONF_POWER_ON_FIRST,
    CONF_USE_XY,
    CONF_POLL_INTERVAL,
)

DEFAULT_PROVISIONER_ADDRESS: Final = 1
DEFAULT_NODE_ADDRESS: Final = 2
