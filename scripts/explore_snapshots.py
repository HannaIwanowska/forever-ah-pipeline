"""Explore the structure of auction and commodity snapshots for one auction house.

Prints a report to the terminal only; no API data is written to disk.
Run with: uv run scripts/explore_snapshots.py
"""

from collections import Counter, defaultdict
from pathlib import Path

import requests

from forever_ah_pipeline.api_client import CLIENT_ID, CLIENT_SECRET, create_session, get_access_token
from forever_ah_pipeline.collect import fetch_snapshot
from forever_ah_pipeline.config import CollectionConfig, load_config

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = PROJECT_ROOT / "config" / "collection.yaml"

HOUSE_ID = 111
MAX_CATEGORIES = 20
TOP_VARIANTS = 10


def check_house_configured(config: CollectionConfig, house_id: int) -> None:
    if house_id not in config.houses:
        raise RuntimeError(f"House {house_id} is not listed in {CONFIG_PATH}")


def fetch_entries(
    config: CollectionConfig, session: requests.Session, token: str, house_id: int, endpoint: str
) -> list[dict]:
    snapshot = fetch_snapshot(
        config=config, session=session, house_id=house_id, endpoint=endpoint, token=token
    )
    if snapshot is None:
        raise RuntimeError(f"No snapshot returned for {house_id}/{endpoint}")

    auctions = snapshot.data.get("auctions")
    if not isinstance(auctions, list):
        raise ValueError(
            f"Expected an 'auctions' list for {house_id}/{endpoint}, got {type(auctions).__name__}"
        )

    entries = [entry for entry in auctions if isinstance(entry, dict)]
    skipped = len(auctions) - len(entries)
    if skipped:
        print(f"Skipped {skipped} entries that are not objects")
    return entries


def flatten(entry: dict, prefix: str = "") -> dict[str, object]:
    """Map nested keys to dotted paths, e.g. {"item": {"id": 1}} -> {"item": {...}, "item.id": 1}."""
    flat: dict[str, object] = {}
    for key, value in entry.items():
        path = f"{prefix}{key}"
        flat[path] = value
        if isinstance(value, dict):
            flat.update(flatten(value, prefix=f"{path}."))
    return flat


def print_key_counts(flat_entries: list[dict[str, object]]) -> None:
    total = len(flat_entries)
    present: Counter[str] = Counter()
    nulls: Counter[str] = Counter()
    for flat in flat_entries:
        for path, value in flat.items():
            present[path] += 1
            if value is None:
                nulls[path] += 1

    print(f"\nKeys (out of {total} entries):")
    for path in sorted(present):
        count = present[path]
        print(
            f"  {path:<25} present {count:>7} ({count / total:6.1%})"
            f"  missing {total - count:>7}  null {nulls[path]:>7}"
        )


def collect_text_values(flat_entries: list[dict[str, object]]) -> dict[str, Counter[str]]:
    values: dict[str, Counter[str]] = defaultdict(Counter)
    for flat in flat_entries:
        for path, value in flat.items():
            if isinstance(value, str):
                values[path][value] += 1
    return values


def print_categorical_fields(flat_entries: list[dict[str, object]]) -> None:
    text_values = collect_text_values(flat_entries)
    print(f"\nText fields (values listed when at most {MAX_CATEGORIES} distinct):")
    if not text_values:
        print("  none")
    for path in sorted(text_values):
        counts = text_values[path]
        if len(counts) > MAX_CATEGORIES:
            print(f"  {path}: {len(counts)} distinct values")
            continue
        print(f"  {path}:")
        for value, count in counts.most_common():
            print(f"    {value:<15} {count:>7}")


def collect_numeric_values(flat_entries: list[dict[str, object]]) -> dict[str, list[float]]:
    values: dict[str, list[float]] = defaultdict(list)
    for flat in flat_entries:
        for path, value in flat.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                values[path].append(value)
    return values


def print_numeric_fields(flat_entries: list[dict[str, object]]) -> None:
    numeric_values = collect_numeric_values(flat_entries)
    print("\nNumeric fields:")
    if not numeric_values:
        print("  none")
    for path in sorted(numeric_values):
        values = numeric_values[path]
        zeros = sum(1 for value in values if value == 0)
        print(
            f"  {path:<25} values {len(values):>7}  min {min(values):>12}"
            f"  max {max(values):>12}  zeros {zeros:>7}"
        )


def count_missing_buyout(entries: list[dict]) -> int:
    return sum(1 for entry in entries if entry.get("buyout") is None)


def get_item_id(entry: dict) -> int | None:
    item = entry.get("item")
    if not isinstance(item, dict):
        return None
    return item.get("id")


def get_bonus_variant(entry: dict) -> tuple[int, ...]:
    """Sorted bonus_lists as a tuple; an empty tuple is the base variant (no bonus_lists)."""
    item = entry.get("item")
    if not isinstance(item, dict):
        return ()
    bonus_lists = item.get("bonus_lists")
    if not bonus_lists:
        return ()
    if not isinstance(bonus_lists, list):
        raise ValueError(f"Unexpected bonus_lists value: {bonus_lists!r}")
    return tuple(sorted(bonus_lists))


def print_bonus_list_summary(entries: list[dict]) -> None:
    variant_counts: Counter[tuple[int, ...]] = Counter()
    variants_by_item: dict[int, set[tuple[int, ...]]] = defaultdict(set)
    entries_without_item_id = 0

    for entry in entries:
        variant = get_bonus_variant(entry)
        variant_counts[variant] += 1
        item_id = get_item_id(entry)
        if item_id is None:
            entries_without_item_id += 1
        else:
            variants_by_item[item_id].add(variant)

    with_bonus_lists = len(entries) - variant_counts[()]
    top_variants = [(variant, count) for variant, count in variant_counts.most_common() if variant]
    multi_variant_items = sum(1 for variants in variants_by_item.values() if len(variants) > 1)

    print("\nBonus lists:")
    print(f"  entries with bonus_lists: {with_bonus_lists} / {len(entries)}")
    print(f"  distinct non-empty combinations: {len(top_variants)}")
    print(f"  top {TOP_VARIANTS} combinations (entries):")
    if not top_variants:
        print("    none")
    for variant, count in top_variants[:TOP_VARIANTS]:
        print(f"    {str(list(variant)):<30} {count:>7}")
    print(
        f"  item ids in more than one variant (no bonus_lists counts as a variant): "
        f"{multi_variant_items} / {len(variants_by_item)}"
    )
    print(f"  entries without item.id (skipped above): {entries_without_item_id}")


def explore_endpoint(
    config: CollectionConfig, session: requests.Session, token: str, house_id: int, endpoint: str
) -> None:
    print(f"\n=== House {house_id} / {endpoint} ===")
    entries = fetch_entries(config, session, token, house_id, endpoint)
    print(f"Entries: {len(entries)}")
    if not entries:
        return

    flat_entries = [flatten(entry) for entry in entries]
    print_key_counts(flat_entries)
    print_categorical_fields(flat_entries)
    print_numeric_fields(flat_entries)
    print(f"\nEntries without buyout: {count_missing_buyout(entries)} / {len(entries)}")
    print_bonus_list_summary(entries)


if __name__ == "__main__":
    config = load_config(CONFIG_PATH)
    check_house_configured(config, HOUSE_ID)
    session = create_session()
    token = get_access_token(session, CLIENT_ID, CLIENT_SECRET)
    for endpoint in config.endpoints:
        explore_endpoint(config, session, token, HOUSE_ID, endpoint)
