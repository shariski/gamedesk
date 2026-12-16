"""Build the Windows overlay's offline prefix table from the eFootball Net snapshots."""

import gzip
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from efootball_net.core import AWS_REGIONS, REGIONS, CloudRanges


def main():
    ranges = CloudRanges()
    if not ranges.updated or not ranges.aws_updated or not ranges.entries:
        raise RuntimeError("Both bundled eFootball Net cloud snapshots are required")
    lines = []
    for network, region, provider, _ in ranges.entries:
        is_aws = provider == "Amazon Web Services"
        name = "AWS" if is_aws else "Google Cloud"
        cities = AWS_REGIONS if is_aws else REGIONS
        location = "Global edge" if region.lower() == "global" else cities.get(region, region)
        lines.append(f"{network}\t{name} · {location}\n")
    output = ROOT / "windows/desktop/Data/providers.tsv.gz"
    output.parent.mkdir(exist_ok=True)
    output.write_bytes(gzip.compress("".join(lines).encode("utf-8"), mtime=0))
    print(f"{len(lines)} prefixes written to {output.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
