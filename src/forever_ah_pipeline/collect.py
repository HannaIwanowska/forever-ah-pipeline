from dataclasses import dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime

import requests

from forever_ah_pipeline.config import CollectionConfig


@dataclass
class Snapshot:
    house_id: int
    endpoint: str
    data: dict
    last_modified: datetime
    last_modified_header: str


def fetch_snapshot(
    config: CollectionConfig,
    session: requests.Session,
    house_id: int,
    endpoint: str,
    token: str,
    if_modified_since: str | None = None,
) -> Snapshot | None:
    headers = {"Authorization": f"Bearer {token}"}
    if if_modified_since:
        headers["If-Modified-Since"] = if_modified_since 

    suffix = "/commodities" if endpoint == "commodities" else ""
    url = f"{config.api_base}/data/wow/ruleset/{config.ruleset_id}/auctions/{house_id}{suffix}"

    response = session.get(
        url,
        params={"namespace": config.namespace, "locale": "en_GB"},
        headers=headers,
        timeout=30,
    )

    if response.status_code == 304: 
        return None

    response.raise_for_status()
    header_value = response.headers["Last-Modified"]
    last_modified = parsedate_to_datetime(header_value)
    if last_modified.tzinfo is None:
        raise ValueError(f"Last-Modified header has no timezone: {header_value}")

    return Snapshot(
        house_id=house_id,
        endpoint=endpoint,
        data=response.json(),
        last_modified=last_modified,
        last_modified_header=header_value,
    )


def fetch_all_snapshots(
    config: CollectionConfig,
    session: requests.Session,
    token: str,
    last_modified: dict[str, str],
) -> list[Snapshot]: 
    results: list[Snapshot] = []
    for house_id in config.houses:
        for endpoint in config.endpoints:
            key = f"{house_id}/{endpoint}"
            snapshot = fetch_snapshot(
                config=config,
                session=session,
                house_id=house_id,
                endpoint=endpoint, 
                token=token, 
                if_modified_since=last_modified.get(key))
            if snapshot is not None:
                results.append(snapshot)
    return results
