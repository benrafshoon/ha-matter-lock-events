"""Event platform for Matter Lock Events."""

from __future__ import annotations

from typing import Any

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import MatterLockEventsConfigEntry
from .const import EVENT_TYPES
from .coordinator import DiscoveredMatterLock, MatterLockEventsManager


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MatterLockEventsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Matter Lock Events event entities."""
    manager = entry.runtime_data
    async_add_entities(
        MatterLockOperationEventEntity(manager, lock)
        for lock in manager.locks.values()
    )


class MatterLockOperationEventEntity(EventEntity):
    """Event entity that fires on every Matter DoorLock LockOperation event."""

    _attr_has_entity_name = True
    _attr_name = "Last lock operation"
    _attr_icon = "mdi:lock-clock"

    def __init__(
        self,
        manager: MatterLockEventsManager,
        lock: DiscoveredMatterLock,
    ) -> None:
        """Initialize the event entity."""
        self._manager = manager
        self._lock = lock
        if lock.matter_device_entry is not None:
            self.device_entry = lock.matter_device_entry
        self._attr_unique_id = (
            f"{lock.device_identifier}-{lock.endpoint.endpoint_id}-lock_operation"
        )
        self._attr_event_types = list(EVENT_TYPES)

    def _ensure_event_type(self, label: str) -> None:
        """Ensure dynamic formatted label is registered in event_types."""
        if label not in self._attr_event_types:
            self._attr_event_types = [*self._attr_event_types, label]
            # Invalidate propcache cached_property for event_types
            self.__dict__.pop("event_types", None)

    async def async_added_to_hass(self) -> None:
        """Restore event type registration and subscribe to lock events."""
        await super().async_added_to_hass()
        if (event_data := await self.async_get_last_event_data()) is not None:
            if event_data.last_event_type:
                self._ensure_event_type(event_data.last_event_type)

        self.async_on_remove(
            self._manager.register_listener(
                self._lock.node.node_id,
                self._lock.endpoint.endpoint_id,
                self._handle_operation,
            )
        )

    @callback
    def _handle_operation(self, payload: dict[str, Any]) -> None:
        """Handle a decoded Matter DoorLock operation event."""
        label = str(payload.get("summary") or payload.get("event_type") or "Unknown")[:255]
        self._ensure_event_type(label)
        attrs = {
            k: v
            for k, v in payload.items()
            if k not in ("event_type", "summary")
        }
        self._trigger_event(label, attrs)
        self.async_write_ha_state()
