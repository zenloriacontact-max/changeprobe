from .settings import DB_URL


class Store:
    def __init__(self, url):
        self.url = url
        self.items = {"A1": ("Anvil", 3), "B2": ("Bucket", 12), "C3": ("Crate", 0)}


def connect():
    return Store(DB_URL)
