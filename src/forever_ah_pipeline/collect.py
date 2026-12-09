from dataclasses import dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime

import requests

from forever_ah_pipeline.api_client import API_BASE, NAMESPACE


@dataclass
class Snapshot:
    data: dict
    last_modified: datetime   # czas snapshotu do nazw plików i analiz
    last_modified_header: str  # surowa wartość do odesłania w If-Modified-Since


def fetch_snapshot(path: str, token: str, if_modified_since: str | None = None) -> Snapshot | None:
    headers = {"Authorization": f"Bearer {token}"}
    if if_modified_since:
        headers["If-Modified-Since"] = if_modified_since 

    response = requests.get(
        API_BASE + path,
        params={"namespace": NAMESPACE, "locale": "en_GB"},
        headers=headers,
        timeout=30,
    )

    if response.status_code == 304: 
        return None

    response.raise_for_status()
    header_value = response.headers["Last-Modified"]
    return Snapshot(
        data=response.json(),
        last_modified=parsedate_to_datetime(header_value),
        last_modified_header=header_value,
    )