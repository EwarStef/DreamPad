import csv
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _size(value: str) -> int:
    value = value.strip().upper()
    if value.endswith("M"):
        return int(value[:-1], 0) * 1024 * 1024
    if value.endswith("K"):
        return int(value[:-1], 0) * 1024
    return int(value, 0)


def test_local_page_partition_is_aligned_after_factory_and_fits_flash() -> None:
    with (ROOT / "firmware" / "partitions.csv").open(newline="", encoding="utf-8") as file:
        rows = [
            [column.strip() for column in row]
            for row in csv.reader(file, skipinitialspace=True)
            if row and row[0].strip() and not row[0].lstrip().startswith("#")
        ]

    partitions = {
        row[0]: {
            "type": row[1],
            "subtype": row[2],
            "offset": int(row[3], 0),
            "size": _size(row[4]),
        }
        for row in rows
    }

    factory = partitions["factory"]
    pages = partitions["dp_pages"]
    assert pages["type"] == "data"
    assert pages["subtype"] == "littlefs"
    assert pages["offset"] == factory["offset"] + factory["size"]
    assert pages["offset"] % 0x10000 == 0
    assert pages["size"] == 8 * 1024 * 1024
    assert pages["offset"] + pages["size"] <= 16 * 1024 * 1024

    ranges = sorted((entry["offset"], entry["offset"] + entry["size"]) for entry in partitions.values())
    assert all(previous_end <= next_start for (_, previous_end), (next_start, _) in zip(ranges, ranges[1:]))
