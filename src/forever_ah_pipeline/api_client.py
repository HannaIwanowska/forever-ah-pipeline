import os
import requests
from dotenv import load_dotenv
import json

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


def get_access_token(client_id: str, client_secret: str) -> str:
    response = requests.post(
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