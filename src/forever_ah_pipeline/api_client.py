import os
import requests
from dotenv import load_dotenv
import json
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

load_dotenv() 

def get_required_env(name: str) -> str:
    value = os.getenv(name)
    if not value:  
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


CLIENT_ID = get_required_env("CLIENT_ID")
CLIENT_SECRET = get_required_env("CLIENT_SECRET")

TOKEN_URL = "https://oauth.battle.net/token"
API_BASE = "https://eu.api.blizzard.com"
NAMESPACE = "dynamic-forever-eu"

MAX_RETRIES = 3
BACKOFF_FACTOR = 1
RETRY_STATUS_CODES = frozenset([429, *range(500, 600)])


def create_session() -> requests.Session:
    retry = Retry(
        total=MAX_RETRIES,
        backoff_factor=BACKOFF_FACTOR,
        status_forcelist=RETRY_STATUS_CODES,
        allowed_methods=frozenset({"GET", "POST"}),
        # Return the last response instead of raising RetryError,
        # so raise_for_status() reports the actual status code.
        raise_on_status=False,
    )
    session = requests.Session()
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


def get_access_token(session: requests.Session, client_id: str, client_secret: str) -> str:
    response = session.post(
        TOKEN_URL,
        data={"grant_type": "client_credentials"}, 
        auth=(client_id, client_secret), 
        timeout=10,
    )
    response.raise_for_status()
    return response.json()["access_token"]


def api_get(path: str, 
            token: str, 
            namespace: str = NAMESPACE,
            params: dict | None = None
            ) -> dict:
    all_params = {"namespace": namespace, "locale": "en_GB"}
    if params:
        all_params.update(params)

    response = requests.get(
        API_BASE + path,
        params=all_params,
        headers={"Authorization": f"Bearer {token}"}, 
        timeout=30,
    )
    response.raise_for_status()
    return response.json()