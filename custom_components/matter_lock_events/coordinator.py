"""Manager for subscribing to Matter DoorLock events and resolving lock users."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
import logging
from typing import Any

from chip.clusters import Objects as clusters
from matter_server.client import MatterClient
from matter_server.client.models.node import MatterEndpoint, MatterNode
from matter_server.common.errors import MatterError
from matter_server.common.models import APICommand, EventType, MatterNodeEvent

from homeassistant.components.matter.const import (
    DOMAIN as MATTER_DOMAIN,
    ID_TYPE_DEVICE_ID,
)
from homeassistant.components.matter.helpers import get_device_id
from homeassistant.components.matter.lock_helpers import get_lock_users
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr

from .const import (
    APPLE_VENDOR_IDS,
    BUS_EVENT_OPERATION,
    CREDENTIAL_TYPE_LABEL_MAP,
    CREDENTIAL_TYPE_MAP,
    LOCK_OPERATION_LABEL_MAP,
    LOCK_OPERATION_SOURCE_MAP,
    LOCK_OPERATION_TYPE_MAP,
    MIN_VALID_EPOCH_MS,
    OPERATION_ERROR_MAP,
    VENDOR_FRIENDLY_NAMES,
)

_LOGGER = logging.getLogger(__name__)

MAX_SEEN_EVENTS = 200
USER_CHANGE_DEBOUNCE_S = 1.5
FABRICS_ATTR_PATH = "0/62/1"


@dataclass(slots=True)
class DiscoveredMatterLock:
    """Represents a discovered Matter DoorLock endpoint."""

    node: MatterNode
    endpoint: MatterEndpoint
    device_identifier: str
    matter_device_entry: dr.DeviceEntry | None


type OperationListener = Callable[[dict[str, Any]], None]


class MatterLockEventsManager:
    """Listen for Matter DoorLock events and dispatch rich payloads."""

    def __init__(
        self,
        hass: HomeAssistant,
        matter_client: MatterClient,
        user_name_overrides: dict[tuple[int, int], str] | None = None,
    ) -> None:
        """Initialize the manager."""
        self.hass = hass
        self.matter_client = matter_client
        self.user_name_overrides: dict[tuple[int, int], str] = (
            dict(user_name_overrides) if user_name_overrides else {}
        )
        self.locks: dict[tuple[int, int], DiscoveredMatterLock] = {}
        self._lock_users_cache: dict[int, dict[int, dict[str, Any]]] = {}
        self._fabrics_cache: dict[int, dict[int, dict[str, Any]]] = {}
        self._listeners: dict[tuple[int, int], list[OperationListener]] = {}
        self._unsubs: list[Callable[[], None]] = []
        self._seen_events: deque[tuple[int, int, int]] = deque(maxlen=MAX_SEEN_EVENTS)
        self._seen_events_set: set[tuple[int, int, int]] = set()
        self._debounce_handles: dict[int, asyncio.TimerHandle] = {}
        self._refresh_tasks: dict[int, asyncio.Task[Any]] = {}
        self._refresh_requeue: set[int] = set()

    def discover_locks(self) -> list[DiscoveredMatterLock]:
        """Discover all Matter nodes with a DoorLock cluster."""
        server_info = self.matter_client.server_info
        if server_info is None:
            return []

        dev_reg = dr.async_get(self.hass)
        matter_entries = self.hass.config_entries.async_loaded_entries(MATTER_DOMAIN)
        matter_entry_id = matter_entries[0].entry_id if matter_entries else None
        discovered: list[DiscoveredMatterLock] = []
        for node in self.matter_client.get_nodes():
            for endpoint in node.endpoints.values():
                if not endpoint.has_cluster(clusters.DoorLock):
                    continue
                device_id = get_device_id(server_info, endpoint)
                identifier = f"{ID_TYPE_DEVICE_ID}_{device_id}"
                matter_dev: dr.DeviceEntry | None = None
                if matter_entry_id is not None:
                    matter_dev = dev_reg.async_get_device_by_identifier(
                        (MATTER_DOMAIN, identifier), matter_entry_id
                    )
                if matter_dev is None:
                    matched_devs = dev_reg.async_get_devices(
                        identifiers={(MATTER_DOMAIN, identifier)}
                    )
                    matter_dev = matched_devs[0] if matched_devs else None
                lock = DiscoveredMatterLock(
                    node=node,
                    endpoint=endpoint,
                    device_identifier=identifier,
                    matter_device_entry=matter_dev,
                )
                key = (node.node_id, endpoint.endpoint_id)
                self.locks[key] = lock
                discovered.append(lock)
        return discovered

    def start(self) -> None:
        """Subscribe to Matter node events for all discovered locks."""
        for node_id in {lock.node.node_id for lock in self.locks.values()}:
            unsub = self.matter_client.subscribe_events(
                callback=self._on_matter_node_event,
                event_filter=EventType.NODE_EVENT,
                node_filter=node_id,
            )
            self._unsubs.append(unsub)
            self._start_refresh_task(node_id, include_fabrics=True)

    def stop(self) -> None:
        """Unsubscribe from all Matter events and cancel pending timers."""
        while self._unsubs:
            unsub = self._unsubs.pop()
            unsub()
        for handle in self._debounce_handles.values():
            handle.cancel()
        self._debounce_handles.clear()
        self._refresh_requeue.clear()
        for task in self._refresh_tasks.values():
            task.cancel()
        self._refresh_tasks.clear()
        self._listeners.clear()

    @callback
    def register_listener(
        self,
        node_id: int,
        endpoint_id: int,
        listener: OperationListener,
    ) -> Callable[[], None]:
        """Register an entity listener for a specific lock endpoint."""
        key = (node_id, endpoint_id)
        self._listeners.setdefault(key, []).append(listener)

        @callback
        def _remove() -> None:
            listeners = self._listeners.get(key)
            if listeners and listener in listeners:
                listeners.remove(listener)

        return _remove

    @callback
    def _schedule_debounced_user_refresh(self, node_id: int) -> None:
        """Coalesce burst LockUserChange events into a single refresh."""
        existing_handle = self._debounce_handles.pop(node_id, None)
        if existing_handle is not None:
            existing_handle.cancel()

        def _fire() -> None:
            self._debounce_handles.pop(node_id, None)
            self._start_refresh_task(node_id, include_fabrics=False)

        self._debounce_handles[node_id] = self.hass.loop.call_later(
            USER_CHANGE_DEBOUNCE_S, _fire
        )

    @callback
    def _start_refresh_task(
        self, node_id: int, *, include_fabrics: bool
    ) -> None:
        """Start a coalesced background metadata refresh for a node."""
        existing = self._refresh_tasks.get(node_id)
        if existing is not None and not existing.done():
            self._refresh_requeue.add(node_id)
            return

        async def _runner() -> None:
            try:
                if include_fabrics:
                    await self.async_refresh_fabrics(node_id)
                await self.async_refresh_users(node_id)
            finally:
                self._refresh_tasks.pop(node_id, None)
                if node_id in self._refresh_requeue:
                    self._refresh_requeue.discard(node_id)
                    self._start_refresh_task(node_id, include_fabrics=False)

        self._refresh_tasks[node_id] = self.hass.async_create_task(
            _runner(),
            name=f"matter_lock_events_refresh_{node_id}",
        )

    async def async_refresh_fabrics(
        self, node_id: int | None = None
    ) -> dict[int, dict[int, dict[str, Any]]]:
        """Read non-fabric-filtered OperationalCredentials.Fabrics on lock node(s)."""
        target_ids = sorted(
            {
                lock.node.node_id
                for lock in self.locks.values()
                if node_id is None or lock.node.node_id == node_id
            }
        )

        for nid in target_ids:
            try:
                raw_resp = await self.matter_client.send_command(
                    APICommand.READ_ATTRIBUTE,
                    require_schema=9,
                    node_id=nid,
                    attribute_path=FABRICS_ATTR_PATH,
                    fabric_filtered=False,
                )
            except (MatterError, Exception) as err:  # noqa: BLE001
                _LOGGER.debug(
                    "Could not read fabrics for Matter node %s: %s", nid, err
                )
                continue

            raw_fabrics = (
                raw_resp.get(FABRICS_ATTR_PATH)
                if isinstance(raw_resp, dict)
                else None
            )
            if not isinstance(raw_fabrics, list):
                continue

            vendor_ids = sorted(
                {
                    int(item["2"])
                    for item in raw_fabrics
                    if isinstance(item, dict) and item.get("2") is not None
                }
            )
            dcl_names: dict[str, str] = {}
            unknown_vids = [v for v in vendor_ids if v not in VENDOR_FRIENDLY_NAMES]
            if unknown_vids:
                try:
                    dcl_resp = await self.matter_client.send_command(
                        APICommand.GET_VENDOR_NAMES,
                        require_schema=3,
                        filter_vendors=unknown_vids,
                    )
                    if isinstance(dcl_resp, dict):
                        dcl_names = {str(k): str(v) for k, v in dcl_resp.items()}
                except (MatterError, Exception) as err:  # noqa: BLE001
                    _LOGGER.debug("Could not resolve vendor names: %s", err)

            fabrics_by_index: dict[int, dict[str, Any]] = {}
            for item in raw_fabrics:
                if not isinstance(item, dict):
                    continue
                fidx_raw = item.get("254")
                vid_raw = item.get("2")
                if fidx_raw is None:
                    continue
                fidx = int(fidx_raw)
                vid = int(vid_raw) if vid_raw is not None else None
                label = str(item.get("5") or "").strip()
                if vid is not None and vid in VENDOR_FRIENDLY_NAMES:
                    name = VENDOR_FRIENDLY_NAMES[vid]
                elif vid is not None and str(vid) in dcl_names:
                    name = dcl_names[str(vid)]
                elif label:
                    name = label
                else:
                    name = f"Fabric {fidx}"

                fabrics_by_index[fidx] = {
                    "fabric_index": fidx,
                    "vendor_id": vid,
                    "vendor_name": name,
                    "label": label,
                }

            self._fabrics_cache[nid] = fabrics_by_index
            _LOGGER.debug(
                "Cached %d fabrics for Matter node %s", len(fabrics_by_index), nid
            )

        return dict(self._fabrics_cache)

    async def async_refresh_users(
        self, node_id: int | None = None
    ) -> dict[int, dict[int, dict[str, Any]]]:
        """Query GetUser on lock node(s) and cache user details."""
        target_nodes: dict[int, MatterNode] = {}
        for lock in self.locks.values():
            if node_id is None or lock.node.node_id == node_id:
                target_nodes[lock.node.node_id] = lock.node

        for nid, node in target_nodes.items():
            try:
                result = await get_lock_users(self.matter_client, node)
            except (MatterError, Exception) as err:  # noqa: BLE001
                _LOGGER.debug(
                    "Could not fetch lock users from Matter node %s: %s", nid, err
                )
                continue

            users_by_index: dict[int, dict[str, Any]] = {}
            for user in result.get("users", []):
                idx = user.get("user_index")
                if idx is None:
                    continue
                users_by_index[int(idx)] = dict(user)
            self._lock_users_cache[nid] = users_by_index
            _LOGGER.debug(
                "Cached %d lock users for Matter node %s", len(users_by_index), nid
            )

        return self.get_resolved_users()


    def describe_user_slot(self, node_id: int, user_info: dict[str, Any]) -> str:
        """Build a descriptive UI label for a lock user slot."""
        idx = int(user_info["user_index"])
        parts: list[str] = []

        creator_fidx = user_info.get("creator_fabric_index")
        is_apple = False
        if creator_fidx is not None:
            fabric = self._fabrics_cache.get(node_id, {}).get(int(creator_fidx))
            if fabric:
                parts.append(str(fabric["vendor_name"]))
                is_apple = fabric.get("vendor_id") in APPLE_VENDOR_IDS

        creds = user_info.get("credentials") or []
        cred_labels: list[str] = []
        for cred in creds:
            ctype = cred.get("type") or cred.get("credential_type")
            if not ctype:
                continue
            label = (
                "Home Key"
                if ctype == "rfid" and is_apple
                else CREDENTIAL_TYPE_LABEL_MAP.get(str(ctype), str(ctype))
            )
            if label not in cred_labels:
                cred_labels.append(label)
        if cred_labels:
            parts.append(", ".join(cred_labels))

        lock_name = (user_info.get("user_name") or "").strip()
        display_base = lock_name or f"User {idx}"

        multi_lock = len({lock.node.node_id for lock in self.locks.values()}) > 1
        prefix = ""
        if multi_lock:
            for lock in self.locks.values():
                if lock.node.node_id == node_id and lock.matter_device_entry:
                    dev_name = (
                        lock.matter_device_entry.name_by_user
                        or lock.matter_device_entry.name
                    )
                    if dev_name:
                        prefix = f"{dev_name} — "
                    break

        if parts:
            details = " · ".join(parts)
            return f"{prefix}{display_base} ({details})"
        return f"{prefix}{display_base}"

    def get_resolved_users(self) -> dict[int, dict[int, dict[str, Any]]]:
        """Return cached lock user info with resolved names and fabric labels."""
        resolved: dict[int, dict[int, dict[str, Any]]] = {}
        for lock in self.locks.values():
            nid = lock.node.node_id
            node_users: dict[int, dict[str, Any]] = {}
            cached = self._lock_users_cache.get(nid, {})
            for idx in sorted(cached.keys()):
                info = dict(cached[idx])
                info["resolved_name"] = self.resolve_user_name(nid, idx)
                creator_fidx = info.get("creator_fabric_index")
                if creator_fidx is not None:
                    fabric = self._fabrics_cache.get(nid, {}).get(int(creator_fidx))
                    if fabric:
                        info["creator_fabric_name"] = fabric["vendor_name"]
                node_users[idx] = info
            resolved[nid] = node_users
        return resolved

    def resolve_user_name(self, node_id: int, user_index: int | None) -> str | None:
        """Resolve a user index using UI override first, then lock name, then fallback."""
        if user_index is None:
            return None
        override = self.user_name_overrides.get((node_id, user_index))
        if override:
            return override
        cached = self._lock_users_cache.get(node_id, {}).get(user_index)
        if cached:
            lock_name = (cached.get("user_name") or "").strip()
            if lock_name:
                return lock_name
        return f"User {user_index}"

    def resolve_remote_source(
        self,
        node_id: int,
        operation_source: str,
        fabric_index: int | None,
        source_node: int | None,
    ) -> str | None:
        """Resolve which controller/ecosystem sent a Remote lock operation."""
        if operation_source != "Remote":
            return None
        server_info = self.matter_client.server_info
        if (
            server_info is not None
            and source_node is not None
            and int(source_node) == int(server_info.controller_node_id)
        ):
            return "Home Assistant"
        if fabric_index is not None:
            fabric = self._fabrics_cache.get(node_id, {}).get(int(fabric_index))
            if fabric and fabric.get("vendor_name"):
                return str(fabric["vendor_name"])
            return f"Fabric {fabric_index}"
        return None

    def is_apple_home_key(
        self,
        node_id: int,
        user_index: int | None,
        credential_type: str | None,
    ) -> bool:
        """Return True if an RFID credential belongs to an Apple fabric."""
        if credential_type != "rfid" or user_index is None:
            return False
        user_info = self._lock_users_cache.get(node_id, {}).get(user_index)
        if not user_info:
            return False
        creator_fidx = user_info.get("creator_fabric_index")
        if creator_fidx is None:
            return False
        fabric = self._fabrics_cache.get(node_id, {}).get(int(creator_fidx))
        if not fabric:
            return False
        return fabric.get("vendor_id") in APPLE_VENDOR_IDS

    def _is_duplicate_event(
        self, node_id: int, endpoint_id: int, event_number: int
    ) -> bool:
        """Track seen event numbers to prevent duplicate delivery."""
        key = (node_id, endpoint_id, event_number)
        if key in self._seen_events_set:
            return True
        if len(self._seen_events) == MAX_SEEN_EVENTS:
            oldest = self._seen_events.popleft()
            self._seen_events_set.discard(oldest)
        self._seen_events.append(key)
        self._seen_events_set.add(key)
        return False

    @callback
    def _on_matter_node_event(
        self,
        _event: EventType,
        node_event: MatterNodeEvent,
    ) -> None:
        """Handle incoming Matter NodeEvent for DoorLock cluster."""
        if node_event.cluster_id != clusters.DoorLock.id:
            return

        key = (node_event.node_id, node_event.endpoint_id)
        if key not in self.locks:
            return

        if node_event.event_id == clusters.DoorLock.Events.LockUserChange.event_id:
            self._schedule_debounced_user_refresh(node_event.node_id)
            return

        is_op = node_event.event_id == clusters.DoorLock.Events.LockOperation.event_id
        is_err = (
            node_event.event_id == clusters.DoorLock.Events.LockOperationError.event_id
        )
        if not is_op and not is_err:
            return

        if self._is_duplicate_event(
            node_event.node_id, node_event.endpoint_id, node_event.event_number
        ):
            return

        payload = self._build_payload(node_event, is_error=is_err)

        lock = self.locks[key]
        device_entry = lock.matter_device_entry
        bus_payload = {
            **payload,
            "node_id": node_event.node_id,
            "endpoint_id": node_event.endpoint_id,
            "device_id": device_entry.id if device_entry else None,
        }
        self.hass.bus.async_fire(BUS_EVENT_OPERATION, bus_payload)

        for listener in list(self._listeners.get(key, [])):
            listener(payload)

    def _build_payload(
        self, node_event: MatterNodeEvent, *, is_error: bool
    ) -> dict[str, Any]:
        """Decode raw Matter DoorLock LockOperation / LockOperationError data."""
        raw: dict[str, Any] = node_event.data or {}

        op_type_raw = raw.get("lockOperationType")
        op_type = LOCK_OPERATION_TYPE_MAP.get(op_type_raw, "unknown")
        event_type = "operation_error" if is_error else op_type

        op_source_raw = raw.get("operationSource")
        op_source = LOCK_OPERATION_SOURCE_MAP.get(op_source_raw, "Unknown")

        user_index_raw = raw.get("userIndex")
        user_index = int(user_index_raw) if user_index_raw is not None else None
        user_name = self.resolve_user_name(node_event.node_id, user_index)

        raw_creds = raw.get("credentials") or []
        credentials: list[dict[str, Any]] = []
        for cred in raw_creds:
            if not isinstance(cred, dict):
                continue
            ctype_raw = cred.get("credentialType", cred.get("credential_type"))
            cidx_raw = cred.get("credentialIndex", cred.get("credential_index"))
            ctype = CREDENTIAL_TYPE_MAP.get(ctype_raw, str(ctype_raw))
            credentials.append(
                {
                    "credential_type": ctype,
                    "credential_index": int(cidx_raw) if cidx_raw is not None else None,
                }
            )

        primary_cred = credentials[0] if credentials else None
        credential_type = primary_cred["credential_type"] if primary_cred else None
        credential_index = primary_cred["credential_index"] if primary_cred else None

        fabric_index_raw = raw.get("fabricIndex")
        fabric_index = int(fabric_index_raw) if fabric_index_raw is not None else None
        source_node_raw = raw.get("sourceNode")
        source_node = int(source_node_raw) if source_node_raw is not None else None

        remote_source = self.resolve_remote_source(
            node_event.node_id, op_source, fabric_index, source_node
        )
        is_home_key = self.is_apple_home_key(
            node_event.node_id, user_index, credential_type
        )

        op_error_raw = raw.get("operationError") if is_error else None
        op_error = (
            OPERATION_ERROR_MAP.get(op_error_raw, f"Error {op_error_raw}")
            if op_error_raw is not None
            else None
        )

        device_timestamp: str | None = None
        device_clock_unsynced = False
        if node_event.timestamp_type == 1 and node_event.timestamp:
            if node_event.timestamp >= MIN_VALID_EPOCH_MS:
                device_timestamp = datetime.fromtimestamp(
                    node_event.timestamp / 1000.0, tz=UTC
                ).isoformat()
            else:
                device_clock_unsynced = True

        summary = self.format_summary(
            event_type=event_type,
            operation_type=op_type,
            operation_source=op_source,
            remote_source=remote_source,
            user_name=user_name,
            credential_type=credential_type,
            credential_index=credential_index,
            is_home_key=is_home_key,
            operation_error=op_error,
        )

        payload: dict[str, Any] = {
            "event_type": event_type,
            "operation_type": op_type,
            "operation_source": "Home Key" if is_home_key else op_source,
            "raw_operation_source": op_source,
            "remote_source": remote_source,
            "is_home_key": is_home_key,
            "user_index": user_index,
            "user_name": user_name,
            "credential_type": credential_type,
            "credential_index": credential_index,
            "credentials": credentials or None,
            "fabric_index": fabric_index,
            "source_node": source_node,
            "event_number": node_event.event_number,
            "device_timestamp": device_timestamp,
            "summary": summary,
        }
        if is_error:
            payload["operation_error"] = op_error
        if device_clock_unsynced:
            payload["device_clock_unsynced"] = True
        return payload

    @staticmethod
    def format_summary(
        *,
        event_type: str,
        operation_type: str,
        operation_source: str,
        remote_source: str | None,
        user_name: str | None,
        credential_type: str | None,
        credential_index: int | None,
        is_home_key: bool,
        operation_error: str | None,
    ) -> str:
        """Build a concise, human-readable summary string."""
        if event_type == "operation_error":
            action = f"Error ({operation_error or operation_type})"
        else:
            action = LOCK_OPERATION_LABEL_MAP.get(event_type, event_type.title())

        if operation_source == "Unspecified" and not user_name and not is_home_key:
            return action

        if is_home_key:
            method = "Home Key"
        elif credential_type:
            method = CREDENTIAL_TYPE_LABEL_MAP.get(credential_type, credential_type)
        elif operation_source == "Remote":
            method = remote_source or "Remote"
        else:
            method = operation_source

        if user_name:
            detail_str = f"{user_name} {method}"
        else:
            detail_str = method

        return f"{action} ({detail_str})"
