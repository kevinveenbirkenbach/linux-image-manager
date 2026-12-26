import sys
from pathlib import Path

from lim import catalog, cli

if __name__ == "__main__":
    catalog.PINS_PATH = Path(sys.argv.pop(1))
    cli.main()
