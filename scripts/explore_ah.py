import json

from forever_ah_pipeline.api_client import create_session, get_access_token, api_get, CLIENT_ID, CLIENT_SECRET


token = get_access_token(create_session(), CLIENT_ID, CLIENT_SECRET)

HERBS = {"Peacebloom": 2447, "Silverleaf": 765, "Earthroot": 2449, "Liferoot":3357}


def find_item(auctions: list[dict], item_id: int) -> list[dict]:
        return [a for a in auctions if a["item"]["id"] == item_id] 



if __name__ == "__main__":

    data = api_get(f"/data/wow/ruleset/2/auctions/", token)
    auctions = data.get("auctions", [])
    print(json.dumps(auctions, indent=2))

    # for house_id in [113, 114]:
    #     data = api_get(f"/data/wow/ruleset/2/auctions/{house_id}/commodities", token)
    #     commodities = data.get("auctions", [])

    #     for name, item_id in HERBS.items():
    #         matches = find_item(commodities, item_id)
    #         if not matches:
    #             print(house_id, name, "brak w commodities")
    #             continue

    #         min_price = min(a["unit_price"] for a in matches)
    #         total_quantity = sum(a["quantity"] for a in matches) 
    #         print(house_id, name, min_price, "miedzi,", total_quantity, "szt.")

    # results = api_get(
    #     "/data/wow/search/item", 
    #     token, 
    #     namespace="static-forever-eu", 
    #     params={"orderby": "id", "item_class.id": 7, "item_subclass.id": 9}
    # )
    # print(results.keys())
    # print(results["results"])
    # for herb in results["results"]:
    #     print(herb["data"]["id"], herb["data"]["name"]["en_GB"])


    # print(json.dumps(results["results"][0]["data"], indent=2, ensure_ascii=False))
