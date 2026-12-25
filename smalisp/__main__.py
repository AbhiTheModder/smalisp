import logging

from pygls.cli import start_server

from smalisp.server import server

logging.basicConfig(level=logging.INFO, format="%(message)s")


def main() -> None:
    start_server(server)


if __name__ == "__main__":
    main()
