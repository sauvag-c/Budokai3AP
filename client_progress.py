"""Reconnect-safe progress derived from the Archipelago item list.

The client used to keep running counters and unlock sets, then reset only
some of them on reconnect. These helpers rebuild that state from the
authoritative received-item names so a replay cannot drop unlocks or
double-count Zenie, restocks, or rank-ups.
"""

from __future__ import annotations

from typing import Iterable, Mapping

ZENIE_AMOUNTS = {
    "Zenie x500": 500,
    "Zenie x1000": 1000,
    "Zenie x2000": 2000,
}

SAGA_UNLOCK_IDS = {
    "Frieza Saga Unlock": 0x01,
    "Cell Saga Unlock": 0x02,
    "Buu Saga Unlock": 0x03,
}


def starting_character_name(slot_data: Mapping | None) -> str:
    """Return the DU character name without the trailing ' DU' suffix."""
    starting = "Goku DU"
    if slot_data:
        starting = str(slot_data.get("starting_character", starting) or starting)
    return starting[:-3] if starting.endswith(" DU") else starting


def zenie_total_from_names(names: Iterable[str]) -> int:
    """Sum every Zenie filler item in a received-item name list."""
    return sum(ZENIE_AMOUNTS.get(name, 0) for name in names)


def zenie_delta(due: int, already_applied: int) -> int:
    """Zenie still owed after a previous grant. Never negative."""
    return max(0, int(due) - int(already_applied))


def progress_from_item_names(starting_character: str, names: Iterable[str]) -> dict:
    """Rebuild unlocks and counters from the full received-item history."""
    unlocked_characters = {starting_character}
    unlocked_fighters: set[str] = set()
    granted_skills: set[str] = set()
    granted_capsules: set[str] = set()
    unlocked_sagas: set[int] = set()
    restocks_received = 0
    da_rank_ups = 0
    da_ticket = False

    for name in names:
        if name.endswith(" DU"):
            unlocked_characters.add(name[:-3])
        elif name.startswith("Fighter: "):
            unlocked_fighters.add(name[len("Fighter: "):])
        elif name.startswith("Skill: "):
            granted_skills.add(name[len("Skill: "):])
        elif name.startswith("Capsule: "):
            granted_capsules.add(name[len("Capsule: "):])
        elif name in SAGA_UNLOCK_IDS:
            unlocked_sagas.add(SAGA_UNLOCK_IDS[name])
        elif name == "Shop Restock":
            restocks_received = min(restocks_received + 1, 4)
        elif name == "Dragon Arena Rank Up":
            da_rank_ups += 1
        elif name == "Dragon Arena Ticket":
            da_ticket = True

    return {
        "unlocked_characters": unlocked_characters,
        "unlocked_fighters": unlocked_fighters,
        "granted_skills": granted_skills,
        "granted_capsules": granted_capsules,
        "unlocked_sagas": unlocked_sagas,
        "restocks_received": restocks_received,
        "da_rank_ups": da_rank_ups,
        "da_ticket": da_ticket,
        "zenie_due": zenie_total_from_names(names),
    }


def received_index_after_list_reset(last_index: int, received_count: int) -> int:
    """Archipelago rebuilds items_received from index 0 after a reconnect.

    If the stored cursor is past the new list, the next slice would be empty
    and previously received unlocks would never be applied again.
    """
    if last_index > received_count:
        return 0
    return last_index
