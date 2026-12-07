import os
import requests
from dotenv import load_dotenv
import json

load_dotenv() 

CLIENT_ID = os.getenv("CLIENT_ID")
CLIENT_SECRET = os.getenv("CLIENT_SECRET")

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


def api_get(path: str, token: str, namespace: str = NAMESPACE) -> dict:
    response = requests.get(
        API_BASE + path,
        params={"namespace": NAMESPACE, "locale": "en_GB"},
        headers={"Authorization": f"Bearer {token}"}, 
        timeout=30,
    )
    response.raise_for_status()
    return response.json()


if __name__ == "__main__":
    token = get_access_token(CLIENT_ID, CLIENT_SECRET)

    HERBS = {"Peacebloom": 2447, "Silverleaf": 765, "Earthroot": 2449}


    def find_item(auctions: list[dict], item_id: int) -> list[dict]:
        return [a for a in auctions if a["item"]["id"] == item_id] 


    for house_id in [110, 111]:
        data = api_get(f"/data/wow/ruleset/2/auctions/{house_id}/commodities", token)
        commodities = data.get("auctions", [])

        for name, item_id in HERBS.items():
            matches = find_item(commodities, item_id)
            if not matches:
                print(house_id, name, "brak w commodities")
                continue

            min_price = min(a["unit_price"] for a in matches)
            total_quantity = sum(a["quantity"] for a in matches) 
            print(house_id, name, min_price, "miedzi,", total_quantity, "szt.")