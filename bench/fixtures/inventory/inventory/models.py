from dataclasses import dataclass

from inventory.db import connect


@dataclass
class Item:
    sku: str
    name: str
    qty: int


def all_items():
    store = connect()
    return [Item(sku, name, qty) for sku, (name, qty) in store.items.items()]
