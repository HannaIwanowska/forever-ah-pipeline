from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass
class CollectionConfig:
    region: str
    ruleset_id: int
    houses: dict[int, str]
    endpoints: tuple[str, ...]
    bucket_name: str
    aggregates_table: str
    bigquery_location: str

    @property
    def api_base(self) -> str:
        return f"https://{self.region}.api.blizzard.com"

    @property
    def namespace(self) -> str:
        return f"dynamic-forever-{self.region}"


def load_config(path: Path) -> CollectionConfig:
    with path.open(encoding="utf-8") as f:
        raw = yaml.safe_load(f) 

    return CollectionConfig(
        region=raw["region"],
        ruleset_id=raw["ruleset_id"],
        houses=raw["houses"],
        endpoints=raw["endpoints"],
        bucket_name=raw["bucket_name"],
        aggregates_table=raw["aggregates_table"],
        bigquery_location=raw["bigquery_location"],
    )