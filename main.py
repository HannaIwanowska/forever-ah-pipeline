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


def api_get(path: str, token: str) -> dict:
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

    # rulesets = api_get("/data/wow/ruleset/index", token)
    # print(rulesets)

    # auction_houses = api_get("/data/wow/ruleset/2/auctions/", token)
    # print(json.dumps(auction_houses, indent=2))


    ALLIANCE_IDS = [110, 111, 112, 119, 123]

    for house_id in ALLIANCE_IDS:
        data = api_get(f"/data/wow/ruleset/2/auctions/{house_id}/commodities", token)  

        print(house_id, data.keys())
        auctions = data.get("auctions", []) 
        print("liczba aukcji:", len(auctions))  

        if auctions:
            print(json.dumps(auctions[0], indent=2)) 