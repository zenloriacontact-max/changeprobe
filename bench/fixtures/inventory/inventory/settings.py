import os

DB_URL = os.environ.get("INVENTORY_DB", "memory://local")
PAGE_SIZE = int(os.getenv("PAGE_SIZE", "20"))
