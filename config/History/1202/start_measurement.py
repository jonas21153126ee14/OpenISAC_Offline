"""Send a local MRST epoch command to a running BS or UE."""

import argparse
import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from sensing_runtime_protocol import (  # noqa: E402
    build_control_command,
    make_control_dealer,
    make_tcp_endpoint,
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", choices=("BS", "UE"), required=True)
    parser.add_argument("--epoch", type=int, default=1)
    args = parser.parse_args()
    if args.epoch < 1:
        parser.error("--epoch must be positive")
    port = 9999 if args.role == "BS" else 10001
    sock = make_control_dealer(make_tcp_endpoint("127.0.0.1", port))
    try:
        sock.send(build_control_command(b"MRST", args.epoch))
    finally:
        sock.close(linger=500)
    print(f"Sent MRST epoch {args.epoch} to local {args.role} port {port}")


if __name__ == "__main__":
    main()
