# Matter Lock Events for Home Assistant

A custom Home Assistant integration that subscribes directly to Matter `DoorLock` cluster events (`LockOperation`, `LockOperationError`, and `LockUserChange`) and attaches a rich `event` entity directly onto your existing Matter lock device.

## Why This Exists

Home Assistant's built-in Matter `lock` entity only records a coarse `changed_by` string and omits user slots, credential types, fabric/controller info, and error details. Additionally:

- `LockState` attribute updates often arrive before `LockOperation` events, causing Home Assistant's Logbook to attribute lock/unlock transitions to the *previous* operation's `changed_by`.
- Buffered/replayed Matter events can be dropped by the lock entity if the lock has already returned to its previous `LockState`.

**Matter Lock Events** listens directly to `DoorLock` node events via the official Matter integration's `MatterClient`, resolves users and Matter fabrics, and fires both an `event` entity and a Home Assistant bus event for every operation.

## Features

- **No duplicate devices:** Attaches the `event.<lock>_last_lock_operation` entity directly onto your existing Matter lock device.
- **Readable event labels:** Formats each operation as a concise `event_type` string, for example:
  - `Unlocked (Admin PIN)`
  - `Unlocked (Alex's iPhone Home Key)`
  - `Locked (Home Assistant)` / `Unlocked (Apple Home)`
  - `Locked` / `Unlocked` (when the lock reports `Unspecified`)
  - `Error (Invalid credential)`
- **Automatic ecosystem & Apple Home Key detection:** Reads non-fabric-filtered `OperationalCredentials.Fabrics` (`0/62/1`) to identify which Matter fabric owns each user slot or sent a `Remote` command—automatically labeling Apple-fabric RFID credentials as `Home Key` and distinguishing `Home Assistant` vs `Apple Home` remote commands.
- **Per-slot Display Names UI:** Configure custom friendly names for any lock user slot directly in **Settings → Devices & Services → Matter Lock Events → Configure** (especially useful for Apple Home / Home Key slots where the lock does not store a human-readable username).
- **Automatic user refresh:** Debounces `LockUserChange` events and keeps cached lock users up to date, plus provides a `matter_lock_events.refresh_users` service.
- **Automation-friendly bus events:** Fires `matter_lock_events_operation` on the Home Assistant event bus with full decoded metadata.

## Requirements

- Home Assistant with the official **Matter** integration configured and running
- One or more Matter locks exposing the `DoorLock` cluster (tested with Aqara Smart Lock U200 over Matter-over-Thread)

## Installation

### HACS (Custom Repository)

1. Open **HACS** in Home Assistant.
2. Click the three-dots menu in the top right and select **Custom repositories**.
3. Add `https://github.com/benrafshoon/ha-matter-lock-events` with category **Integration**.
4. Install **Matter Lock Events** and restart Home Assistant.

### Manual

1. Copy `custom_components/matter_lock_events` into your Home Assistant `config/custom_components/` directory.
2. Restart Home Assistant.

## Configuration

1. Go to **Settings → Devices & Services → Add Integration** and search for **Matter Lock Events**.
   *(Alternatively, adding `matter_lock_events: {}` to `configuration.yaml` will auto-import the config entry.)*
2. Once added, open your existing Matter lock device page to find the new **Last lock operation** `event` entity.
3. To set friendly names for lock user slots (such as Apple Home Key or Apple Home PIN slots that appear as `User 2`, `User 4`, etc.), go to **Settings → Devices & Services → Matter Lock Events → Configure**.

## Dashboard Example

Home Assistant's standard `entities` card natively displays both the event label and timestamp for `event` entities:

```yaml
type: entities
title: Front Door
entities:
  - entity: lock.front_door_lock
    secondary_info: last-changed
  - entity: event.front_door_lock_operation
    name: Last Operation
```

## Event Attributes & Bus Event

Each lock operation updates the `event` entity and fires a `matter_lock_events_operation` event on the Home Assistant event bus with attributes including:

| Attribute | Description |
| --- | --- |
| `event_type` | Formatted summary string on the `event` entity (e.g., `Unlocked (Admin PIN)`) |
| `operation_type` | `lock`, `unlock`, `unlatch`, `non_access_user`, `forced_user`, or `unknown` |
| `operation_source` | `Home Key`, `Keypad`, `RFID`, `Remote`, `Manual`, `Auto`, `Biometric`, `Unspecified`, etc. |
| `raw_operation_source` | Raw Matter `OperationSourceEnum` label |
| `remote_source` | Resolved controller/fabric name for `Remote` operations (e.g., `Home Assistant`, `Apple Home`) |
| `is_home_key` | `true` when an RFID credential belongs to an Apple Matter fabric |
| `user_index` | Matter DoorLock user slot index (`int` or `null`) |
| `user_name` | Resolved user display name (UI override → lock user name → `User <index>`) |
| `credential_type` | Primary credential type (`pin`, `rfid`, `fingerprint`, etc.) |
| `credential_index` | Primary credential slot index |
| `credentials` | Full list of `{credential_type, credential_index}` pairs reported in the event |
| `fabric_index` | Matter fabric index reported on the event |
| `source_node` | Matter source node ID for remote commands |
| `event_number` | Monotonic Matter event counter (used for deduplication) |
| `device_timestamp` | UTC ISO-8601 timestamp from the lock (omitted if lock clock is unsynced) |
| `operation_error` | Present on `LockOperationError` events (e.g., `Invalid credential`) |

## Services

### `matter_lock_events.refresh_users`

Re-queries Matter fabrics and `GetUser` on all discovered Matter locks and returns the cached fabrics and users as optional response data.

## License

[MIT](LICENSE)
