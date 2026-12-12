"""The Matter Lock Events integration."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.components.matter.helpers import get_matter
from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.typing import ConfigType

from .const import CONF_USER_NAMES, DOMAIN, SERVICE_REFRESH_USERS
from .coordinator import MatterLockEventsManager

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.EVENT]

CONFIG_SCHEMA = vol.Schema(
    {DOMAIN: vol.Schema({})},
    extra=vol.ALLOW_EXTRA,
)

type MatterLockEventsConfigEntry = ConfigEntry[MatterLockEventsManager]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up Matter Lock Events from YAML (optional auto-import)."""
    if DOMAIN not in config:
        return True

    if not hass.config_entries.async_entries(DOMAIN):
        hass.async_create_task(
            hass.config_entries.flow.async_init(
                DOMAIN,
                context={"source": SOURCE_IMPORT},
                data={},
            )
        )
    return True


async def async_setup_entry(
    hass: HomeAssistant, entry: MatterLockEventsConfigEntry
) -> bool:
    """Set up Matter Lock Events from a config entry."""
    try:
        matter_adapter = get_matter(hass)
    except IndexError as err:
        raise ConfigEntryNotReady("Matter integration is not loaded yet") from err

    matter_client = matter_adapter.matter_client
    if matter_client is None or matter_client.server_info is None:
        raise ConfigEntryNotReady("Matter client is not connected yet")

    overrides: dict[tuple[int, int], str] = {}
    raw_overrides = entry.options.get(CONF_USER_NAMES)
    if isinstance(raw_overrides, dict):
        for key, val in raw_overrides.items():
            name = str(val).strip()
            if not name or ":" not in str(key):
                continue
            nid_s, uid_s = str(key).split(":", 1)
            try:
                overrides[(int(nid_s), int(uid_s))] = name
            except ValueError:
                continue

    manager = MatterLockEventsManager(hass, matter_client, overrides)
    locks = manager.discover_locks()
    if not locks:
        _LOGGER.warning(
            "No Matter DoorLock devices found yet; will retry setup"
        )
        raise ConfigEntryNotReady("No Matter DoorLock nodes discovered yet")

    entry.runtime_data = manager
    manager.start()

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Clean up any legacy standalone devices previously owned by this integration
    dev_reg = dr.async_get(hass)
    for old_dev in list(dr.async_entries_for_config_entry(dev_reg, entry.entry_id)):
        dev_reg.async_remove_device(old_dev.id)

    if not hass.services.has_service(DOMAIN, SERVICE_REFRESH_USERS):
        async def _handle_refresh_users(call: ServiceCall) -> dict[str, Any]:
            all_nodes: dict[str, Any] = {}
            for loaded_entry in hass.config_entries.async_loaded_entries(DOMAIN):
                mgr: MatterLockEventsManager = loaded_entry.runtime_data
                fabrics = await mgr.async_refresh_fabrics()
                users = await mgr.async_refresh_users()
                for nid in sorted(set(users.keys()) | set(fabrics.keys())):
                    all_nodes[str(nid)] = {
                        "fabrics": {
                            str(fidx): finfo
                            for fidx, finfo in fabrics.get(nid, {}).items()
                        },
                        "users": {
                            str(uidx): uinfo
                            for uidx, uinfo in users.get(nid, {}).items()
                        },
                    }
            return {"nodes": all_nodes}

        hass.services.async_register(
            DOMAIN,
            SERVICE_REFRESH_USERS,
            _handle_refresh_users,
            supports_response=SupportsResponse.OPTIONAL,
        )

    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: MatterLockEventsConfigEntry
) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        entry.runtime_data.stop()
        if not hass.config_entries.async_loaded_entries(DOMAIN):
            hass.services.async_remove(DOMAIN, SERVICE_REFRESH_USERS)
    return unload_ok
