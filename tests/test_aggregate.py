"""Entry validation and counts in offers_to_frame, and the aggregates of aggregate_offers."""

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pytest

from forever_ah_pipeline.aggregate import OFFER_COLUMNS, PERCENTILES, WRONG_TYPE, aggregate_offers, offers_to_frame, weighted_quantile

SNAPSHOT_TS = datetime(2026, 12, 20, 3, 0, tzinfo=timezone.utc)
VALID_COMMODITY = {"item": {"id": 765}, "quantity": 1, "unit_price": 100}
TABLE_SCHEMA_PATH = Path(__file__).resolve().parents[1] / "infra" / "item_prices_schema.json"


def offer_frame(rows: list[tuple[int, str, int, int]]) -> pd.DataFrame:
    """(item_id, variant_key, unit_price, quantity) tuples -> offers as offers_to_frame returns them."""
    return pd.DataFrame(rows, columns=OFFER_COLUMNS)


# --- offers_to_frame ---------------------------------------------------------


@pytest.mark.parametrize(
    "snapshot",
    [
        pytest.param({"auctions": []}, id="empty_list"),
        pytest.param({"_links": {}}, id="no_auctions_key"),
    ],
)
def test_snapshot_without_auction_entries_raises_value_error(snapshot):
    with pytest.raises(ValueError, match="no auction entries"):
        offers_to_frame(snapshot, "commodities")


def test_total_entries_counts_offers_bids_and_invalid_entries():
    snapshot = {
        "auctions": [
            {"item": {"id": 765}, "quantity": 1, "buyout": 100},
            {"item": {"id": 765}, "quantity": 2, "buyout": 300},
            {"item": {"id": 765}, "quantity": 1},  # bid
            {"item": {"id": 765}, "quantity": 0, "buyout": 100},  # invalid
        ]
    }

    frame, stats = offers_to_frame(snapshot, "auctions")

    assert stats.total_entries == 4
    assert len(frame) == 2
    assert stats.skipped_bids == 1
    assert stats.invalid_entries == 1


def test_auctions_without_buyout_are_counted_as_bids():
    snapshot = {
        "auctions": [
            {"item": {"id": 765}, "quantity": 1, "buyout": 100},
            {"item": {"id": 765}, "quantity": 1},
            {"item": {"id": 2447}, "quantity": 5},
        ]
    }

    frame, stats = offers_to_frame(snapshot, "auctions")

    assert stats.skipped_bids == 2
    assert stats.invalid_entries == 0
    assert len(frame) == 1


def test_entry_without_buyout_and_with_another_problem_is_invalid_not_bid():
    snapshot = {"auctions": [{"item": {"id": 765}, "quantity": 0}]}

    frame, stats = offers_to_frame(snapshot, "auctions")

    assert stats.skipped_bids == 0
    assert stats.invalid_entries == 1
    assert frame.empty


@pytest.mark.parametrize(
    ("entry", "problem"),
    [
        pytest.param(
            {"item": {"id": 765}, "quantity": 1, "unit_price": "100"}, ("unit_price", WRONG_TYPE), id="price_as_text"
        ),
        pytest.param(
            {"item": {"id": 765}, "quantity": 1, "unit_price": 99.5}, ("unit_price", WRONG_TYPE), id="price_as_float"
        ),
        pytest.param(
            {"item": {"id": 765}, "quantity": True, "unit_price": 100}, ("quantity", WRONG_TYPE), id="quantity_as_true"
        ),
        pytest.param(
            {"item": {"id": 765}, "quantity": None, "unit_price": 100}, ("quantity", WRONG_TYPE), id="quantity_as_null"
        ),
        pytest.param(
            {"item": {"id": "765"}, "quantity": 1, "unit_price": 100}, ("item.id", WRONG_TYPE), id="item_id_as_text"
        ),
    ],
)
def test_wrong_type_counts_as_invalid_entry(entry, problem):
    snapshot = {"auctions": [VALID_COMMODITY, entry]}

    frame, stats = offers_to_frame(snapshot, "commodities")

    assert stats.invalid_entries == 1
    assert stats.invalid_reasons == Counter({problem: 1})
    assert len(frame) == 1


def test_variant_key_does_not_depend_on_bonus_lists_order():
    snapshot = {
        "auctions": [
            {"item": {"id": 765, "bonus_lists": [2, 1]}, "quantity": 1, "buyout": 100},
            {"item": {"id": 765, "bonus_lists": [1, 2]}, "quantity": 1, "buyout": 200},
        ]
    }

    frame, _ = offers_to_frame(snapshot, "auctions")

    assert frame["variant_key"].tolist() == ["1,2", "1,2"]


@pytest.mark.parametrize(
    "item",
    [
        pytest.param({"id": 765}, id="no_bonus_lists_key"),
        pytest.param({"id": 765, "bonus_lists": []}, id="empty_bonus_lists"),
    ],
)
def test_no_bonus_lists_gives_empty_variant_key(item):
    snapshot = {"auctions": [{"item": item, "quantity": 1, "buyout": 100}]}

    frame, _ = offers_to_frame(snapshot, "auctions")

    assert frame["variant_key"].tolist() == [""]


