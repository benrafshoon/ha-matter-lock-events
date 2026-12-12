"""Constants for the Matter Lock Events integration."""

from __future__ import annotations

from chip.clusters import Objects as clusters

DOMAIN = "matter_lock_events"
MATTER_DOMAIN = "matter"

BUS_EVENT_OPERATION = "matter_lock_events_operation"

CONF_USER_NAMES = "user_names"
SERVICE_REFRESH_USERS = "refresh_users"

# Matter CSA Vendor IDs used for automatic ecosystem / Home Key detection
APPLE_HOME_VENDOR_ID = 4937
HOME_ASSISTANT_VENDOR_ID = 4939
APPLE_KEYCHAIN_VENDOR_ID = 4996
APPLE_VENDOR_IDS: frozenset[int] = frozenset(
    {APPLE_HOME_VENDOR_ID, APPLE_KEYCHAIN_VENDOR_ID}
)

VENDOR_FRIENDLY_NAMES: dict[int, str] = {
    APPLE_HOME_VENDOR_ID: "Apple Home",
    HOME_ASSISTANT_VENDOR_ID: "Home Assistant",
    APPLE_KEYCHAIN_VENDOR_ID: "Apple Keychain",
}

_OpType = clusters.DoorLock.Enums.LockOperationTypeEnum
LOCK_OPERATION_TYPE_MAP: dict[int, str] = {
    _OpType.kLock: "lock",
    _OpType.kUnlock: "unlock",
    _OpType.kNonAccessUserEvent: "non_access_user",
    _OpType.kForcedUserEvent: "forced_user",
    _OpType.kUnlatch: "unlatch",
}

LOCK_OPERATION_LABEL_MAP: dict[str, str] = {
    "lock": "Locked",
    "unlock": "Unlocked",
    "unlatch": "Unlatched",
    "non_access_user": "Non-access user event",
    "forced_user": "Forced user event",
    "operation_error": "Operation error",
    "unknown": "Unknown operation",
}

_OpSource = clusters.DoorLock.Enums.OperationSourceEnum
LOCK_OPERATION_SOURCE_MAP: dict[int, str] = {
    _OpSource.kUnspecified: "Unspecified",
    _OpSource.kManual: "Manual",
    _OpSource.kProprietaryRemote: "Proprietary Remote",
    _OpSource.kKeypad: "Keypad",
    _OpSource.kAuto: "Auto",
    _OpSource.kButton: "Button",
    _OpSource.kSchedule: "Schedule",
    _OpSource.kRemote: "Remote",
    _OpSource.kRfid: "RFID",
    _OpSource.kBiometric: "Biometric",
    _OpSource.kAliro: "Aliro",
}

_CredType = clusters.DoorLock.Enums.CredentialTypeEnum
CREDENTIAL_TYPE_MAP: dict[int, str] = {
    _CredType.kProgrammingPIN: "programming_pin",
    _CredType.kPin: "pin",
    _CredType.kRfid: "rfid",
    _CredType.kFingerprint: "fingerprint",
    _CredType.kFingerVein: "finger_vein",
    _CredType.kFace: "face",
    _CredType.kAliroCredentialIssuerKey: "aliro_credential_issuer_key",
    _CredType.kAliroEvictableEndpointKey: "aliro_evictable_endpoint_key",
    _CredType.kAliroNonEvictableEndpointKey: "aliro_non_evictable_endpoint_key",
}

CREDENTIAL_TYPE_LABEL_MAP: dict[str, str] = {
    "programming_pin": "Programming PIN",
    "pin": "PIN",
    "rfid": "RFID",
    "fingerprint": "Fingerprint",
    "finger_vein": "Finger Vein",
    "face": "Face",
    "aliro_credential_issuer_key": "Aliro",
    "aliro_evictable_endpoint_key": "Aliro",
    "aliro_non_evictable_endpoint_key": "Aliro",
}

_OpError = clusters.DoorLock.Enums.OperationErrorEnum
OPERATION_ERROR_MAP: dict[int, str] = {
    _OpError.kUnspecified: "Unspecified",
    _OpError.kInvalidCredential: "Invalid credential",
    _OpError.kDisabledUserDenied: "Disabled user denied",
    _OpError.kRestricted: "Restricted",
    _OpError.kInsufficientBattery: "Insufficient battery",
}

EVENT_TYPES: list[str] = [
    "lock",
    "unlock",
    "unlatch",
    "non_access_user",
    "forced_user",
    "operation_error",
    "unknown",
]

# Timestamps before 2020-01-01 indicate the lock clock has not synced since reboot
MIN_VALID_EPOCH_MS = 1_577_836_800_000
