"""What a config entry's options hold, and how they change.

Settings are per light, in the ``nodes`` list. Entries from before v0.2.0 kept
them entry-wide, and the oldest had no node list at all; ``migrated_options``
moves both into the node list once (entry minor version 2), so nothing else
has to fall back to them.
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_NAME

from .const import (
    CONF_BATTERY_INTERVAL,
    CONF_MESH,
    CONF_MODEL,
    CONF_NODE_ADDRESS,
    CONF_NODES,
    CONF_NUM_ELEMENTS,
    CONF_POLL_BRIGHTNESS,
    CONF_POLL_CCT,
    CONF_POLL_INTERVAL,
    CONF_POWER_COMMANDS,
    CONF_POWER_ON_FIRST,
    CONF_RADIO_ID,
    CONF_READ_BATTERY,
    CONF_READBACK,
    CONF_RETIRED_ADDRESSES,
    CONF_USE_XY,
    DEFAULT_BATTERY_INTERVAL,
    DEFAULT_POLL_INTERVAL,
    ELEMENTS_PER_NODE,
    LEGACY_ENTRY_WIDE_SETTINGS,
)
from .models import GodoxNode


def migrated_options(entry: ConfigEntry) -> dict:
    """The options of a minor-version-1 entry, with every setting per light.

    Each light gets the entry-wide value of every setting it lacks, and the
    entry-wide keys go, so an options step that writes the node list loses
    nothing. An entry with no node list gets one: its light is the mesh
    state's node, named after the entry.
    """
    opts = dict(entry.options)
    legacy = {key: opts.pop(key) for key in LEGACY_ENTRY_WIDE_SETTINGS if key in opts}
    nodes = opts.get(CONF_NODES) or [
        {
            CONF_NODE_ADDRESS: entry.data[CONF_MESH]["node_address"],
            CONF_NAME: entry.title,
        }
    ]
    opts[CONF_NODES] = [{**legacy, **node} for node in nodes]
    return opts


def options_without(
    entry: ConfigEntry, removed: list[dict], remaining: list[dict]
) -> dict:
    """The entry's options with *removed* lights dropped and their addresses retired.

    Removing a light from Home Assistant leaves it on the mesh at its
    addresses, so they are kept out of every later allocation.
    """
    retired = set(entry.options.get(CONF_RETIRED_ADDRESSES, []))
    for node in removed:
        primary = node[CONF_NODE_ADDRESS]
        count = node.get(CONF_NUM_ELEMENTS) or ELEMENTS_PER_NODE
        retired.update(range(primary, primary + max(1, count)))
    return {
        **entry.options,
        CONF_NODES: remaining,
        CONF_RETIRED_ADDRESSES: sorted(retired),
    }


def nodes_from_entry(entry: ConfigEntry) -> list[GodoxNode]:
    """Build the node list from the entry's options.

    Every setting is the node's own (``async_migrate_entry`` moved the
    entry-wide ones in), else the hard default.
    """
    return [
        GodoxNode(
            address=node[CONF_NODE_ADDRESS],
            name=node.get(CONF_NAME) or entry.title,
            model=node.get(CONF_MODEL),
            radio_id=node.get(CONF_RADIO_ID),
            readback=bool(node.get(CONF_READBACK, False)),
            poll_cct=bool(node.get(CONF_POLL_CCT, True)),
            poll_brightness=bool(node.get(CONF_POLL_BRIGHTNESS, True)),
            power_commands=bool(node.get(CONF_POWER_COMMANDS, False)),
            power_on_first=bool(node.get(CONF_POWER_ON_FIRST, False)),
            use_xy=bool(node.get(CONF_USE_XY, False)),
            poll_interval=int(node.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL)),
            read_battery=bool(node.get(CONF_READ_BATTERY, True)),
            battery_interval=int(node.get(CONF_BATTERY_INTERVAL, DEFAULT_BATTERY_INTERVAL)),
        )
        for node in entry.options.get(CONF_NODES, [])
    ]
