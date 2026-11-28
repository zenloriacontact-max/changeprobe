from .services.stock import find, low_stock
from .web import router


@router.get("/items/low")
def get_low():
    return {"skus": low_stock()}


@router.get("/items/<sku>")
def get_item(sku):
    item = find(sku)
    return {"sku": item.sku, "qty": item.qty} if item else {"status": 404}