def test_commodities_use_unit_price():
    snapshot = {"auctions": [{"item": {"id": 765}, "quantity": 4, "unit_price": 150}]}

    frame, _ = offers_to_frame(snapshot, "commodities")

    # unit_price as given, not divided by quantity as buyout is in auctions.
    assert frame.to_dict("records") == [{"item_id": 765, "variant_key": "", "unit_price": 150, "quantity": 4}]


# --- aggregate_offers --------------------------------------------------------


def test_aggregate_offers_with_ten_single_unit_offers():
    prices = [70, 10, 100, 40, 20, 90, 30, 60, 50, 80]  # not sorted on purpose
    frame = offer_frame([(765, "", price, 1) for price in prices])

    result = aggregate_offers(frame, SNAPSHOT_TS, 111, "commodities")

    assert len(result) == 1
    row = result.iloc[0]
    assert row["min_price"] == 10
    assert row["total_quantity"] == 10
    assert row["n_offers"] == 10
    # Lowest price at which the cumulative quantity (1, 2, ..., 10) reaches q * 10 units.
    assert row[list(PERCENTILES)].to_dict() == {
        "p05_price": 10,
        "p10_price": 10,
        "p15_price": 20,
        "p20_price": 20,
        "median_price": 50,
    }


def test_percentiles_are_weighted_by_quantity():
    frame = offer_frame([(765, "", 10, 1), (765, "", 20, 1), (765, "", 30, 8)])

    result = aggregate_offers(frame, SNAPSHOT_TS, 111, "commodities")

    row = result.iloc[0]
    # Cumulative quantity 1, 2, 10: half of the 10 units is reached only at 30,
    # although 20 is the middle offer.
    assert row[list(PERCENTILES)].to_dict() == {
        "p05_price": 10,
        "p10_price": 10,
        "p15_price": 20,
        "p20_price": 20,
        "median_price": 30,
    }


def test_single_offer_gives_its_price_for_every_percentile():
    frame = offer_frame([(765, "", 250, 3)])

    result = aggregate_offers(frame, SNAPSHOT_TS, 111, "commodities")

    row = result.iloc[0]
    assert row["min_price"] == 250
    assert row["total_quantity"] == 3
    assert row["n_offers"] == 1
    assert row[list(PERCENTILES)].to_dict() == dict.fromkeys(PERCENTILES, 250)


def test_items_and_variants_are_aggregated_separately():
    frame = offer_frame(
        [
            (765, "", 100, 1),
            (765, "", 200, 1),
            (765, "1,2", 500, 1),
            (2447, "", 30, 5),
        ]
    )

    result = aggregate_offers(frame, SNAPSHOT_TS, 114, "auctions")

    assert result[["item_id", "variant_key", "min_price", "n_offers"]].to_dict("records") == [
        {"item_id": 765, "variant_key": "", "min_price": 100, "n_offers": 2},
        {"item_id": 765, "variant_key": "1,2", "min_price": 500, "n_offers": 1},
        {"item_id": 2447, "variant_key": "", "min_price": 30, "n_offers": 1},
    ]
    assert (result["snapshot_ts"] == SNAPSHOT_TS).all()
    assert (result["house_id"] == 114).all()
    assert (result["endpoint"] == "auctions").all()


# --- BigQuery table schema ---------------------------------------------------


def bigquery_type(arrow_type: pa.DataType) -> str:
    """BigQuery type of a Parquet column; any other type is returned under its Arrow name."""
    if pa.types.is_int64(arrow_type):
        return "INT64"
    if pa.types.is_string(arrow_type) or pa.types.is_large_string(arrow_type):
        return "STRING"
    # The table stores points in time, so a timestamp without a time zone does not match.
    if pa.types.is_timestamp(arrow_type) and arrow_type.tz is not None:
        return "TIMESTAMP"
    return str(arrow_type)


@pytest.mark.parametrize(
    ("endpoint", "entry"),
    [
        pytest.param("commodities", {"item": {"id": 765}, "quantity": 2, "unit_price": 100}, id="commodities"),
        # 101 / 2 is not a whole number, so the unit price has to be rounded.
        pytest.param("auctions", {"item": {"id": 765}, "quantity": 2, "buyout": 101}, id="auctions"),
    ],
)
def test_aggregates_match_bigquery_table_schema(endpoint, entry):
    table_schema = json.loads(TABLE_SCHEMA_PATH.read_text(encoding="utf-8"))
    expected = {column["name"]: column["type"] for column in table_schema}

    # Start from a snapshot, because the type of the prices is decided in offers_to_frame.
    offers, _ = offers_to_frame({"auctions": [entry]}, endpoint)
    result = aggregate_offers(offers, SNAPSHOT_TS, 111, endpoint)

    # Column order is not compared: Parquet columns are matched by name.
    parquet_schema = pa.Schema.from_pandas(result, preserve_index=False)
    assert {column.name: bigquery_type(column.type) for column in parquet_schema} == expected


# --- weighted_quantile -------------------------------------------------------


def test_weighted_quantile_returns_lowest_price_reaching_share_of_quantity():
    prices = pd.Series([4,2,1])
    weights = pd.Series([7,2,1])
    q = 0.15

    quantile = weighted_quantile(prices, weights, q)

    assert quantile == 2
