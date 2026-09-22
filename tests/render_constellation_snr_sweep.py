"""Replay recorded SNR-sweep multipart messages in the production plot_const UI.

Screenshots use received IQ, including failed-payload samples. Frozen panels are
retained snapshots, not measurements at the current SNR. Output stays in the run.
"""
import argparse
import json
import os
from pathlib import Path
import sys
import time
from unittest.mock import patch
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import numpy as np
from PyQt6 import QtGui, QtWidgets
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.plot_const import ConstellationWindow


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--output", type=Path, help="New output directory; defaults to RUN/viewer")
    args = parser.parse_args()
    report = json.loads((args.run/"result.json").read_text())
    output = args.output or args.run/"viewer"
    output.mkdir(exist_ok=False)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    font = Path("C:/Windows/Fonts/arial.ttf")
    if font.exists():
        QtGui.QFontDatabase.addApplicationFont(str(font))
        app.setFont(QtGui.QFont("Arial", 10))
    observations, captures = [], []
    with patch("scripts.qt_debug_plot_common.save_endpoint"):
        w = ConstellationWindow("127.0.0.1", 12346, 50)
        w.timer.stop()
        w.resize(1600, 1040)
        w.show()
        ingest = w.state.ingest
        origin_ns = None
        origin_clock = time.monotonic()
        last_ns = None

        def timed_ingest(parts, now=None):
            nonlocal origin_ns, last_ns
            last_ns = json.loads(parts[1])["time_ns"]
            if origin_ns is None:
                origin_ns = last_ns
            return ingest(parts, now=origin_clock+(last_ns-origin_ns)/1e9)

        w.state.ingest = timed_ingest
        for row in report["points"]:
            with zipfile.ZipFile(args.run/f"stage_{row['index']:02d}_wire.zip") as archive:
                for base in sorted({name.split("_")[0] for name in archive.namelist()}):
                    w.handle_message([archive.read(f"{base}_{i}.bin") for i in range(3)])
            age = row["snapshot_stream_age_s"] or 0
            now = origin_clock+(last_ns-origin_ns)/1e9+age if last_ns is not None else origin_clock
            # Replay at source time, including gaps. Instantaneous file reads
            # must not make old retained payload appear recently received.
            with patch("scripts.plot_const.time.monotonic", return_value=now):
                w._refresh_status()
            w.plan_label.setText(f"Recorded target SNR {row['target_snr_db']:g} dB | " + w.plan_label.text())
            for normalized, name in ((False, "raw"), (True, "normalized")):
                w.normalize.setChecked(normalized)
                app.processEvents()
                for cid, h in w.state.histories.items():
                    expected = h.values(normalized)
                    x, y = w.cards[cid][3].getData()
                    np.testing.assert_array_equal(x, expected.real)
                    np.testing.assert_array_equal(y, expected.imag)
                    assert len(h.samples) <= 4096
                assert w.grab().save(str(output/f"stage_{row['index']:02d}_{name}.png"))
            frozen = {cid: h.age(now)>2 for cid,h in w.state.histories.items()}
            if row["fresh_groups"] == 0 and row["all_retained_types"]:
                assert frozen and all(frozen.values())
            captures.append({cid: (h.name, h.values(True).copy(), frozen[cid])
                             for cid,h in w.state.histories.items()})
            observations.append(dict(index=row["index"], target_snr_db=row["target_snr_db"],
                types=sorted(w.cards), frozen=frozen, status=w.status_label.text(), pass_=True))
        w.close()
        w.deleteLater()
        app.processEvents()
    # Scientific comparison of received normalized IQ, never synthesized points.
    chosen = [i for i,r in enumerate(report["points"]) if r["target_snr_db"] in (40,20,10,0)]
    fig, axes = plt.subplots(3, len(chosen), figsize=(3.1*len(chosen), 8), squeeze=False)
    colors = {1:"#3b82f6",4:"#f87171",8:"#06b6d4"}
    for col,index in enumerate(chosen):
        row = report["points"][index]
        for iy,cid in enumerate((1,4,8)):
            ax = axes[iy,col]
            entry = captures[index].get(cid)
            if entry:
                name, iq, frozen = entry
                ax.scatter(iq.real, iq.imag, s=2, alpha=.65, color=colors[cid])
                ax.set_title(f"{name} | {row['target_snr_db']:g} dB" + (" | retained" if frozen else ""), fontsize=9)
            else:
                ax.set_title(f"ID {cid}: no classified payload", fontsize=9)
            ax.set(xlim=(-2,2), ylim=(-2,2), aspect="equal", xlabel="I", ylabel="Q")
            ax.grid(alpha=.2)
    fig.suptitle("Received IQ / sqrt(configured power) — software BS/UE; last column = recovery")
    fig.tight_layout()
    fig.savefig(output/"snr_constellations.png", dpi=160)
    plt.close(fig)
    fig, ax = plt.subplots(figsize=(9,4))
    indices = range(len(report["points"]))
    ax.plot(list(indices), [100*r["correct_delivery_ratio"] for r in report["points"]], "o-", color="#2563eb")
    ax.set_xticks(list(indices), [f"{r['target_snr_db']:g}" for r in report["points"]])
    ax.set(xlabel="Target SNR (dB), chronological order", ylabel="Exact UDP delivery (%)", ylim=(-3,103),
           title="Monostatic optimization + downlink announcements; no Uplink / ACK")
    ax.grid(alpha=.25)
    fig.tight_layout()
    fig.savefig(output/"delivery_vs_snr.png", dpi=160)
    plt.close(fig)
    (output/"result.json").write_text(json.dumps(dict(pass_=True, points=observations), indent=2))
    print(json.dumps(dict(pass_=True, screenshots=2*len(observations), output=str(output))))


if __name__ == "__main__":
    main()
