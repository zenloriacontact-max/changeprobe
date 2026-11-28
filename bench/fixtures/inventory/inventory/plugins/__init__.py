import importlib


def load_exporter(name):
    return importlib.import_module(f"inventory.plugins.{name}")
