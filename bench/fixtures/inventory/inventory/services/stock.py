from ..models import Item, all_items


def low_stock(threshold=5):
    return [i.sku for i in all_items() if i.qty < threshold]


def find(sku):
    return next((i for i in all_items() if i.sku == sku), None)
