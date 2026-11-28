from .services.stock import low_stock


def main():
    print("low:", ", ".join(low_stock()))


if __name__ == "__main__":
    main()
