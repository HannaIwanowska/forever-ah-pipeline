import pandas as pd
import numpy as np
from datetime import datetime

PERCENTILES = {"p05_price": 0.05, "p10_price": 0.10, "p15_price": 0.15, "p20_price": 0.20, "median_price": 0.5}
KEYS = ["item_id", "variant_key"]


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


def aggregate_offers(offers: pd.DataFrame, snapshot_ts: datetime, house_id: int, endpoint: str) -> pd.DataFrame:
    df = offers.sort_values(KEYS + ["unit_price"])
    df["cum_qty"] = df.groupby(KEYS)["quantity"].cumsum()          # TODO: suma narastająca w grupie
    df["total_qty"] = df.groupby(KEYS)["quantity"].transform("sum")  # TODO: łączna liczba sztuk w grupie, w każdym wierszu

    result = df.groupby(KEYS).agg(
        min_price=("unit_price", "min"),
        total_quantity=("quantity", "sum"),   # TODO
        n_offers=("unit_price", "size"),
    )
    for column, q in PERCENTILES.items():
        reached = df[df["cum_qty"] >= q * df["total_qty"]]                 # TODO: wiersze, gdzie suma narastająca >= q * łączna liczba sztuk
        result[column] = reached.groupby(KEYS)["unit_price"].first()

    result = result.reset_index()
    result["snapshot_ts"] = snapshot_ts
    result["house_id"] = house_id
    result["endpoint"] = endpoint
    return result