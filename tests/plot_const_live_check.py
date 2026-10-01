"""Check the actual Qt plot_const window against a live, finite UE test stream.

This observes a separately started software smoke run. It does not start a radio,
change user settings, or alter samples. The smoke run must include a payload pause.
Screenshots and evidence are saved only in the explicit NEW output directory.
"""
import argparse
import json
import os
from pathlib import Path
import sys
import time
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import numpy as np
from PyQt6 import QtGui, QtWidgets

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.constellation_stream import decode_message
from scripts.plot_const import ConstellationWindow


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", type=int, default=22346)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--timeout", type=float, default=90)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    font = Path("C:/Windows/Fonts/arial.ttf")
    if font.exists():
        QtGui.QFontDatabase.addApplicationFont(str(font))
        app.setFont(QtGui.QFont("Arial", 10))
    errors, timeline, seen_plans, allocations = [], [], set(), {}
    observed_types, max_points, card_objects = set(), {}, {}
    snapshots, freeze_frames = {}, {}
    checked_samples = messages = plan_changes = preserved_cards = redraws = 0
    frozen_during_stream = resumed = normalized_checked = disconnected = False
    clear_ok = same_endpoint_kept = False
    first_stream = None
    poll_ms = []
    with patch("scripts.qt_debug_plot_common.save_endpoint"):
        window = ConstellationWindow(args.host, args.port, 50)
        window.timer.stop()
        window.resize(1600, 1040)
        window.show()
        original_ingest = window.state.ingest

        def ingest(parts, now=None):
            nonlocal messages, checked_samples, plan_changes
            meta, _, groups = decode_message(parts)
            assert meta is not None, "expected versioned UE stream"
            allocation = meta["allocation"]
            if allocation is not None:
                allocations[(meta["session"], allocation["plan_id"])] = {
                    k: (cid, power) for k, cid, power in zip(meta["data_indices"],
                    allocation["constellation_ids"], allocation["power_linear"])}
            prior = {cid: (h.plan_id, h.plan_tag, h.frame, h.samples.copy(), h.next_slot)
                     for cid, h in window.state.histories.items()}
            reset, changed = original_ingest(parts, now)
            messages += 1
            if reset:
                prior.clear()
                card_objects.clear()
            for group, samples in groups:
                cid = group["id"]
                mapping = allocations.get((meta["session"], group["plan_id"]))
                if mapping is not None:
                    for sample in samples:
                        expected_id, expected_power = mapping[int(sample["subcarrier"])]
                        assert expected_id == cid, "sample constellation disagrees with packet allocation"
                        assert np.isclose(float(sample["power"]), expected_power, rtol=1e-6), "sample power mismatch"
                    checked_samples += len(samples)
                if cid in changed and cid in prior:
                    old_plan, old_tag, _, old_samples, next_slot = prior[cid]
                    if (old_plan, old_tag) != (group["plan_id"], group["plan_tag"]):
                        expected = np.empty(min(4096, len(old_samples)+len(samples)), dtype=samples.dtype)
                        expected[:len(old_samples)] = old_samples
                        expected[(next_slot+np.arange(len(samples))) % 4096] = samples
                        np.testing.assert_array_equal(window.state.histories[cid].samples, expected)
                        plan_changes += 1
                        timeline.append(dict(event="plan_changed_points_retained", constellation=cid, plan=group["plan_id"], frame=group["frame"]))
                elif cid in prior and group["frame"] <= prior[cid][2]:
                    np.testing.assert_array_equal(window.state.histories[cid].samples, prior[cid][3])
            return reset, changed

        window.state.ingest = ingest
        until = time.monotonic() + args.timeout
        next_poll = time.monotonic()
        last_frame = -1
        try:
            while time.monotonic() < until:
                app.processEvents()
                if time.monotonic() < next_poll:
                    time.sleep(.002)
                    continue
                start = time.monotonic()
                window.poll_socket()
                poll_ms.append((time.monotonic()-start)*1000)
                next_poll = time.monotonic() + .05
                assert window._last_error is None, window._last_error
                if window.state.meta is None:
                    continue
                if first_stream is None:
                    first_stream = time.monotonic()
                if window.state.frame != last_frame:
                    redraws += 1
                    last_frame = window.state.frame
                meta = window.state.meta
                allocation = meta["allocation"]
                if allocation:
                    x, y = window.allocation_points.getData()
                    np.testing.assert_array_equal(x, meta["data_indices"])
                    np.testing.assert_array_equal(y, allocation["constellation_ids"])
                    x, y = window.power_curve.getData()
                    np.testing.assert_array_equal(x, meta["data_indices"])
                    np.testing.assert_array_equal(y, allocation["power_linear"])
                for cid, history in window.state.histories.items():
                    observed_types.add(cid)
                    if history.plan_id is not None:
                        seen_plans.add(history.plan_id)
                    max_points[cid] = max(max_points.get(cid, 0), len(history.samples))
                    assert len(history.samples) <= 4096
                    card, label, _, points = window.cards[cid]
                    assert card.title() == history.name
                    assert str(history.plan_id) in label.text() if history.plan_id is not None else "legacy QPSK" in label.text()
                    if cid in card_objects:
                        assert id(card) == card_objects[cid], "plan change recreated a retained card"
                        preserved_cards += 1
                    card_objects[cid] = id(card)
                    expected = history.samples["i"].astype(float) + 1j*history.samples["q"]
                    if window.normalize.isChecked():
                        expected /= np.sqrt(history.samples["power"].astype(float))
                    x, y = points.getData()
                    np.testing.assert_allclose(x, expected.real)
                    np.testing.assert_allclose(y, expected.imag)
                now = time.monotonic()
                receiving = now-window.state.last_received < .5
                histories = window.state.histories
                if histories and receiving and all(h.age(now) > 2.2 for h in histories.values()):
                    if not frozen_during_stream:
                        frozen_during_stream = True
                        freeze_frames = {cid: h.frame for cid, h in histories.items()}
                        assert all("Frozen" in window.cards[cid][1].text() for cid in histories)
                        app.processEvents()
                        window.grab().save(str(args.output/"idle_frozen.png"))
                        timeline.append(dict(event="idle_frozen", frame=window.state.frame, sources=freeze_frames))
                if frozen_during_stream and any(h.frame > freeze_frames.get(cid, h.frame)
                                               for cid, h in histories.items()):
                    resumed = True
                if not normalized_checked and len(histories) >= 3 and all(len(h.samples) >= 1024 for h in histories.values()):
                    window.normalize.setChecked(False)
                    app.processEvents()
                    window.grab().save(str(args.output/"raw_iq.png"))
                    snapshots = {cid: h.samples.copy() for cid, h in histories.items()}
                    window.normalize.setChecked(True)
                    app.processEvents()
                    for cid, h in histories.items():
                        x, y = window.cards[cid][3].getData()
                        reference = snapshots[cid]
                        np.testing.assert_allclose(x, reference["i"].astype(float)/np.sqrt(reference["power"].astype(float)))
                        np.testing.assert_allclose(y, reference["q"].astype(float)/np.sqrt(reference["power"].astype(float)))
                        np.testing.assert_array_equal(h.samples, reference)
                    window.grab().save(str(args.output/"normalized_iq.png"))
                    normalized_checked = True
                    window.normalize.setChecked(False)
                if histories and now-window.state.last_received > 2.2:
                    assert "Stale / disconnected" in window.status_label.text()
                    assert set(window.cards) == set(histories)
                    app.processEvents()
                    window.grab().save(str(args.output/"disconnected_retained.png"))
                    disconnected = True
                    ids = {cid: id(card[0]) for cid, card in window.cards.items()}
                    window.connect_endpoint()
                    assert ids == {cid: id(card[0]) for cid, card in window.cards.items()}
                    same_endpoint_kept = True
                    window.clear_button.click()
                    clear_ok = not window.cards and not window.state.histories
                    break
        except Exception as exc:
            errors.append(f"{type(exc).__name__}: {exc}")
            window.grab().save(str(args.output/"failure.png"))
        finally:
            window.close()
            app.processEvents()
    report = dict(endpoint=f"{args.host}:{args.port}", platform=os.environ["QT_QPA_PLATFORM"],
        messages=messages, plans=sorted(seen_plans), types=sorted(observed_types), max_points_per_type=max_points,
        allocation_checked_samples=checked_samples, plan_changes_retained=plan_changes, card_retention_checks=preserved_cards,
        raw_and_normalized_correct=normalized_checked, idle_frozen=frozen_during_stream, resumed=resumed,
        disconnected_retained=disconnected, same_endpoint_kept=same_endpoint_kept, clear_button=clear_ok,
        render_updates=redraws, poll_p95_ms=float(np.percentile(poll_ms,95)) if poll_ms else None,
        errors=errors, timeline=timeline)
    report["pass_"] = (not errors and len(seen_plans)>=2 and len(observed_types)>=3 and
        checked_samples>0 and plan_changes>0 and normalized_checked and frozen_during_stream and resumed and
        disconnected and same_endpoint_kept and clear_ok)
    (args.output/"result.json").write_text(json.dumps(report, indent=2))
    print(json.dumps({k:v for k,v in report.items() if k!="timeline"}),flush=True)
    return 0 if report["pass_"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
