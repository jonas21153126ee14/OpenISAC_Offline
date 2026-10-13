"""Observe a concurrent bs_realtime_sim run through the real Qt/ZMQ viewers."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import argparse
import json
from pathlib import Path
import sys
import time
from unittest.mock import patch
import numpy as np
from PyQt6 import QtWidgets

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/"scripts")]
from scripts.plot_const import ConstellationWindow
import backend_sensing_viewer as sensing

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seconds", type=float, default=30)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    evidence = {"md_frames": 0, "max_saturated_fraction": 0.0}
    with patch("scripts.qt_debug_plot_common.save_endpoint"), patch.object(sensing,"save_endpoint"), \
            patch.object(sensing,"save_settings"), patch.object(sensing.MainWindow,"_auto_load_latest_phase_calibration"):
        const = ConstellationWindow("127.0.0.1",22346,50)
        const.rx_gain_control.port.setValue(20001)
        const.resize(1380,900)
        const.show()
        cfg = sensing.ViewerLaunchConfig("mono",18888,19999,0,1,"Live MD regression",True,32,100,1)
        runtime = sensing.BackendViewerRuntime(cfg)
        window = sensing.MainWindow(runtime)
        window.resize(1280,900)
        window.show()
        started = time.monotonic()
        sent = False
        last_frame = -1
        while time.monotonic()-started < args.seconds:
            app.processEvents()
            if not sent and time.monotonic()-started > 4:
                const.rx_gain_control.value.setValue(24.3)
                const.rx_gain_control.apply_gain()
                window.txt_range_bin.setText("8")
                window._set_range_bin()
                runtime.send_control_command(b"MDEN",1)
                sent = True
            channel=runtime.get_channel(0)
            frame=channel.latest_frame if channel else None
            if frame and frame.md is not None and frame.md.size and frame.frame_id != last_frame:
                last_frame=frame.frame_id
                evidence["md_frames"] += 1
                saturated=float(np.mean(frame.md >= window._md_levels[1]))
                evidence["max_saturated_fraction"] = max(evidence["max_saturated_fraction"],saturated)
                evidence["last_md"] = {"shape":list(frame.md.shape),"min_db":float(np.min(frame.md)),
                    "max_db":float(np.max(frame.md)),"levels":list(window._md_levels)}
            time.sleep(.015)
        evidence["gain_status"] = const.rx_gain_control.status.text()
        evidence["constellations"] = [h.name for h in const.state.histories.values()]
        const.grab().save(str(args.output/"constellation_gain.png"))
        window.grab().save(str(args.output/"micro_doppler.png"))
        evidence["pass"] = (evidence["md_frames"]>3 and evidence["max_saturated_fraction"]<.1
            and bool(evidence["constellations"]) and "no hardware" in evidence["gain_status"])
        const.close()
        window.close()
        app.processEvents()
    (args.output/"result.json").write_text(json.dumps(evidence,indent=2))
    print(json.dumps(evidence))
    return 0 if evidence["pass"] else 1

if __name__ == "__main__": raise SystemExit(main())
