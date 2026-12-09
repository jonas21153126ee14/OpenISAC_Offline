#!/usr/bin/env python3
"""Local TCP bridge from a TDD scheduler to a LAN-connected BBox Lite or One."""

import argparse
import signal
import socketserver
import sys


def check_result(result, operation):
    code = getattr(result, "RetCode", None)
    if getattr(code, "value", code) != 0:
        raise RuntimeError(f"{operation} failed: {result}")


class Controller:
    def __init__(self, args):
        self.mode = "RX"
        self.mock = args.mock
        self.model = "BBox One" if args.device_model == "one" else "BBox Lite"
        if self.mock:
            return
        from tlkcore import RFMode, TLKCoreService

        self.rf_mode = RFMode
        self.service = TLKCoreService()
        self.serial = args.serial
        if args.device_ip:
            check_result(
                self.service.initDev(args.serial, args.device_ip, args.device_type),
                "initDev",
            )
        else:
            check_result(self.service.scanDevices(), "scanDevices")
            scan = self.service.getScanInfo().RetData
            if args.serial not in scan:
                raise RuntimeError(f"{self.model} serial {args.serial!r} not found on LAN")
            check_result(self.service.initDev(args.serial), "initDev")
        if args.device_model == "one":
            self.set_mode("RX")
        if args.skip_frequency:
            print(
                f"{self.model} frequency setup skipped; verify the external "
                "frequency setting remains active after initDev",
                flush=True,
            )
        else:
            available = self.service.getFrequencyList(args.serial).RetData or []
            if args.frequency_ghz not in available:
                raise RuntimeError(
                    f"{args.frequency_ghz} GHz is unavailable; calibration CSV "
                    f"for {args.serial} is missing or not loaded "
                    f"(available frequencies: {available})"
                )
            check_result(
                self.service.setOperatingFreq(args.serial, args.frequency_ghz),
                "setOperatingFreq",
            )
        if args.device_model == "lite":
            self.set_mode("RX")

    def set_mode(self, mode):
        if mode not in ("RX", "TX"):
            raise ValueError("invalid RF mode")
        if not self.mock:
            check_result(
                self.service.setRFMode(self.serial, getattr(self.rf_mode, mode)),
                "setRFMode",
            )
        self.mode = mode
        print(f"{self.model} mode={mode}", flush=True)

    def close(self):
        if not self.mock:
            self.set_mode("RX")
            self.service.DeInitDev(self.serial)


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        command = self.rfile.readline(16).decode("ascii", errors="replace").strip()
        try:
            self.server.controller.set_mode(command)
            self.wfile.write(b"OK\n")
        except Exception as exc:
            print(f"{self.server.controller.model} command failed: {exc}", file=sys.stderr, flush=True)
            self.wfile.write(b"ER\n")


class Server(socketserver.TCPServer):
    allow_reuse_address = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device-model", choices=("lite", "one"), default="lite",
                        help="model for startup and logging")
    parser.add_argument("--serial", help="BBox serial number")
    parser.add_argument("--device-ip", help="BBox LAN IP; otherwise scan LAN")
    parser.add_argument("--device-type", type=int, help="TLKCore device type from scan")
    parser.add_argument("--frequency-ghz", type=float, default=28.0)
    parser.add_argument(
        "--skip-frequency",
        action="store_true",
        help="only switch TX/RX; frequency must already be configured externally",
    )
    parser.add_argument("--listen-port", type=int, default=19028)
    parser.add_argument("--mock", action="store_true", help="VMware test without TLKCore")
    args = parser.parse_args()
    if not args.mock and not args.serial:
        parser.error("--serial is required without --mock")
    if args.device_ip and args.device_type is None:
        parser.error("--device-type is required with --device-ip")
    controller = Controller(args)
    with Server(("127.0.0.1", args.listen_port), Handler) as server:
        server.controller = controller
        def stop_requested(*_):
            raise KeyboardInterrupt

        signal.signal(signal.SIGTERM, stop_requested)
        try:
            server.serve_forever(poll_interval=0.1)
        except KeyboardInterrupt:
            pass
        finally:
            controller.close()


if __name__ == "__main__":
    main()
