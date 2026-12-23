import pandas as pd
import numpy as np


def offers_to_frame(snapshot: dict, endpoint: str) -> pd.DataFrame:
    """Jeden wiersz na ofertę: item_id, variant_key, unit_price, quantity, time_left."""
    rows = []
    for auction in snapshot["auctions"]:
        item = auction["item"]

        if endpoint == "commodities":
            unit_price = auction["unit_price"]
            variant_key = ""
        else:
            if "buyout" not in auction:
                continue
            unit_price = auction["buyout"] / auction["quantity"]
            variant_key = ",".join(str(b) for b in sorted(item.get("bonus_lists", [])))

        rows.append({
            "item_id": auction["item"]["id"],     # TODO
            "variant_key": variant_key,
            "unit_price": unit_price,
            "quantity": auction["quantity"],    # TODO
            "time_left": auction["time_left"],   # TODO
        })
    return pd.DataFrame(rows)


def weighted_quantile(prices: pd.Series, weights: pd.Series, q: float) -> float:
    """Najniższa cena, do której (włącznie) wystawiono co najmniej q wszystkich sztuk."""
    order = np.argsort(prices.to_numpy())
    sorted_prices = prices.to_numpy()[order]
    sorted_weights = weights.to_numpy()[order] 
    cumulative = np.cumsum(sorted_weights)
    threshold = q * max(cumulative)
    index = np.searchsorted(cumulative, threshold)
    return float(sorted_prices[index])


def summarize_group(group: pd.DataFrame) -> pd.Series:
    """Miary dla ofert jednego przedmiotu i wariantu."""
    # cheapest = group.loc[group["unit_price"].idxmin()]   # wiersz najtańszej oferty
    # time_left_counts = group["time_left"].value_counts()  # np. {"LONG": 5, "SHORT": 2}

    return pd.Series({
        "min_price": group["unit_price"].min(),
        "p05_price": weighted_quantile(group["unit_price"], group["quantity"], 0.05),
        "p10_price": weighted_quantile(group["unit_price"], group["quantity"], 0.1),
        "p15_price": weighted_quantile(group["unit_price"], group["quantity"], 0.15),
        "p20_price": weighted_quantile(group["unit_price"], group["quantity"], 0.2),
        "median_price": weighted_quantile(group["unit_price"], group["quantity"], 0.5), 
        "total_quantity": group["quantity"].sum(), 
        "n_offers": len(group),
        # "time_left_of_cheapest": cheapest["time_left"],
        # "n_short": int(time_left_counts.get("SHORT", 0)),
        # "n_medium": int(time_left_counts.get("MEDIUM", 0)),
        # "n_long": int(time_left_counts.get("LONG", 0)),
        # "n_very_long": int(time_left_counts.get("VERY_LONG", 0)),
    })


def aggregate_offers(offers: pd.DataFrame, snapshot_ts: str, house_id: int, endpoint: str) -> pd.DataFrame:
    aggregated = (
        offers.groupby(["item_id", "variant_key"])
        .apply(summarize_group)
        .reset_index()  # item_id i variant_key z indeksu z powrotem do kolumn
    )
    aggregated["snapshot_ts"] = snapshot_ts
    aggregated["house_id"] = house_id
    aggregated["endpoint"] = endpoint
    return aggregated