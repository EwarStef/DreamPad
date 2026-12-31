"""Export the bundled FreeCAD example for review and marketplace submission."""

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "desktop"))

from dreampad.freecad_package import build_freecad_package


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New ZIP file to create; existing files are not overwritten.")
    args = parser.parse_args()
    package = build_freecad_package()
    with args.output.open("xb") as file:
        file.write(package)
    print(f"Created {args.output}")


if __name__ == "__main__":
    main()
