"""Config flow for Matter Lock Events."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import TextSelector

from .const import CONF_USER_NAMES, DOMAIN
from .coordinator import MatterLockEventsManager


class MatterLockEventsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Matter Lock Events."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()

        if user_input is not None:
            return self.async_create_entry(title="Matter Lock Events", data={})

        return self.async_show_form(step_id="user")

    async def async_step_import(self, import_data: dict[str, Any]) -> ConfigFlowResult:
        """Handle import from configuration.yaml."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title="Matter Lock Events", data={})

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: ConfigEntry,
    ) -> MatterLockEventsOptionsFlow:
        """Create the options flow."""
        return MatterLockEventsOptionsFlow()


class MatterLockEventsOptionsFlow(OptionsFlowWithReload):
    """Dynamic per-slot user name configuration UI."""

    def __init__(self) -> None:
        """Initialize the options flow."""
        self._label_to_key: dict[str, str] = {}

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show one labeled input field per user slot on each Matter lock."""
        manager: MatterLockEventsManager | None = getattr(
            self.config_entry, "runtime_data", None
        )
        if manager is None:
            return self.async_abort(reason="not_loaded")

        if user_input is not None:
            saved: dict[str, str] = {}
            for label, storage_key in self._label_to_key.items():
                val = str(user_input.get(label) or "").strip()
                if val:
                    saved[storage_key] = val
            return self.async_create_entry(
                title="",
                data={CONF_USER_NAMES: saved},
            )

        # Ensure fabric & user caches are populated before rendering the form
        resolved_users = manager.get_resolved_users()
        if not any(resolved_users.values()):
            await manager.async_refresh_fabrics()
            resolved_users = await manager.async_refresh_users()

        existing_raw = self.config_entry.options.get(CONF_USER_NAMES)
        existing: dict[str, str] = (
            dict(existing_raw) if isinstance(existing_raw, dict) else {}
        )

        self._label_to_key = {}
        schema_fields: dict[Any, Any] = {}

        for node_id in sorted(resolved_users.keys()):
            node_users = resolved_users[node_id]
            for user_index in sorted(node_users.keys()):
                user_info = node_users[user_index]
                storage_key = f"{node_id}:{user_index}"
                label = manager.describe_user_slot(node_id, user_info)
                if label in self._label_to_key:
                    label = f"{label} [#{user_index}]"
                self._label_to_key[label] = storage_key

                current_val = existing.get(storage_key, "")
                if current_val:
                    schema_fields[
                        vol.Optional(
                            label, description={"suggested_value": current_val}
                        )
                    ] = TextSelector()
                else:
                    schema_fields[vol.Optional(label)] = TextSelector()

        if not schema_fields:
            return self.async_abort(reason="no_users_found")

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(schema_fields),
        )
