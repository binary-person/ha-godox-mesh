"""Config and options flows for the Godox Bluetooth Mesh integration."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

import voluptuous as vol
from ._lib import MeshState
from ._lib.config_session import ConfigSession
from ._lib.provisioning import ProvisioningSession

from homeassistant.components.bluetooth import (
    BluetoothScanningMode,
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
    async_last_service_info,
    async_process_advertisements,
)
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import selector

from .ble import HomeAssistantBleakClient
from .entry_options import nodes_from_entry, options_without
from .capabilities import (
    GodoxCapabilities,
    capabilities_for_radio_id,
    known_models,
    radio_id_from_manufacturer_data,
)
from .const import (
    CONF_DEVICE_KEY,
    CONF_MESH,
    CONF_MESH_STATE_JSON,
    CONF_MODEL,
    CONF_NODE_ADDRESS,
    CONF_NUM_ELEMENTS,
    CONF_MAC,
    CONF_NODES,
    CONF_POLL_BRIGHTNESS,
    CONF_POWER_COMMANDS,
    CONF_POWER_ON_FIRST,
    CONF_POLL_CCT,
    CONF_POLL_INTERVAL,
    CONF_BATTERY_INTERVAL,
    CONF_READ_BATTERY,
    CONF_RADIO_ID,
    CONF_RETIRED_ADDRESSES,
    CONF_READBACK,
    CONF_USE_XY,
    DEFAULT_NODE_ADDRESS,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_BATTERY_INTERVAL,
    MAX_BATTERY_INTERVAL,
    MIN_BATTERY_INTERVAL,
    DEFAULT_PROVISIONER_ADDRESS,
    DISCOVERY_MODEL_WAIT_SECONDS,
    DOMAIN,
    ELEMENTS_PER_NODE,
    INTEGRATION_TITLE,
    GODOX_DEVICE_NAME,
    GODOX_NAME_HINTS,
    MAX_POLL_INTERVAL,
    MESH_PROVISIONING_SERVICE_UUID,
    PROVISION_STAGE_SECONDS,
    MIN_POLL_INTERVAL,
)
from .mesh_state_input import (
    InvalidMeshState,
    mesh_state_to_dict,
    parse_mesh_state,
)

_T = TypeVar("_T")
_LOGGER = logging.getLogger(__name__)

# Leave room above anything the Godox app may have already burned into the
# node's replay protection list. Sequence numbers are 24-bit and cheap; a light
# that ignores commands because of a stale counter is the single most confusing
# failure this integration has.
PROVISIONED_SEQUENCE_FLOOR = 300_000


def _model_name(
    service_info: BluetoothServiceInfoBleak, radio_id: str | None = None
) -> str:
    """The product name for a discovered device, or the best available label.

    Every Godox mesh light advertises the same device name, ``GD_LED``, so it
    identifies nothing. The model id is in the advertisement, so prefer the
    product name and keep the advertised name only as a fallback.

    Pass ``radio_id`` to name the device from a model the user *chose* rather
    than one detected from the advertisement -- the advertisement does not carry
    the model id on every Bluetooth stack, so a provisioned light is often named
    from the picker instead.
    """
    radio_id = radio_id or radio_id_from_manufacturer_data(
        service_info.manufacturer_data
    )
    if radio_id:
        name = capabilities_for_radio_id(radio_id).name
        if name:
            return name
    # Home Assistant reports an advert without a local name as its address.
    if service_info.name and service_info.name != service_info.address:
        return service_info.name
    return service_info.address


#: What a light is called when it advertised neither a model id nor a name.
UNNAMED_LIGHT = "Godox light"


def _display_name(
    service_info: BluetoothServiceInfoBleak, radio_id: str | None = None
) -> str:
    """A label that stays unique when two lights are the same model.

    Two SL200III Bis would otherwise produce two identical discovery cards, so
    the last four hex digits of the address are appended -- enough to tell them
    apart, and short enough to read. A device that advertised neither a model
    id nor a name is labelled ``UNNAMED_LIGHT`` with the same suffix, rather
    than by its bare address.
    """
    name = _model_name(service_info, radio_id)
    if name == service_info.address:
        # Neither a model id nor a name: still a light, not a MAC.
        name = UNNAMED_LIGHT
    suffix = service_info.address.replace(":", "").replace("-", "")[-4:].upper()
    return f"{name} ({suffix})" if suffix else name


def _detected_radio_id(service_info: BluetoothServiceInfoBleak | None) -> str | None:
    """The model id a light advertises, when it is one this build knows.

    Godox puts the model id in its manufacturer data, so in the common case the
    user does not have to identify their light at all -- and this works for any
    of the mesh models, not a list someone maintains by hand. An unknown or
    absent id just leaves the picker empty.
    """
    if service_info is None:
        return None
    radio_id = radio_id_from_manufacturer_data(service_info.manufacturer_data)
    return radio_id if radio_id in known_models() else None


# The model step's text names the range an unset model gets.
# derives-from: custom_components/godox_mesh/capabilities.py::DEFAULT_CAPABILITIES @791d2bc418
def _model_form_fields(suggested: str | None) -> dict:
    """Schema for the model picker, pre-filling a detected model when there is one.

    ``default=`` does NOT pre-fill a rendered form -- it only supplies a value at
    validation time when the key is absent. Populating the field the user sees
    requires ``suggested_value``.
    """
    field = (
        vol.Optional(CONF_RADIO_ID, description={"suggested_value": suggested})
        if suggested
        else vol.Optional(CONF_RADIO_ID)
    )
    return {field: _model_selector()}


def _model_detection_note(detected: str | None) -> str:
    """Say so when the model came from the advertisement, rather than the user."""
    caps = capabilities_for_radio_id(detected) if detected else None
    if caps and caps.name:
        return (
            f"This light identifies itself as a **{caps.name}**, which is "
            "already selected below. Change it only if that is wrong.\n\n"
        )
    return ""


#: Form sections of the per-light settings, in display order.
SECTION_POWER = "switching"
SECTION_READBACK = "reading"
SECTION_COLOUR = "colour"

OFF_BY_BRIGHTNESS = "brightness"
OFF_BY_POWER = "power"


# The settings text in strings.json (and translations/en.json) restates
# conclusions, and JSON strings cannot carry markers (hassfest), so each helper
# below that renders a group of fields carries the markers for the text shown
# with those fields.


# ``power_commands`` / ``off_method``: off as 0 % is visible to a poll on a light
# that reports brightness (PW-07, RB-11), panel changes only on some families
# (ST-09); power is in no record (RB-10, ST-09); FE 01 is not saved, so on many
# models the light comes back on after a power cut (ST-05), and where the
# firmware boots on it is shown on again when it returns from unavailable,
# which needs a reading on (_availability_changed).
# derives-from: custom_components/godox_mesh/light.py::GodoxLight._availability_changed @df7601e136
# derives-from: PW-07 @285f8b8b60
# derives-from: RB-10 @f671c98ed2
# derives-from: RB-11 @f2ffe05ab7
# derives-from: ST-09 @bd6bfb9617
# derives-from: ST-05 @a965c71b40
def _switching_fields(*, power_commands: bool, power_on_first: bool) -> dict[Any, Any]:
    """The *Switching off and on* section: how off is sent, and power-on first."""
    return {
        vol.Required(
            CONF_POWER_COMMANDS,
            default=OFF_BY_POWER if power_commands else OFF_BY_BRIGHTNESS,
        ): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=[OFF_BY_BRIGHTNESS, OFF_BY_POWER],
                translation_key="off_method",
                mode=selector.SelectSelectorMode.LIST,
            )
        ),
        vol.Required(CONF_POWER_ON_FIRST, default=power_on_first): bool,
    }


# ``readback``: brightness, colour temperature and the older-frame effect are
# read (FX-05); colour, gel and newer-frame effect records are not decoded,
# only the gel echo's brightness is taken (ST-08, RB-15); what a light writes
# depends on its family, and some write nothing (ST-09, RB-12). The section's
# text says availability needs a reading on (GodoxRuntimeData.note_poll).
# derives-from: custom_components/godox_mesh/models.py::GodoxRuntimeData.note_poll @26c053e4e9
# derives-from: RB-15 @04e611381f
# ``poll_cct``: some lights' record does not follow a panel colour-temperature
# change -- stale or constant (RB-16).
# derives-from: FX-05 @9cdb501975
# derives-from: ST-08 @985732b5ab
# derives-from: ST-09 @bd6bfb9617
# derives-from: RB-12 @b8b0a99040
# derives-from: RB-16 @678520a107
def _reading_fields(
    caps: GodoxCapabilities,
    *,
    readback: bool,
    poll_interval: int,
    poll_brightness: bool,
    poll_cct: bool,
) -> dict[Any, Any]:
    """The state-reading fields of *Reading the light*."""
    reading: dict[Any, Any] = {
        vol.Required(CONF_READBACK, default=readback): bool,
        vol.Required(
            CONF_POLL_INTERVAL,
            default=poll_interval,
            description={"suggested_value": poll_interval},
        ): selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=MIN_POLL_INTERVAL,
                max=MAX_POLL_INTERVAL,
                step=1,
                unit_of_measurement="s",
                mode=selector.NumberSelectorMode.BOX,
            )
        ),
        vol.Required(CONF_POLL_BRIGHTNESS, default=poll_brightness): bool,
    }
    if caps.supports_cct:
        reading[vol.Required(CONF_POLL_CCT, default=poll_cct)] = bool
    return reading


# ``read_battery``: the light writes its battery record itself on the battery
# models whose firmware was read (ST-08); it has only been read from mains
# lights, which answer the chip's boot record, 100 % (the live records).
# derives-from: ST-08 @985732b5ab
# derives-from: docs/live/sl60iibi.md#the-records @eb24704de8
def _battery_fields(*, read_battery: bool, battery_interval: int) -> dict[Any, Any]:
    """The battery fields of *Reading the light*, for a model with a battery."""
    return {
        vol.Required(CONF_READ_BATTERY, default=read_battery): bool,
        vol.Required(
            CONF_BATTERY_INTERVAL,
            default=battery_interval,
            description={"suggested_value": battery_interval},
        ): selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=MIN_BATTERY_INTERVAL,
                max=MAX_BATTERY_INTERVAL,
                step=1,
                unit_of_measurement="s",
                mode=selector.NumberSelectorMode.BOX,
            )
        ),
    }


# The colour section's text says x/y replaces hue/saturation and channels.
# derives-from: custom_components/godox_mesh/capabilities.py::GodoxCapabilities.color_modes_for @b361fc423e
def _light_settings_fields(
    caps: GodoxCapabilities,
    *,
    readback: bool,
    poll_cct: bool,
    poll_brightness: bool,
    poll_interval: int,
    use_xy: bool | None = None,
    power_commands: bool = False,
    power_on_first: bool = False,
    read_battery: bool = True,
    battery_interval: int = DEFAULT_BATTERY_INTERVAL,
) -> dict:
    """Schema for the per-light settings, in three sections.

    *Switching off and on* says how off is sent and whether a turn-on also sends
    power-on; *Reading the light's state* holds readback and what it includes;
    *Colour controls* appears only where a model has a choice (CIE xy, after
    setup). Colour-temperature polling is offered only for colour-temperature
    models. Defaults pre-fill the rendered form.
    """
    switching = _switching_fields(
        power_commands=power_commands, power_on_first=power_on_first
    )
    reading = _reading_fields(
        caps,
        readback=readback,
        poll_interval=poll_interval,
        poll_brightness=poll_brightness,
        poll_cct=poll_cct,
    )
    if caps.has_battery:
        reading.update(
            _battery_fields(read_battery=read_battery, battery_interval=battery_interval)
        )
    # No default on a section itself: the frontend takes a section's own
    # default over its fields' defaults, so ``default={}`` rendered every field
    # empty. A section left out of the input is filled in by
    # _light_settings_from_input instead.
    fields: dict[Any, Any] = {
        vol.Optional(SECTION_POWER): section(vol.Schema(switching), {"collapsed": False}),
        vol.Optional(SECTION_READBACK): section(vol.Schema(reading), {"collapsed": False}),
    }
    if use_xy is not None and caps.supports_xy:
        fields[vol.Optional(SECTION_COLOUR)] = section(
            vol.Schema({vol.Required(CONF_USE_XY, default=use_xy): bool}),
            {"collapsed": True},
        )
    return fields


def _light_settings_from_input(
    fields: dict[Any, Any], user_input: dict[str, Any]
) -> dict[str, Any]:
    """Flatten a settings form's sections into the node's stored keys.

    A section the input leaves out takes its fields' defaults from *fields*,
    the schema the form was shown with.
    """
    user_input = dict(user_input)
    for key, value in fields.items():
        if isinstance(value, section) and str(key) not in user_input:
            user_input[str(key)] = value.schema({})
    flat: dict[str, Any] = {}
    for key, value in user_input.items():
        if isinstance(value, dict):
            flat.update(value)
        else:
            flat[key] = value
    settings: dict[str, Any] = {}
    for key in (
        CONF_READBACK,
        CONF_POLL_CCT,
        CONF_POLL_BRIGHTNESS,
        CONF_USE_XY,
        CONF_POWER_ON_FIRST,
        CONF_READ_BATTERY,
    ):
        if key in flat:
            settings[key] = bool(flat[key])
    if CONF_POWER_COMMANDS in flat:
        value = flat[CONF_POWER_COMMANDS]
        settings[CONF_POWER_COMMANDS] = value == OFF_BY_POWER if isinstance(value, str) else bool(value)
    if CONF_POLL_INTERVAL in flat:
        settings[CONF_POLL_INTERVAL] = int(flat[CONF_POLL_INTERVAL])
    if CONF_BATTERY_INTERVAL in flat:
        settings[CONF_BATTERY_INTERVAL] = int(flat[CONF_BATTERY_INTERVAL])
    return settings


def _model_note(caps: GodoxCapabilities) -> str:
    """A model's known quirk, for the settings step, or empty when none.

    This is why the settings step is a *second* form: a Home Assistant form is
    static once shown, so the readback/CCT defaults and this note can only
    reflect the model once it has been picked and submitted.
    """
    if caps.note and caps.name:
        return f"\n\n**{caps.name}:** {caps.note}"
    return ""


def _looks_like_godox(service_info: BluetoothServiceInfoBleak) -> bool:
    """Return whether an advertisement looks like a Godox mesh light.

    Ordered by how much each signal is worth, and deliberately not a list of
    model names -- that only recognises models someone remembered to add, and
    there are 190 of them:

    1. Manufacturer data carrying a ``radioId`` this build knows.
    2. The device name Godox's own app filters on.
    3. A mesh service UUID plus a Godox-ish name, for a light whose model id is
       unknown to this build but which is still plainly one of theirs.
    """
    if radio_id_from_manufacturer_data(service_info.manufacturer_data) in known_models():
        return True
    name = (service_info.name or "").lower().replace(" ", "").replace("-", "")
    if name == GODOX_DEVICE_NAME.replace("_", ""):
        return True
    return any(hint in name for hint in GODOX_NAME_HINTS)




def _model_selector() -> selector.SelectSelector:
    """A searchable dropdown of every known model, keyed by radioId.

    The value stored is the radioId; the label is the product name. Leaving it
    unset is allowed and yields a safe default colour-temperature light.
    """
    options = [
        selector.SelectOptionDict(value=radio_id, label=f"{caps.name} ({radio_id})")
        for radio_id, caps in sorted(
            known_models().items(), key=lambda kv: (kv[1].name or "", kv[0])
        )
        if caps.name
    ]
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=options,
            mode=selector.SelectSelectorMode.DROPDOWN,
            custom_value=False,
        )
    )


#: The menu option that returns to the setup choices, offered on every step
#: they lead to: a config flow has no back button of its own.
BACK = "setup_method"


class GodoxConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Godox Bluetooth Mesh."""

    VERSION = 1
    MINOR_VERSION = 2

    def __init__(self) -> None:
        """Initialize the flow."""
        #: A light this flow provisioned whose application key is not bound
        #: yet: a retry binds it instead of provisioning again.
        self._provisioned: MeshState | None = None
        #: The provisioning stage running behind a progress screen.
        self._task: asyncio.Task[Any] | None = None
        #: The task whose progress screen has been shown.
        self._task_shown: asyncio.Task[Any] | None = None
        self._discovery: BluetoothServiceInfoBleak | None = None
        self._discovered: dict[str, BluetoothServiceInfoBleak] = {}
        self._address: str | None = None
        self._title: str | None = None
        self._state: MeshState | None = None
        #: The model picked on a model step, carried to the settings step that
        #: follows it (the settings form's defaults depend on it).
        self._pending_radio_id: str | None = None
        #: When joining an existing mesh: which entry, and the provisioned node
        #: waiting for its model on the join-model step.
        self._join_entry_id: str | None = None
        self._join_pending: dict[str, Any] | None = None

    def _loaded_meshes(self) -> list[ConfigEntry]:
        """Existing Godox mesh entries this light could be added to.

        Only loaded entries qualify -- joining one provisions the light over
        that entry's live proxy connection, which an unloaded entry does not
        have.
        """
        return [
            entry
            for entry in self.hass.config_entries.async_entries(DOMAIN)
            if entry.state is ConfigEntryState.LOADED
            and getattr(entry, "runtime_data", None) is not None
        ]

    def _mesh_by_id(self, entry_id: str | None) -> ConfigEntry | None:
        return next(
            (e for e in self._loaded_meshes() if e.entry_id == entry_id), None
        )

    def _configured_addresses(self) -> set[str]:
        """Every BLE address this integration already manages.

        Each entry's primary light plus every node provisioned onto it. A
        provisioned node keeps advertising the Mesh Proxy service -- that is how
        gateway failover finds it -- so without this it is re-discovered and
        offered as a new device even though it is already one of our lights. The
        primary is the entry's unique id, but a node's MAC is stored on the entry
        rather than as a unique id, so the framework's own dedupe misses it.
        """
        addresses: set[str] = set()
        for entry in self.hass.config_entries.async_entries(DOMAIN):
            if primary := entry.data.get(CONF_ADDRESS):
                addresses.add(primary)
            for node in entry.options.get(CONF_NODES, []):
                if mac := node.get(CONF_MAC):
                    addresses.add(mac)
        return addresses

    # -- discovery ---------------------------------------------------------

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle a device discovered over Bluetooth."""
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        # A light already provisioned as a node of an existing mesh keeps
        # advertising the proxy service; its MAC is on the entry, not the entry's
        # unique id, so the check above does not catch it. Ignore it rather than
        # offer a light we already manage as a new discovery.
        if discovery_info.address in self._configured_addresses():
            return self.async_abort(reason="already_configured")

        # Driving the light needs a GATT write, so an advertisement heard only
        # by a listen-only controller is no use.
        if not discovery_info.connectable:
            return self.async_abort(reason="not_connectable")

        discovery_info = await self._async_advert_with_model(discovery_info)
        self._discovery = discovery_info
        self._address = discovery_info.address
        self._title = _display_name(discovery_info)
        self.context["title_placeholders"] = {"name": self._title or INTEGRATION_TITLE}
        return await self.async_step_setup_method()

    async def _async_advert_with_model(
        self, service_info: BluetoothServiceInfoBleak
    ) -> BluetoothServiceInfoBleak:
        """Return an advert that carries the model id, waiting briefly for one.

        These lights alternate advert packets, and only one carries the
        manufacturer data with the ``radioId``; discovery often fires on the
        proxy-service packet, which has none, so the light would be named the
        bare ``GD_LED``. Home Assistant merges packets per address, so its stored
        advert may already have it; otherwise wait a short while for one that
        does. Falls back to what triggered discovery if none arrives.
        """
        if radio_id_from_manufacturer_data(service_info.manufacturer_data):
            return service_info
        merged = async_last_service_info(
            self.hass, service_info.address, connectable=service_info.connectable
        )
        if merged is not None and radio_id_from_manufacturer_data(
            merged.manufacturer_data
        ):
            return merged
        try:
            return await async_process_advertisements(
                self.hass,
                lambda info: radio_id_from_manufacturer_data(info.manufacturer_data)
                is not None,
                {"address": service_info.address, "connectable": service_info.connectable},
                BluetoothScanningMode.ACTIVE,
                DISCOVERY_MODEL_WAIT_SECONDS,
            )
        except Exception as err:  # noqa: BLE001
            # Best-effort naming: on timeout, or if the wait cannot run, keep the
            # advertised name rather than failing the discovery. The model is
            # picked in the flow regardless.
            _LOGGER.debug("no model-carrying advert for %s: %s", service_info.address, err)
            return service_info

    # The address field's text says how the gateway is chosen.
    # derives-from: custom_components/godox_mesh/gateway.py::async_select_gateway @b838985e92
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle a flow started from the UI: pick a device, then set it up."""
        # `flow_title` in strings.json is "{name}", and Home Assistant formats it
        # whenever it renders this flow -- including the device picker below,
        # which is shown before any device has been chosen. Without a value here
        # that render fails with a MISSING_VALUE translation error.
        self.context.setdefault("title_placeholders", {"name": INTEGRATION_TITLE})
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            await self.async_set_unique_id(address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            self._address = address
            # The picked advert may be the packet without the model id, as on
            # discovery, so wait for one that has it in the same way.
            self._discovery = await self._async_advert_with_model(
                self._discovered[address]
            )
            self._title = _display_name(self._discovery)
            self.context["title_placeholders"] = {
                "name": self._title or INTEGRATION_TITLE
            }
            return await self.async_step_setup_method()

        # Hide both other entries (by unique id) and any node already provisioned
        # onto a mesh -- a provisioned node still advertises, so it would
        # otherwise appear in the picker as a light to add again.
        current = self._async_current_ids(include_ignore=False)
        current |= self._configured_addresses()
        for service_info in async_discovered_service_info(self.hass, connectable=True):
            if service_info.address in current:
                continue
            self._discovered[service_info.address] = service_info

        if not self._discovered:
            return self.async_abort(reason="no_devices_found")

        # Likely Godox lights first, but never hide anything: a provisioned
        # mesh node does not always advertise a recognizable name.
        ordered = sorted(
            self._discovered.values(),
            key=lambda info: (not _looks_like_godox(info), _display_name(info)),
        )
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS): vol.In(
                        {
                            info.address: f"{_model_name(info)} ({info.address})"
                            for info in ordered
                        }
                    )
                }
            ),
        )

    # -- choosing how to get the keys --------------------------------------

    async def async_step_setup_method(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask whether the light is already provisioned or factory reset.

        A form rather than a menu, so the choice can be changed before
        submitting -- a menu commits on the first tap. Every step it leads to
        offers a way back here (``BACK``).
        """
        if user_input is not None:
            choice = user_input["setup_method"]
            if choice == "mesh_state":
                return await self.async_step_mesh_state()
            if choice == "join_existing":
                return await self.async_step_join_existing()
            return await self.async_step_provision()
        # Default to provisioning (the common case for a light being added);
        # "Add to an existing Godox mesh" only when one exists; pasting keys is
        # the advanced path, so it comes last.
        options = ["provision"]
        if self._loaded_meshes():
            options.append("join_existing")
        options.append("mesh_state")
        return self.async_show_form(
            step_id="setup_method",
            data_schema=vol.Schema(
                {
                    vol.Required("setup_method"): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=options,
                            mode=selector.SelectSelectorMode.LIST,
                            translation_key="setup_method",
                            custom_value=False,
                        )
                    )
                }
            ),
            description_placeholders={"name": self._title or ""},
        )

    async def async_step_mesh_state(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Paste existing keys, or go back to the setup choices."""
        return self.async_show_menu(
            step_id="mesh_state",
            menu_options=["mesh_state_paste", BACK],
            description_placeholders={"name": self._title or ""},
        )

    async def async_step_mesh_state_paste(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Accept the contents of an existing ``mesh_state.json``."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                state = parse_mesh_state(user_input[CONF_MESH_STATE_JSON])
            except InvalidMeshState as err:
                _LOGGER.debug("rejected pasted mesh state: %s", err)
                errors[CONF_MESH_STATE_JSON] = "invalid_mesh_state"
            else:
                return self._create_entry(state)

        return self.async_show_form(
            step_id="mesh_state_paste",
            data_schema=vol.Schema({vol.Required(CONF_MESH_STATE_JSON): str}),
            errors=errors,
            description_placeholders={"name": self._title or ""},
        )

    # -- provisioning a factory-reset light --------------------------------

    async def async_step_provision(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Say what provisioning does, then run it or go back."""
        return self.async_show_menu(
            step_id="provision",
            menu_options=["provision_start", BACK],
            description_placeholders={"name": self._title or ""},
        )

    async def async_step_provision_start(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Give the light this flow's network key, behind a progress screen.

        A light not in pairing mode is told apart at once, where Home Assistant
        has heard it advertise without the provisioning service, rather than
        after every connection attempt has run out. The stage is capped at
        ``PROVISION_STAGE_SECONDS``. On a failure the flow shows a screen that
        says what failed, with a retry and the way back.
        """
        if self._provisioned is not None:
            # The light already took this flow's network key: only the binding
            # is left, and provisioning again would find it no longer in
            # pairing mode.
            return await self.async_step_bind_start()
        if self._task is None:
            if not self._in_pairing_mode(self._address):
                return await self.async_step_not_pairing()
            self._task = self.hass.async_create_task(
                self._async_capped(self._async_provision_network())
            )
        if self._task_shown is not self._task or not self._task.done():
            # Shown at least once for each task: a step reached through
            # "progress done" is run with the input of the call that got
            # there, so finishing within the menu press would hand that press
            # on to the next form as its submission.
            self._task_shown = self._task
            return self.async_show_progress(
                step_id="provision_start",
                progress_action="provisioning",
                progress_task=self._task,
                description_placeholders={"name": self._title or ""},
            )
        task, self._task = self._task, None
        try:
            self._provisioned = task.result()
        except Exception as err:  # noqa: BLE001 - surfaced to the user
            _LOGGER.warning("provisioning %s failed: %s", self._address, err)
            return self.async_show_progress_done(next_step_id="provision_failed")
        return self.async_show_progress_done(next_step_id="bind_start")

    async def async_step_bind_start(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Bind the application key to the light, behind a progress screen."""
        if self._task is None:
            self._task = self.hass.async_create_task(
                self._async_capped(self._async_bind())
            )
        if self._task_shown is not self._task or not self._task.done():
            self._task_shown = self._task
            return self.async_show_progress(
                step_id="bind_start",
                progress_action="binding",
                progress_task=self._task,
                description_placeholders={"name": self._title or ""},
            )
        task, self._task = self._task, None
        try:
            self._state = task.result()
        except Exception as err:  # noqa: BLE001 - surfaced to the user
            _LOGGER.warning("binding the key on %s failed: %s", self._address, err)
            return self.async_show_progress_done(next_step_id="bind_failed")
        return self.async_show_progress_done(next_step_id="model")

    async def async_step_not_pairing(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The light is not advertising as unprovisioned: try again, or go back."""
        return self.async_show_menu(
            step_id="not_pairing",
            menu_options=["provision_start", BACK],
            description_placeholders={"name": self._title or ""},
        )

    async def async_step_provision_failed(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Provisioning failed: try again, or go back."""
        return self.async_show_menu(
            step_id="provision_failed",
            menu_options=["provision_start", BACK],
            description_placeholders={"name": self._title or ""},
        )

    async def async_step_bind_failed(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The light took the network key, not the application key: retry the binding, or go back."""
        return self.async_show_menu(
            step_id="bind_failed",
            menu_options=["provision_start", BACK],
            description_placeholders={"name": self._title or ""},
        )

    def _in_pairing_mode(self, address: str | None) -> bool:
        """Whether *address* may be advertising as unprovisioned.

        False only when Home Assistant holds an advert for it that lacks the
        provisioning service. Home Assistant merges the services it has seen
        from an address, so a light that was in pairing mode earlier in this
        session still passes; the stage's time cap is the backstop.
        """
        if address is None:
            return True
        info = async_last_service_info(self.hass, address, connectable=True)
        return info is None or MESH_PROVISIONING_SERVICE_UUID in info.service_uuids

    @staticmethod
    async def _async_capped(work: Awaitable[_T]) -> _T:
        """Run one provisioning stage, failing it after ``PROVISION_STAGE_SECONDS``."""
        async with asyncio.timeout(PROVISION_STAGE_SECONDS):
            return await work

    def _client_factory(self) -> Callable[[str], HomeAssistantBleakClient]:
        """Connections for provisioning, which never reuse a cached GATT table.

        A light's services change when it joins or leaves a mesh, and a stale
        table hides the provisioning characteristics entirely -- which is why
        provisioning a just-reset light could sit until it timed out.
        """
        name = self._title or self._address or ""

        def factory(_target: str) -> HomeAssistantBleakClient:
            return HomeAssistantBleakClient(
                self.hass, self._address or "", name, use_services_cache=False
            )

        return factory

    async def _async_provision_network(self) -> MeshState:
        """Run PB-GATT provisioning with fresh keys; nothing is bound yet."""
        assert self._address is not None
        session = ProvisioningSession(
            address=self._address,
            net_key=os.urandom(16),
            key_index=0,
            iv_index=0,
            unicast_address=DEFAULT_NODE_ADDRESS,
            provisioner_address=DEFAULT_PROVISIONER_ADDRESS,
            client_factory=self._client_factory(),
        )
        state = await session.run()
        return MeshState(
            network_key=state.network_key,
            app_key=os.urandom(16).hex(),
            device_key=state.device_key,
            device_address=self._address,
            provisioner_address=state.provisioner_address,
            node_address=state.node_address,
            sequence_number=state.sequence_number,
            iv_index=state.iv_index,
        )

    async def _async_bind(self) -> MeshState:
        """Push the application key and bind it to the vendor model.

        Until this succeeds the light knows the network key but nothing would
        respond to a light command.
        """
        assert self._address is not None and self._provisioned is not None
        return await ConfigSession(
            address=self._address,
            state=self._provisioned,
            client_factory=self._client_factory(),
        ).run()

    # -- joining an existing mesh ------------------------------------------

    async def async_step_join_existing(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Say what joining does, then do it or go back."""
        if not self._loaded_meshes():
            return self.async_abort(reason="no_existing_mesh")
        return self.async_show_menu(
            step_id="join_existing",
            menu_options=["join_start", BACK],
            description_placeholders={"name": self._title or ""},
        )

    async def async_step_join_start(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Provision this factory-reset light onto an existing Godox mesh.

        Unlike the provision step, this adds the light to a mesh already set up
        here -- same keys, same proxy connection -- rather than creating a new
        one. No new config entry results; the chosen entry gains a node. With
        more than one mesh, which one is asked first. As in provisioning, a
        light not in pairing mode is told apart at once, the work runs behind a
        progress screen capped at ``PROVISION_STAGE_SECONDS``, and a failure
        offers a retry and the way back.
        """
        meshes = self._loaded_meshes()
        if not meshes:
            return self.async_abort(reason="no_existing_mesh")
        if self._task is None:
            if user_input is None and len(meshes) > 1:
                return self.async_show_form(
                    step_id="join_start",
                    data_schema=vol.Schema(
                        {
                            vol.Required("mesh", default=meshes[0].entry_id): selector.SelectSelector(
                                selector.SelectSelectorConfig(
                                    options=[
                                        selector.SelectOptionDict(value=e.entry_id, label=e.title)
                                        for e in meshes
                                    ],
                                    mode=selector.SelectSelectorMode.LIST,
                                    custom_value=False,
                                )
                            )
                        }
                    ),
                    description_placeholders={"name": self._title or ""},
                )
            if not self._in_pairing_mode(self._address):
                return await self.async_step_join_not_pairing()
            entry = self._mesh_by_id((user_input or {}).get("mesh")) or meshes[0]
            self._join_entry_id = entry.entry_id
            node_address = _next_free_node_address(_occupied_addresses(entry))
            name = self._title or self._address or ""

            async def provision() -> dict[str, Any]:
                device_key, num_elements = await entry.runtime_data.link.async_provision_node(
                    self._address, node_address, name
                )
                return {
                    "node_address": node_address,
                    "device_key": device_key,
                    "num_elements": num_elements,
                }

            self._task = self.hass.async_create_task(self._async_capped(provision()))
        if self._task_shown is not self._task or not self._task.done():
            self._task_shown = self._task
            return self.async_show_progress(
                step_id="join_start",
                progress_action="provisioning",
                progress_task=self._task,
                description_placeholders={"name": self._title or ""},
            )
        task, self._task = self._task, None
        try:
            self._join_pending = task.result()
        except Exception as err:  # noqa: BLE001 - surfaced to the user
            _LOGGER.warning("provisioning %s onto an existing mesh failed: %s", self._address, err)
            return self.async_show_progress_done(next_step_id="join_failed")
        return self.async_show_progress_done(next_step_id="join_model")

    async def async_step_join_not_pairing(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The light is not advertising as unprovisioned: try again, or go back."""
        return self.async_show_menu(
            step_id="join_not_pairing",
            menu_options=["join_start", BACK],
            description_placeholders={"name": self._title or ""},
        )

    async def async_step_join_failed(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Adding the light failed: try again, or go back."""
        return self.async_show_menu(
            step_id="join_failed",
            menu_options=["join_start", BACK],
            description_placeholders={"name": self._title or ""},
        )

    async def async_step_join_model(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm the model of a light just joined to an existing mesh."""
        assert self._join_pending is not None
        detected = _detected_radio_id(self._discovery)
        if user_input is None:
            return self.async_show_form(
                step_id="join_model",
                data_schema=vol.Schema(_model_form_fields(detected)),
                description_placeholders={"detected": _model_detection_note(detected)},
            )
        self._pending_radio_id = user_input.get(CONF_RADIO_ID) or detected
        return await self.async_step_settings()

    def _complete_join(
        self, radio_id: str | None, settings: dict[str, Any]
    ) -> ConfigFlowResult:
        """Add the just-provisioned light to the existing mesh entry."""
        entry = self._mesh_by_id(self._join_entry_id)
        pending = self._join_pending
        assert entry is not None and pending is not None
        name = (
            _display_name(self._discovery, radio_id)
            if self._discovery is not None
            else (self._title or self._address or "")
        )
        nodes = list(entry.options.get(CONF_NODES, []))
        nodes.append(
            {
                CONF_NODE_ADDRESS: pending["node_address"],
                CONF_NAME: name,
                CONF_MODEL: None,
                CONF_RADIO_ID: radio_id,
                CONF_MAC: self._address,
                CONF_DEVICE_KEY: pending["device_key"],
                CONF_NUM_ELEMENTS: pending["num_elements"],
                **settings,
            }
        )
        self.hass.config_entries.async_update_entry(
            entry, options={**entry.options, CONF_NODES: nodes}
        )
        return self.async_abort(reason="added_to_existing")

    # -- entry creation ----------------------------------------------------

    def _create_entry(self, state: MeshState) -> ConfigFlowResult:
        """Stash the mesh state, then ask which model this is."""
        self._state = state
        return self._show_model_form()

    def _show_model_form(
        self, errors: dict[str, str] | None = None
    ) -> ConfigFlowResult:
        detected = _detected_radio_id(self._discovery)
        return self.async_show_form(
            step_id="model",
            data_schema=vol.Schema(_model_form_fields(detected)),
            errors=errors or {},
            description_placeholders={
                "name": self._title or "",
                "detected": _model_detection_note(detected),
            },
        )

    async def async_step_model(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Record the chosen model, then ask how its state should be read."""
        if user_input is None:
            return self._show_model_form()
        # Fall back to the detected model when the user leaves it as suggested,
        # matching the provision/join model steps.
        self._pending_radio_id = user_input.get(CONF_RADIO_ID) or _detected_radio_id(
            self._discovery
        )
        return await self.async_step_settings()

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Set readback/polling for the light, defaulted from the picked model.

        Shared by first-time setup and by joining an existing mesh; which one is
        in progress is told by whether a join is pending.
        """
        radio_id = self._pending_radio_id
        caps = capabilities_for_radio_id(radio_id)
        fields = _light_settings_fields(
            caps,
            readback=caps.readback_default,
            poll_cct=caps.poll_cct_default,
            poll_brightness=caps.poll_brightness_default,
            poll_interval=DEFAULT_POLL_INTERVAL,
        )
        if user_input is None:
            # Named from the model just picked, as the entry will be: the label
            # fixed at discovery is the bare address when the advert carried
            # neither a model id nor a name.
            if self._discovery is not None:
                name = _display_name(self._discovery, radio_id)
            else:
                name = self._title or self._address or ""
            return self.async_show_form(
                step_id="settings",
                data_schema=vol.Schema(fields),
                description_placeholders={"name": name, "note": _model_note(caps)},
            )
        settings = _light_settings_from_input(fields, user_input)
        if self._join_pending is not None:
            return self._complete_join(radio_id, settings)
        assert self._state is not None
        return self._finish_entry(self._state, radio_id, settings)

    def _finish_entry(
        self, state: MeshState, radio_id: str | None, settings: dict[str, Any]
    ) -> ConfigFlowResult:
        """Create the config entry from a validated mesh state and chosen model."""
        assert self._address is not None
        # Name from the model the user just picked, not the label fixed at
        # discovery: a Godox light advertises no useful name and often no model
        # id during provisioning, so without this the entry (and its primary
        # light) would keep the bare MAC even after a model was chosen.
        title = (
            _display_name(self._discovery, radio_id)
            if self._discovery is not None
            else (self._title or self._address)
        )
        return self.async_create_entry(
            title=title,
            data={
                CONF_ADDRESS: self._address,
                CONF_MESH: mesh_state_to_dict(
                    MeshState(
                        network_key=state.network_key,
                        app_key=state.app_key,
                        device_key=state.device_key,
                        device_address=state.device_address or self._address,
                        provisioner_address=state.provisioner_address,
                        node_address=state.node_address,
                        sequence_number=max(
                            state.sequence_number, PROVISIONED_SEQUENCE_FLOOR
                        ),
                        iv_index=state.iv_index,
                    )
                ),
            },
            options={
                CONF_NODES: [
                    {
                        CONF_NODE_ADDRESS: state.node_address,
                        CONF_NAME: title,
                        CONF_MODEL: None,
                        CONF_RADIO_ID: radio_id,
                        # What the light itself reported, so later nodes are
                        # allocated around its real span rather than a guess.
                        CONF_NUM_ELEMENTS: state.num_elements,
                        **settings,
                    }
                ]
            },
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: Any) -> GodoxOptionsFlow:
        """Return the options flow for managing mesh nodes."""
        return GodoxOptionsFlow()


class GodoxOptionsFlow(OptionsFlow):
    """Add and remove lights on an already-configured mesh network."""

    def __init__(self) -> None:
        """Initialize the options flow."""
        #: Carried between the provision step and the model step that follows it.
        self._pending_provision: dict[str, Any] | None = None
        #: The node whose model the change-model step is editing.
        self._model_node_address: int | None = None
        #: The model picked on a model step, carried to the node-settings step.
        self._pending_radio_id: str | None = None
        #: The node the reprovision flow is putting back into its slot.
        self._reprovision_address: int | None = None

    # The menu's text says how the gateway is chosen.
    # derives-from: custom_components/godox_mesh/gateway.py::async_select_gateway @b838985e92
    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the node management menu."""
        return self.async_show_menu(
            step_id="init",
            menu_options=[
                "provision_node",
                "change_model",
                "reprovision_node",
                "remove_node",
            ],
        )

    async def async_step_provision_node(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Provision a factory-reset light onto this mesh network.

        Mirrors the main setup flow: pick a device, then confirm its model on
        the next step so the name and colour-temperature range come out right,
        rather than asking for a name up front and dropping the model.
        """
        if self.config_entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")
        errors: dict[str, str] = {}
        taken = _occupied_addresses(self.config_entry)

        # Every light already on this entry is excluded. A provisioned light
        # advertises the proxy service rather than the provisioning service
        # filtered on below, but Home Assistant merges the service UUIDs it has
        # seen from an address, so a light provisioned moments ago still lists
        # the provisioning service.
        already_here = {self.config_entry.data.get(CONF_ADDRESS)} | {
            node[CONF_MAC]
            for node in self.config_entry.options.get(CONF_NODES, [])
            if node.get(CONF_MAC)
        }
        candidates = {
            service_info.address: service_info
            for service_info in async_discovered_service_info(
                self.hass, connectable=True
            )
            if MESH_PROVISIONING_SERVICE_UUID in service_info.service_uuids
            and service_info.address not in already_here
        }
        if not candidates:
            return self.async_abort(reason="no_unprovisioned_devices")

        if user_input is not None:
            node_address = _next_free_node_address(taken)
            link = self.config_entry.runtime_data.link
            service_info = candidates[user_input[CONF_ADDRESS]]
            override = user_input.get(CONF_NAME)
            log_name = override or _display_name(service_info)
            try:
                # Both stages in one call; capped as the setup flow caps each.
                async with asyncio.timeout(2 * PROVISION_STAGE_SECONDS):
                    device_key, num_elements = await link.async_provision_node(
                        user_input[CONF_ADDRESS], node_address, log_name
                    )
            except Exception as err:  # noqa: BLE001 - surfaced to the user
                _LOGGER.warning(
                    "provisioning %s onto the existing network failed: %s",
                    user_input[CONF_ADDRESS],
                    err,
                )
                errors["base"] = "provision_failed"
            else:
                self._pending_provision = {
                    "node_address": node_address,
                    "device_key": device_key,
                    "num_elements": num_elements,
                    "service_info": service_info,
                    "name_override": override,
                }
                return await self.async_step_provision_model()

        return self.async_show_form(
            step_id="provision_node",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS): vol.In(
                        {
                            info.address: f"{_model_name(info)} ({info.address})"
                            for info in candidates.values()
                        }
                    ),
                    vol.Optional(CONF_NAME): str,
                }
            ),
            errors=errors,
            description_placeholders={
                "node_address": f"0x{_next_free_node_address(taken):04X}"
            },
        )

    async def async_step_provision_model(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm the model of a light just provisioned onto the network."""
        pending = self._pending_provision
        assert pending is not None
        detected = _detected_radio_id(pending["service_info"])
        if user_input is None:
            return self.async_show_form(
                step_id="provision_model",
                data_schema=vol.Schema(_model_form_fields(detected)),
                description_placeholders={"detected": _model_detection_note(detected)},
            )
        # Fall back to the detected model when the user leaves it as suggested,
        # so accepting the auto-detected light does not depend on the frontend
        # echoing the suggested value back.
        self._pending_radio_id = user_input.get(CONF_RADIO_ID) or detected
        return await self.async_step_node_settings()

    def _complete_provision(
        self, radio_id: str | None, settings: dict[str, Any]
    ) -> ConfigFlowResult:
        """Add the just-provisioned node to this entry with its settings."""
        pending = self._pending_provision
        assert pending is not None
        service_info = pending["service_info"]
        name = pending["name_override"] or _display_name(service_info, radio_id)
        nodes = list(self.config_entry.options.get(CONF_NODES, []))
        nodes.append(
            {
                CONF_NODE_ADDRESS: pending["node_address"],
                CONF_NAME: name,
                CONF_MODEL: None,
                CONF_RADIO_ID: radio_id,
                CONF_MAC: service_info.address,
                CONF_DEVICE_KEY: pending["device_key"],
                CONF_NUM_ELEMENTS: pending["num_elements"],
                **settings,
            }
        )
        return self.async_create_entry(data={**self.config_entry.options, CONF_NODES: nodes})

    async def async_step_node_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Set readback/polling for a node, defaulted from the picked model.

        Shared by provisioning a new node and by re-configuring an existing one;
        which is in progress is told by whether a provision is pending. ``use_xy``
        is offered only when re-configuring an xy-capable model -- provisioning
        does not know the model well enough yet to place a colour-meter control.
        """
        radio_id = self._pending_radio_id
        caps = capabilities_for_radio_id(radio_id)
        provisioning = self._pending_provision is not None
        if provisioning:
            pending = self._pending_provision
            assert pending is not None
            name = pending["name_override"] or _display_name(
                pending["service_info"], radio_id
            )
            readback = caps.readback_default
            poll_cct = caps.poll_cct_default
            poll_brightness = caps.poll_brightness_default
            poll_interval = DEFAULT_POLL_INTERVAL
            use_xy: bool | None = None
            power_commands = False
            power_on_first = False
            read_battery = True
            battery_interval = DEFAULT_BATTERY_INTERVAL
        else:
            node = self._model_node()
            # From the stored options, not the runtime data: the entry may
            # be retrying setup, with no runtime data, and still configurable.
            current = next(
                (
                    n
                    for n in nodes_from_entry(self.config_entry)
                    if n.address == self._model_node_address
                ),
                None,
            )
            name = node[CONF_NAME]
            readback = current.readback if current else caps.readback_default
            poll_cct = current.poll_cct if current else caps.poll_cct_default
            poll_brightness = (
                current.poll_brightness
                if current
                else caps.poll_brightness_default
            )
            power_commands = current.power_commands if current else False
            power_on_first = current.power_on_first if current else False
            read_battery = current.read_battery if current else True
            battery_interval = (
                current.battery_interval if current else DEFAULT_BATTERY_INTERVAL
            )
            poll_interval = (
                current.poll_interval if current else DEFAULT_POLL_INTERVAL
            )
            use_xy = (
                (current.use_xy if current else False)
                if caps.supports_xy
                else None
            )
        fields = _light_settings_fields(
            caps,
            readback=readback,
            poll_cct=poll_cct,
            poll_brightness=poll_brightness,
            poll_interval=poll_interval,
            use_xy=use_xy,
            power_commands=power_commands,
            power_on_first=power_on_first,
            read_battery=read_battery,
            battery_interval=battery_interval,
        )
        if user_input is None:
            return self.async_show_form(
                step_id="node_settings",
                data_schema=vol.Schema(fields),
                description_placeholders={"name": name, "note": _model_note(caps)},
            )
        settings = _light_settings_from_input(fields, user_input)
        if provisioning:
            return self._complete_provision(radio_id, settings)
        return self._complete_set_model(radio_id, settings)

    def _model_node(self) -> dict[str, Any]:
        """The node dict the change-model flow is editing."""
        return next(
            n
            for n in self.config_entry.options.get(CONF_NODES, [])
            if n[CONF_NODE_ADDRESS] == self._model_node_address
        )

    async def async_step_change_model(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Correct which model a light is, without removing and re-adding it."""
        nodes = list(self.config_entry.options.get(CONF_NODES, []))
        if not nodes:
            return self.async_abort(reason="no_nodes")
        if len(nodes) == 1:
            self._model_node_address = nodes[0][CONF_NODE_ADDRESS]
            return await self.async_step_set_model()
        if user_input is not None:
            self._model_node_address = int(user_input[CONF_NODES])
            return await self.async_step_set_model()
        return self.async_show_form(
            step_id="change_model",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_NODES): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            mode=selector.SelectSelectorMode.LIST,
                            options=[
                                selector.SelectOptionDict(
                                    value=str(node[CONF_NODE_ADDRESS]),
                                    label=(
                                        f"{node[CONF_NAME]} "
                                        f"(0x{node[CONF_NODE_ADDRESS]:04X})"
                                    ),
                                )
                                for node in nodes
                            ],
                        )
                    )
                }
            ),
        )

    async def async_step_set_model(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick a node's model, then its readback/polling; re-resolves on reload."""
        node = self._model_node()
        if user_input is None:
            return self.async_show_form(
                step_id="set_model",
                data_schema=vol.Schema(_model_form_fields(node.get(CONF_RADIO_ID))),
                description_placeholders={"name": node[CONF_NAME], "detected": ""},
            )
        # No fall-back to a detected model here: this is a manual correction, and
        # leaving it blank is a deliberate "treat as a standard light".
        self._pending_radio_id = user_input.get(CONF_RADIO_ID)
        return await self.async_step_node_settings()

    def _complete_set_model(
        self, radio_id: str | None, settings: dict[str, Any]
    ) -> ConfigFlowResult:
        """Write the picked model and settings onto the node being configured."""
        nodes = list(self.config_entry.options.get(CONF_NODES, []))
        node = next(
            n for n in nodes if n[CONF_NODE_ADDRESS] == self._model_node_address
        )
        node[CONF_RADIO_ID] = radio_id
        node.update(settings)
        return self.async_create_entry(data={**self.config_entry.options, CONF_NODES: nodes})

    async def async_step_reprovision_node(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick a factory-reset light to put back into its slot on this mesh."""
        if self.config_entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")
        nodes = list(self.config_entry.options.get(CONF_NODES, []))
        if not nodes:
            return self.async_abort(reason="no_nodes")
        if len(nodes) == 1:
            self._reprovision_address = nodes[0][CONF_NODE_ADDRESS]
            return await self.async_step_reprovision_device()
        if user_input is not None:
            self._reprovision_address = int(user_input[CONF_NODES])
            return await self.async_step_reprovision_device()
        return self.async_show_form(
            step_id="reprovision_node",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_NODES): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            mode=selector.SelectSelectorMode.LIST,
                            options=[
                                selector.SelectOptionDict(
                                    value=str(node[CONF_NODE_ADDRESS]),
                                    label=(
                                        f"{node[CONF_NAME]} "
                                        f"(0x{node[CONF_NODE_ADDRESS]:04X})"
                                    ),
                                )
                                for node in nodes
                            ],
                        )
                    )
                }
            ),
        )

    async def async_step_reprovision_device(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Provision the reset light at its old address with this mesh's keys.

        The unicast address is what entity and device ids are built from, so
        keeping it keeps the light's entities, name and settings. Only the
        device key is new: provisioning generates it, and the old one died with
        the reset. The primary light keeps its device key in the entry's mesh
        data rather than in its node, so that is where it is replaced.
        """
        node_address = self._reprovision_address
        assert node_address is not None
        nodes = list(self.config_entry.options.get(CONF_NODES, []))
        node = next(n for n in nodes if n[CONF_NODE_ADDRESS] == node_address)
        mesh = dict(self.config_entry.data[CONF_MESH])
        is_primary = node_address == mesh.get("node_address")
        known_mac = (
            self.config_entry.data.get(CONF_ADDRESS) if is_primary else node.get(CONF_MAC)
        )
        candidates = {
            service_info.address: service_info
            for service_info in async_discovered_service_info(
                self.hass, connectable=True
            )
            if MESH_PROVISIONING_SERVICE_UUID in service_info.service_uuids
        }
        if not candidates:
            return self.async_abort(reason="no_unprovisioned_devices")

        errors: dict[str, str] = {}
        if user_input is not None:
            target = user_input[CONF_ADDRESS]
            link = self.config_entry.runtime_data.link
            try:
                # Both stages in one call; capped as the setup flow caps each.
                async with asyncio.timeout(2 * PROVISION_STAGE_SECONDS):
                    device_key, num_elements = await link.async_provision_node(
                        target, node_address, node[CONF_NAME]
                    )
            except Exception as err:  # noqa: BLE001 - surfaced to the user
                _LOGGER.warning(
                    "reprovisioning %s as 0x%04x failed: %s", target, node_address, err
                )
                errors["base"] = "provision_failed"
            else:
                node[CONF_NUM_ELEMENTS] = num_elements
                options = {**self.config_entry.options, CONF_NODES: nodes}
                if is_primary:
                    # Data and options in one update, so the entry reloads once.
                    mesh["device_key"] = device_key
                    mesh["device_address"] = target
                    self.hass.config_entries.async_update_entry(
                        self.config_entry,
                        data={
                            **self.config_entry.data,
                            CONF_ADDRESS: target,
                            CONF_MESH: mesh,
                        },
                        options=options,
                    )
                    return self.async_abort(reason="reprovisioned")
                node[CONF_DEVICE_KEY] = device_key
                node[CONF_MAC] = target
                return self.async_create_entry(data=options)

        default = known_mac if known_mac in candidates else next(iter(candidates))
        return self.async_show_form(
            step_id="reprovision_device",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS, default=default): vol.In(
                        {
                            info.address: f"{_model_name(info)} ({info.address})"
                            for info in candidates.values()
                        }
                    ),
                }
            ),
            errors=errors,
            description_placeholders={
                "name": node[CONF_NAME],
                "node_address": f"0x{node_address:04X}",
            },
        )

    async def async_step_remove_node(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Remove a light from this mesh network."""
        nodes = list(self.config_entry.options.get(CONF_NODES, []))

        errors: dict[str, str] = {}
        if user_input is not None:
            removed = {int(value) for value in user_input[CONF_NODES]}
            remaining = [
                node for node in nodes if node[CONF_NODE_ADDRESS] not in removed
            ]
            if not remaining:
                # An entry with no lights is a mesh connection to nothing.
                # Deleting the integration is the way to remove the last one.
                errors[CONF_NODES] = "cannot_remove_all"
            else:
                removed_nodes = [
                    node for node in nodes if node[CONF_NODE_ADDRESS] in removed
                ]
                return self.async_create_entry(
                    data=options_without(self.config_entry, removed_nodes, remaining)
                )

        if not nodes:
            return self.async_abort(reason="no_nodes")

        return self.async_show_form(
            step_id="remove_node",
            errors=errors,
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_NODES): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            multiple=True,
                            mode=selector.SelectSelectorMode.LIST,
                            options=[
                                selector.SelectOptionDict(
                                    value=str(node[CONF_NODE_ADDRESS]),
                                    label=(
                                        f"{node[CONF_NAME]} "
                                        f"(0x{node[CONF_NODE_ADDRESS]:04X})"
                                    ),
                                )
                                for node in nodes
                            ],
                        )
                    )
                }
            ),
        )


def _occupied_addresses(entry: ConfigEntry) -> set[int]:
    """Every unicast address the mesh of *entry* may be using, elements included.

    A node holds one address per element, and only its *primary* address is
    stored as the node address -- so a set of node addresses alone understates
    what is taken, and a new light can land on an existing light's element.
    Each node's element count comes from its own Provisioning Capabilities PDU
    where it is known, falling back to ``ELEMENTS_PER_NODE``. The provisioner's
    own address and the addresses of lights removed from Home Assistant, which
    stay on the mesh, are taken too.
    """
    taken: set[int] = {
        entry.data[CONF_MESH].get("provisioner_address", DEFAULT_PROVISIONER_ADDRESS)
    }
    taken.update(entry.options.get(CONF_RETIRED_ADDRESSES, []))
    for node in entry.options.get(CONF_NODES, []):
        primary = node[CONF_NODE_ADDRESS]
        count = node.get(CONF_NUM_ELEMENTS) or ELEMENTS_PER_NODE
        taken.update(range(primary, primary + max(1, count)))
    return taken


def _next_free_node_address(
    taken: set[int], num_elements: int = ELEMENTS_PER_NODE
) -> int:
    """Return the next free primary unicast address for a new node.

    A light occupies one address per element, so the allocator must skip past
    all of them: the provisioner holds 0x0001, a two-element light 0x0002 and
    0x0003, the next light 0x0004, and so on.

    *num_elements* is how many the **new** node will need. Its real count is
    only known once provisioning reaches the Capabilities PDU, which is after
    the address has to be chosen, so this is the conservative default; the
    actual count is recorded afterwards so later allocations are exact.
    """
    span = max(1, num_elements)
    candidate = DEFAULT_NODE_ADDRESS
    while any(candidate + offset in taken for offset in range(span)):
        candidate += span
    return candidate
