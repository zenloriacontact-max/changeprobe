from client import http

BASE_URL = "http://inventory.local"


def fetch_item(sku):
    return http.get(f"{BASE_URL}/items/{sku}")
