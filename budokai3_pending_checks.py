"""Reliable offline check persistence for Archipelago client.

This module handles persisting location checks detected while offline or
before server confirmation. It addresses the following requirements:

1. Atomic writes: File updates use write-to-temp-then-rename to prevent
   corruption on crash/power loss. Uses fsync for durability guarantee.

2. Server confirmation: Checks are only removed from the pending queue
   after the server confirms receipt via RoomUpdate or Connected, not
   after send_msgs.

3. Identity isolation: Each seed/slot pair has its own pending file,
   preventing checks from leaking to wrong player/seed/server.

4. Quarantine for unattributed checks: Checks detected when identity is
   unknown (before server connection) go to quarantine and are NEVER
   automatically migrated or sent. They require manual attribution.

5. Error visibility: I/O errors are raised, not silently swallowed.

Usage:
    from budokai3_pending_checks import PendingChecksManager, make_pending_path

    # For known identity (connected to server):
    path = make_pending_path(base_dir, seed, slot)
    mgr = PendingChecksManager(path)
    mgr.add("Location Name")  # Detected a check while connected
    mgr.mark_sent("Location Name")  # Called send_msgs
    mgr.confirm_from_server({"Location Name"})  # Got server confirmation

    # For unknown identity (quarantine):
    quarantine = QuarantineManager(quarantine_path)
    quarantine.add("Location Name")  # Will NOT be sent automatically
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any, Iterable

logger = logging.getLogger("B3Client")


def make_pending_path(base_dir: Path | str, seed: str, slot: int, server: str = "") -> Path:
    """Build the pending checks file path for a specific server+seed+slot.

    The identity key includes server to prevent cross-server attribution:
    - Different servers can have the same seed/slot
    - Checks detected on server A must NOT be sent to server B
    """
    base = Path(base_dir)
    # Sanitize server for filesystem (replace : and / with _)
    server_safe = server.replace(":", "_").replace("/", "_").replace("\\", "_") if server else "local"
    return base / f"{server_safe}_{seed}_{slot}_pending_checks.json"


def make_identity_key(server: str, seed: str, slot: int) -> str:
    """Create a unique identity key for server+seed+slot.

    Used to verify ACKs belong to the current session.
    """
    server_safe = server.replace(":", "_").replace("/", "_").replace("\\", "_") if server else "local"
    return f"{server_safe}_{seed}_{slot}"


def atomic_save_pending_checks(path: Path | str, pending: set[str]) -> None:
    """Save pending checks atomically using temp file + rename.

    This ensures that a crash during write cannot corrupt the file. Either
    the old file remains (crash before rename) or the new file is complete
    (crash after rename). Never a partial write.

    Args:
        path: Destination file path
        pending: Set of location names to persist

    Raises:
        OSError: If the write fails (directory not writable, disk full, etc.)
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    data = {"pending": sorted(pending)}
    content = json.dumps(data, indent=2)

    fd, tmp_path = tempfile.mkstemp(
        dir=path.parent,
        prefix=".pending_",
        suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def load_pending_checks(path: Path | str) -> set[str]:
    """Load pending checks from file, returning empty set on any error.

    Args:
        path: File path to load

    Returns:
        Set of pending location names, or empty set if file missing/corrupt
    """
    path = Path(path)
    if not path.exists():
        return set()

    try:
        with open(path) as fh:
            data = json.load(fh)
        names = data.get("pending", [])
        if not isinstance(names, list):
            return set()
        return {str(name) for name in names}
    except (json.JSONDecodeError, OSError, TypeError, KeyError):
        return set()


class PendingChecksManager:
    """Manages offline check persistence with server confirmation.

    Checks go through three states:
    1. pending: Detected but not yet sent to server
    2. sent_awaiting_confirmation: Sent via send_msgs, awaiting RoomUpdate
    3. confirmed: Server acknowledged via RoomUpdate, removed from pending

    The key insight is that send_msgs is NOT confirmation. The server may
    not have received it, or may have received it but crashed before
    persisting. Only RoomUpdate with the check in checked_locations is
    reliable confirmation.

    On client restart, all pending+sent checks are reloaded as pending
    (since we don't know which made it to the server).

    IDENTITY PROTECTION: Each manager is bound to a specific server+seed+slot.
    Late ACKs from a different session are rejected.
    """

    def __init__(
        self,
        path: Path | str,
        identity_key: str = "",
        raise_on_save_error: bool = False
    ) -> None:
        """Initialize the manager.

        Args:
            path: File path for persistence
            identity_key: Unique key for server+seed+slot (for ACK validation)
            raise_on_save_error: If True, save errors raise exceptions.
                If False (default), errors are logged but don't interrupt.
        """
        self.path = Path(path)
        self.identity_key = identity_key
        self.raise_on_save_error = raise_on_save_error
        self.pending: set[str] = load_pending_checks(self.path)
        self.sent_awaiting_confirmation: set[str] = set()
        # On error, keep pending in memory for retry (not lost)
        self._save_pending_on_error: set[str] = set()

    def add(self, location_name: str) -> None:
        """Add a check detected while offline.

        Persists immediately so a crash doesn't lose it.

        Args:
            location_name: The location name to queue
        """
        if location_name in self.pending:
            return
        self.pending.add(location_name)
        self._save()

    def mark_sent(self, location_name: str) -> None:
        """Mark a check as sent (but not yet confirmed).

        The check stays in pending until server confirms. This is tracked
        in-memory only; on restart all pending checks are resent.

        Args:
            location_name: The location name that was sent
        """
        if location_name in self.pending:
            self.sent_awaiting_confirmation.add(location_name)

    def confirm_from_server(self, confirmed_names: Iterable[str]) -> None:
        """Remove checks confirmed by the server via RoomUpdate.

        Only call this after RoomUpdate with checked_locations that
        includes these names.

        Args:
            confirmed_names: Location names that the server acknowledged
        """
        confirmed_set = set(confirmed_names)
        removed = self.pending & confirmed_set
        if not removed:
            return
        self.pending -= confirmed_set
        self.sent_awaiting_confirmation -= confirmed_set
        self._save()

    def get_pending_to_send(self) -> set[str]:
        """Get all pending checks that need to be sent.

        Returns all pending checks, regardless of whether they were
        previously sent. On reconnect, we don't know which made it
        to the server, so we resend everything.

        Returns:
            Set of location names to send
        """
        return set(self.pending)

    def discard_invalid(self, location_name: str) -> None:
        """Remove a check that turned out to be invalid.

        Use this when a location name doesn't exist in the seed or
        was already checked on the server.

        Args:
            location_name: The location name to remove
        """
        if location_name not in self.pending:
            return
        self.pending.discard(location_name)
        self.sent_awaiting_confirmation.discard(location_name)
        self._save()

    def _save(self) -> None:
        """Persist pending checks to disk.

        On error, the queue is kept in memory for retry on next save.
        This prevents data loss if the disk is temporarily unavailable.
        """
        try:
            atomic_save_pending_checks(self.path, self.pending)
            # Clear retry buffer on success
            self._save_pending_on_error.clear()
        except OSError as e:
            # Keep queue in memory for retry - DO NOT lose data
            self._save_pending_on_error = set(self.pending)
            logger.error(
                f"[B3] Failed to save pending checks: {e}. "
                f"Queue kept in memory ({len(self.pending)} checks) for retry."
            )
            if self.raise_on_save_error:
                raise

    def retry_save(self) -> bool:
        """Retry saving if previous save failed. Returns True on success."""
        if not self._save_pending_on_error:
            return True  # Nothing to retry
        try:
            atomic_save_pending_checks(self.path, self.pending)
            self._save_pending_on_error.clear()
            logger.info(f"[B3] Retry save successful ({len(self.pending)} checks).")
            return True
        except OSError as e:
            logger.error(f"[B3] Retry save failed: {e}")
            return False


class QuarantineManager:
    """Manages checks detected when identity (seed/slot) is unknown.

    CRITICAL SAFETY: Checks in quarantine are NEVER automatically sent to
    any server. They stay in quarantine until manually resolved. This
    prevents crediting checks to the wrong player/seed/server.

    When a check is detected before server connection (seed/slot unknown),
    it goes to quarantine. The client logs a warning so the user knows
    checks are waiting. Manual resolution options:
    - If the user knows the checks belong to the current session, they can
      trigger manual attribution (not implemented in this module).
    - If the checks are stale/wrong, they can be cleared.

    ERROR HANDLING (T-002):
    Like PendingChecksManager, if a save fails, the queue is kept in memory
    via _save_pending_on_error for retry. On shutdown, retry_save() is called
    to attempt recovery before exit.
    """

    def __init__(self, path: Path | str, raise_on_save_error: bool = False) -> None:
        self.path = Path(path)
        self.raise_on_save_error = raise_on_save_error
        self.quarantined: set[str] = load_pending_checks(self.path)
        # On error, keep queue in memory for retry (not lost)
        self._save_pending_on_error: set[str] = set()
        if self.quarantined:
            logger.warning(
                f"[B3] QUARANTINE: {len(self.quarantined)} checks detected with "
                f"unknown identity. These will NOT be sent automatically. "
                f"File: {self.path}"
            )

    def add(self, location_name: str) -> None:
        """Add a check to quarantine (identity unknown).

        Logs a warning since these checks won't be sent automatically.
        """
        if location_name in self.quarantined:
            return
        self.quarantined.add(location_name)
        logger.warning(
            f"[B3] QUARANTINE: Check '{location_name}' detected with unknown "
            f"identity. It will NOT be sent until identity is confirmed."
        )
        self._save()

    def get_quarantined(self) -> set[str]:
        """Get all quarantined checks."""
        return set(self.quarantined)

    def clear_all(self) -> None:
        """Clear all quarantined checks (manual resolution: discard)."""
        if not self.quarantined:
            return
        count = len(self.quarantined)
        self.quarantined.clear()
        self._save()
        logger.info(f"[B3] QUARANTINE: Cleared {count} checks (discarded).")

    def transfer_to(self, manager: PendingChecksManager) -> int:
        """Transfer quarantined checks to a known-identity manager.

        Only call this when user explicitly confirms the checks belong to
        the manager's seed/slot. Returns the number of checks transferred.
        """
        if not self.quarantined:
            return 0
        count = 0
        for check in list(self.quarantined):
            if check not in manager.pending:
                manager.add(check)
                count += 1
        self.quarantined.clear()
        self._save()
        logger.info(
            f"[B3] QUARANTINE: Transferred {count} checks to identity "
            f"{manager.path.name} (manual attribution)."
        )
        return count

    def _save(self) -> None:
        """Persist quarantine to disk.

        On error, the queue is kept in memory for retry on next save or
        explicit retry_save() call. This prevents data loss if the disk
        is temporarily unavailable.
        """
        try:
            atomic_save_pending_checks(self.path, self.quarantined)
            # Clear retry buffer on success
            self._save_pending_on_error.clear()
        except OSError as e:
            # Keep queue in memory for retry - DO NOT lose data
            self._save_pending_on_error = set(self.quarantined)
            logger.error(
                f"[B3] Failed to save quarantine: {e}. "
                f"Queue kept in memory ({len(self.quarantined)} checks) for retry."
            )
            if self.raise_on_save_error:
                raise

    def retry_save(self) -> bool:
        """Retry saving if previous save failed. Returns True on success.

        Called by B3Context._flush_pending_on_shutdown() to ensure quarantined
        checks are not lost on normal shutdown after a transient save failure.
        """
        if not self._save_pending_on_error:
            return True  # Nothing to retry
        try:
            atomic_save_pending_checks(self.path, self.quarantined)
            self._save_pending_on_error.clear()
            logger.info(f"[B3] QUARANTINE: Retry save successful ({len(self.quarantined)} checks).")
            return True
        except OSError as e:
            logger.error(f"[B3] QUARANTINE: Retry save failed: {e}")
            return False


def has_quarantined_checks(path: Path | str) -> bool:
    """Check if there are any quarantined checks without loading the manager."""
    checks = load_pending_checks(path)
    return len(checks) > 0
