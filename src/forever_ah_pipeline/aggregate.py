import pandas as pd
import numpy as np
from datetime import datetime
from collections import Counter
from dataclasses import dataclass, field

PERCENTILES = {"p05_price": 0.05, "p10_price": 0.10, "p15_price": 0.15, "p20_price": 0.20, "median_price": 0.5}
KEYS = ["item_id", "variant_key"]
OFFER_COLUMNS = ["item_id", "variant_key", "unit_price", "quantity"]

# Reasons why an auction entry is invalid, counted per field in OfferStats.invalid_reasons.
MISSING = "missing"
WRONG_TYPE = "wrong_type"
NON_POSITIVE = "non_positive"


@dataclass
class OfferStats:
    """Entry counts of one snapshot: total_entries = offers + skipped_bids + invalid_entries."""
    total_entries: int = 0
    skipped_bids: int = 0
    invalid_entries: int = 0
    # (field, reason) -> count; an entry with several problems is counted once per problem.
    invalid_reasons: Counter[tuple[str, str]] = field(default_factory=Counter)


def _positive_int_problem(container: dict, key: str, field_name: str) -> tuple[str, str] | None:
    """(field_name, reason) if container[key] is missing, not an int or not positive; None if it is valid."""
    if key not in container:
        return field_name, MISSING
    value = container[key]
    # type() instead of isinstance(): bool is a subclass of int, so True would pass as 1.
    if type(value) is not int:
        return field_name, WRONG_TYPE
    if value <= 0:
        return field_name, NON_POSITIVE
    return None


def _bonus_lists_problem(item: dict) -> tuple[str, str] | None:
    """bonus_lists is optional; if present, it must be a list of ints (an empty list is valid)."""
    if "bonus_lists" not in item:
        return None
    bonus_lists = item["bonus_lists"]
    if type(bonus_lists) is not list or any(type(bonus) is not int for bonus in bonus_lists):
        return "bonus_lists", WRONG_TYPE
    return None


def _entry_problems(entry: object, endpoint: str) -> list[tuple[str, str]]:
    """All problems of one auction entry as (field, reason) pairs; an empty list means the entry is valid."""
    if not isinstance(entry, dict):
        # Without a dict, none of the fields can be read.
        return [("entry", WRONG_TYPE)]

    problems: list[tuple[str, str] | None] = []
    item = entry.get("item")
    if "item" not in entry:
        problems.append(("item", MISSING))
    elif not isinstance(item, dict):
        problems.append(("item", WRONG_TYPE))
    else:
        problems.append(_positive_int_problem(item, "id", "item.id"))
    problems.append(_positive_int_problem(entry, "quantity", "quantity"))

    if endpoint == "commodities":
        problems.append(_positive_int_problem(entry, "unit_price", "unit_price"))
    else:
        # Both are optional in auctions: an auction without buyout is a bid.
        if "buyout" in entry:
            problems.append(_positive_int_problem(entry, "buyout", "buyout"))
        if isinstance(item, dict):
            problems.append(_bonus_lists_problem(item))
    return [problem for problem in problems if problem is not None]


def offers_to_frame(snapshot: dict, endpoint: str) -> tuple[pd.DataFrame, OfferStats]:
    """One row per offer (columns: OFFER_COLUMNS) and the entry counts of the snapshot.

    Invalid entries and auctions without buyout (bids) are skipped and counted in the stats.
    Raises ValueError if "auctions" is missing, empty or not a list: that is an error of
    the whole snapshot (e.g. a changed API response), not an empty market.
    """
    entries = snapshot.get("auctions")
    if not isinstance(entries, list) or not entries:
        raise ValueError("Snapshot has no auction entries: 'auctions' is missing, empty or not a list")

    stats = OfferStats(total_entries=len(entries))
    rows = []
    for auction in entries:
        problems = _entry_problems(auction, endpoint)
        if problems:
            stats.invalid_entries += 1
            stats.invalid_reasons.update(problems)
            continue

        item = auction["item"]

        if endpoint == "commodities":
            unit_price = auction["unit_price"]
            variant_key = ""
        else:
            if "buyout" not in auction:
                stats.skipped_bids += 1
                continue
            unit_price = auction["buyout"] // auction["quantity"]
            variant_key = ",".join(str(b) for b in sorted(item.get("bonus_lists", [])))

        rows.append({
            "item_id": auction["item"]["id"],    
            "variant_key": variant_key,
            "unit_price": unit_price,
            "quantity": auction["quantity"],
        })
    return pd.DataFrame(rows, columns=OFFER_COLUMNS), stats


def weighted_quantile(prices: pd.Series, weights: pd.Series, q: float) -> float:
    """Najniższa cena, do której (włącznie) wystawiono co najmniej q wszystkich sztuk."""
    order = np.argsort(prices.to_numpy())
    sorted_prices = prices.to_numpy()[order]
    sorted_weights = weights.to_numpy()[order] 
    cumulative = np.cumsum(sorted_weights)
    threshold = q * cumulative[-1]
    index = np.searchsorted(cumulative, threshold)
    return float(sorted_prices[index])


def aggregate_offers(offers: pd.DataFrame, snapshot_ts: datetime, house_id: int, endpoint: str) -> pd.DataFrame:
    df = offers.sort_values(KEYS + ["unit_price"])
    df["cum_qty"] = df.groupby(KEYS)["quantity"].cumsum()         
    df["total_qty"] = df.groupby(KEYS)["quantity"].transform("sum")  

    result = df.groupby(KEYS).agg(
        min_price=("unit_price", "min"),
        total_quantity=("quantity", "sum"),   
        n_offers=("unit_price", "size"),
    )
    for column, q in PERCENTILES.items():
        reached = df[df["cum_qty"] >= q * df["total_qty"]]                
        result[column] = reached.groupby(KEYS)["unit_price"].first()

    result = result.reset_index()
    result["snapshot_ts"] = snapshot_ts
    result["house_id"] = house_id
    result["endpoint"] = endpoint
    return result