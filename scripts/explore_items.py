import gzip
import json
from collections import Counter
from pathlib import Path


SNAPSHOT_PATH = Path("data/raw/auctions_111/20261220T030234Z.json.gz")


def load_snapshot(path: Path) -> dict:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def explore_item_fields(snapshot: dict, n_examples: int = 5) -> None:
    auctions = snapshot["auctions"]

    context_counts = Counter()
    modifier_types = Counter()
    examples = []

    for auction in auctions:
        item = auction["item"]

        if "context" in item:
            context_counts[item["context"]] += 1

        for modifier in item.get("modifiers", []):
            modifier_types[modifier["type"]] += 1

        if "modifiers" in item and len(examples) < n_examples:
            examples.append(item)

    print("Wartości context (najczęstsze):", context_counts.most_common(10))
    print("Typy modyfikatorów:", modifier_types.most_common())
    print("Przykłady:")
    for example in examples:
        print(json.dumps(example, indent=2))


def explore_modifier_28(snapshot: dict) -> None:
    auctions = snapshot["auctions"]
    value_counts = Counter()
    prices = {}  

    for auction in auctions:
        item = auction["item"]
        if "buyout" not in auction:
            continue  
        for modifier in item.get("modifiers", []):
            if modifier["type"] == 28:
                value = modifier["value"]  
                value_counts[value] += 1
                item_prices = prices.setdefault(item["id"], {})
                item_prices.setdefault(value, []).append(auction["buyout"])  

    print("Liczba różnych wartości:", len(value_counts))
    print("Najczęstsze wartości:", value_counts.most_common(10))

    shown = 0
    for item_id, by_value in prices.items():
        if len(by_value) >= 3:
            print(item_id)
            for value, buyouts in sorted(by_value.items()):
                print("  ", value, "ofert:", len(buyouts), "min cena:", min(buyouts))
            shown += 1
            if shown == 5:
                break

if __name__ == "__main__":
    snapshot = load_snapshot(SNAPSHOT_PATH)
    # explore_item_fields(snapshot)
    explore_modifier_28(snapshot)
