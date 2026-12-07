import os
import requests
from dotenv import load_dotenv
import json

load_dotenv()  # wczytuje zmienne z pliku .env do zmiennych środowiskowych

CLIENT_ID = os.getenv("CLIENT_ID")
CLIENT_SECRET = os.getenv("CLIENT_SECRET")

TOKEN_URL = "https://oauth.battle.net/token"
API_BASE = "https://eu.api.blizzard.com"
NAMESPACE = "dynamic-forever-eu"


def get_access_token(client_id: str, client_secret: str) -> str:
    response = requests.post(
        TOKEN_URL,
        data={"grant_type": "client_credentials"},  # LUKA 2: jaki przepływ OAuth używamy?
        auth=(client_id, client_secret),  # HTTP Basic Auth
        timeout=10,
    )
    response.raise_for_status()
    # LUKA 3: odpowiedź to JSON. Wyciągnij z niego access token i go zwróć.
    return response.json()["access_token"]


def api_get(path: str, token: str) -> dict:
    response = requests.get(
        API_BASE + path,
        params={"namespace": NAMESPACE, "locale": "en_GB"},
        headers={"Authorization": f"Bearer {token}"},  # LUKA 4: nagłówek Authorization w formacie "Bearer <token>"
        timeout=30,
    )
    response.raise_for_status()
    return response.json()


if __name__ == "__main__":
    token = get_access_token(CLIENT_ID, CLIENT_SECRET)

    rulesets = api_get("/data/wow/ruleset/index", token)
    print(rulesets)

    # LUKA 5: pobierz indeks domów aukcyjnych dla ruleset 2
    # (pamiętaj o ukośniku na końcu ścieżki) i wypisz go
    auction_houses = api_get("/data/wow/ruleset/2/auctions/", token)
    print(json.dumps(auction_houses, indent=2))