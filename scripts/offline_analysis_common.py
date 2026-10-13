"""Shared, non-interactive helpers for the two offline analysis entry points."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np


COMMUNICATION_ROLES = frozenset(
    {"bs_downlink_tx", "ue_downlink_rx", "ue_uplink_tx", "bs_uplink_rx"}
)


def choose_directory(title: str) -> Path:
    """Open a directory chooser, preferring the project's PyQt6 dependency."""

    try:
        from PyQt6.QtWidgets import QApplication, QFileDialog

        app = QApplication.instance() or QApplication([])
        selected = QFileDialog.getExistingDirectory(None, title, str(Path.cwd()))
        if selected:
            return Path(selected).resolve()
    except Exception:
        pass

    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        selected = filedialog.askdirectory(title=title, initialdir=str(Path.cwd()))
        root.destroy()
        if selected:
            return Path(selected).resolve()
    except Exception as exc:
        raise RuntimeError(
            "無法開啟資料夾選擇視窗；請在命令列直接提供實驗或 Dataset 路徑"
        ) from exc
    raise RuntimeError("未選擇資料夾")


def discover_dataset_roots(selected: Path | str) -> list[Path]:
    """Return Dataset roots below an experiment directory (or the root itself)."""

    selected = Path(selected).expanduser().resolve()
    if not selected.is_dir():
        raise FileNotFoundError(f"路徑不是資料夾：{selected}")
    if (selected / "dataset.json").is_file():
        return [selected]

    roots: list[Path] = []
    for manifest in selected.rglob("dataset.json"):
        root = manifest.parent.resolve()
        if "derived" in root.parts or "analysis" in root.parts:
            continue
        if any(".partial" in part for part in root.relative_to(selected).parts):
            continue
        if (root / "index.jsonl").is_file() and (root / "events.jsonl").is_file():
            roots.append(root)
    roots = sorted(set(roots))
    if not roots:
        raise FileNotFoundError(
            f"{selected} 內找不到包含 dataset.json、index.jsonl、events.jsonl 的 Dataset"
        )
    return roots


def default_output_dir(selected: Path, category: str) -> Path:
    if (selected / "dataset.json").is_file():
        return selected / "derived" / f"{category}_analysis"
    return selected / "analysis" / category


def read_json_if_present(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    value = json.loads(path.read_text(encoding="utf-8"))
    return value if isinstance(value, dict) else None


def artifact_coverage(frames: Iterable[Any]) -> dict[str, dict[str, float | int]]:
    frames = list(frames)
    counts: dict[str, int] = {}
    for frame in frames:
        artifacts = frame.metadata.get("artifacts", {})
        if not isinstance(artifacts, dict):
            continue
        for name in artifacts:
            counts[name] = counts.get(name, 0) + 1
    total = len(frames)
    return {
        name: {
            "frames": count,
            "coverage": 0.0 if total == 0 else count / total,
        }
        for name, count in sorted(counts.items())
    }


def frame_time_span_seconds(frames: Iterable[Any]) -> float | None:
    times: list[int] = []
    for frame in frames:
        identity = frame.metadata.get("identity", {})
        if not isinstance(identity, dict):
            continue
        value = identity.get("radio_time_ns")
        if not isinstance(value, int):
            value = identity.get("host_time_ns")
        if isinstance(value, int):
            times.append(value)
    if len(times) < 2 or max(times) <= min(times):
        return None
    return (max(times) - min(times)) / 1.0e9


def json_ready(value: Any) -> Any:
    if is_dataclass(value):
        return json_ready(asdict(value))
    if isinstance(value, dict):
        return {str(key): json_ready(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_ready(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, float) and not np.isfinite(value):
        return None
    return value


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(json_ready(value), ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def live_message(message: str, *, level: str = "INFO") -> None:
    """Print one analysis event immediately, using stderr for warnings/errors."""

    normalized = level.upper()
    stream = sys.stderr if normalized in {"WARNING", "ERROR"} else sys.stdout
    labels = {
        "INFO": "資訊",
        "PROGRESS": "進度",
        "PLOT": "圖檔",
        "WARNING": "警告",
        "ERROR": "錯誤",
        "OK": "通過",
    }
    print(f"[{labels.get(normalized, normalized)}] {message}", file=stream, flush=True)


def open_plot(path: Path, *, enabled: bool = True) -> bool:
    """Open a newly-created plot without blocking the analysis process.

    A headless SSH session has no graphical display to receive ``xdg-open``.
    In that case the path is still emitted immediately and ``False`` is
    returned so the caller can record the condition as a warning instead of
    hanging or treating plot generation as failed.
    """

    resolved = path.resolve()
    live_message(str(resolved), level="PLOT")
    if not enabled:
        return False
    try:
        if os.name == "nt":
            os.startfile(str(resolved))  # type: ignore[attr-defined]
            return True
        if sys.platform == "darwin":
            subprocess.Popen(
                ["open", str(resolved)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return True
        if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            live_message(
                "目前終端沒有 DISPLAY/WAYLAND_DISPLAY；已產生圖片但無法自動開啟。",
                level="WARNING",
            )
            return False
        subprocess.Popen(
            ["xdg-open", str(resolved)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except (OSError, subprocess.SubprocessError) as exc:
        live_message(f"圖片已產生，但自動開啟失敗：{exc}", level="WARNING")
        return False


def issue_rows(report: Any) -> list[dict[str, Any]]:
    return [
        {
            "severity": issue.severity,
            "code": issue.code,
            "message": issue.message,
            "path": issue.path,
        }
        for issue in report.issues
    ]


def qpsk_quadrant(values: np.ndarray) -> np.ndarray:
    values = np.asarray(values)
    return (
        (values.real < 0.0).astype(np.uint8) * np.uint8(2)
        + (values.imag < 0.0).astype(np.uint8)
    )


def payload_symbols(tx_frame: Any, rx_frame: Any) -> tuple[np.ndarray, np.ndarray]:
    tx_grid = np.asarray(tx_frame.load_npy("tx_symbol_grid", mmap_mode=None, required=True))
    resource = np.asarray(tx_frame.load_npy("tx_resource_type", mmap_mode=None, required=True))
    rx_grid = np.asarray(rx_frame.load_npy("rx_equalized_grid", mmap_mode=None, required=True))
    if tx_grid.shape != resource.shape or tx_grid.shape != rx_grid.shape:
        raise ValueError(
            f"TX/RX grid shape mismatch: tx={tx_grid.shape}, map={resource.shape}, rx={rx_grid.shape}"
        )
    mask = (
        (resource == 1)
        & np.isfinite(tx_grid.real)
        & np.isfinite(tx_grid.imag)
        & np.isfinite(rx_grid.real)
        & np.isfinite(rx_grid.imag)
        & (np.abs(tx_grid) > 1.0e-8)
    )
    if not np.any(mask):
        raise ValueError("matched frame has no finite, populated payload resource elements")
    return tx_grid[mask], rx_grid[mask]
