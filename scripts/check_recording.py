#!/usr/bin/env python3
"""Interactively validate one OpenISAC recording directory."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import yaml

_REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT_DIR = Path(__file__).resolve().parent
for candidate in (_REPOSITORY_ROOT, _SCRIPT_DIR):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from offline import DatasetLoader, schema
from offline_analysis_common import (
    choose_directory,
    discover_dataset_roots,
    issue_rows,
    live_message,
    read_json_if_present,
    write_json,
)


ZERO_LOSS_FIELDS = (
    "frames_dropped_queue_full",
    "writer_failures",
    "events_dropped_queue_full",
    "frames_not_submitted",
)
COMMUNICATION_ROLES = {
    schema.ROLE_BS_DOWNLINK_TX,
    schema.ROLE_UE_DOWNLINK_RX,
    schema.ROLE_UE_UPLINK_TX,
    schema.ROLE_BS_UPLINK_RX,
}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="選擇一次 OpenISAC 實驗或 Dataset 資料夾並檢查完整性"
    )
    parser.add_argument("recording", nargs="?", type=Path)
    parser.add_argument("--output", type=Path, help="recording_check.json 輸出路徑")
    parser.add_argument("--require-analysis-ready", action="store_true")
    return parser.parse_args(argv)


def _error(errors: list[dict[str, str]], code: str, message: str) -> None:
    errors.append({"severity": "error", "code": code, "message": message})
    live_message(message, level="ERROR")


def inspect_recording(selected: Path) -> dict[str, Any]:
    selected = selected.expanduser().resolve()
    roots = discover_dataset_roots(selected)
    datasets: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    all_roles: set[str] = set()
    dataset_ids: set[str] = set()
    profiles: set[str] = set()
    saved_configs: dict[str, list[dict[str, Any]]] = {"BS": [], "UE": []}

    live_message(f"檢查錄製資料夾：{selected}", level="PROGRESS")
    for root in roots:
        try:
            loader = DatasetLoader(root, validate=False)
        except Exception as exc:
            _error(errors, "dataset_load_error", f"{root}: {exc}")
            datasets.append({"root": str(root), "status": "invalid", "roles": {},
                             "frame_count": 0, "nodes": [], "error": str(exc)})
            continue
        manifest = loader.manifest
        dataset_id = str(manifest.get("dataset_id", root.name))
        profile = str(manifest.get("profile", "unknown"))
        status = str(manifest.get("status", "missing"))
        roles = {
            role: len(loader.list_frames(role=role)) for role in loader.list_roles()
        }
        frame_count = sum(roles.values())
        validation = issue_rows(loader.validate())
        stats = read_json_if_present(root / "recorder_stats.json")
        config_snapshots = {
            name: (root / "configs" / name).is_file()
            for name in (schema.ARTIFACT_CONFIG_BS_YAML, schema.ARTIFACT_CONFIG_UE_YAML)
        }
        for side in ("BS", "UE"):
            snapshot_path = root / "configs" / f"{side}.yaml"
            if snapshot_path.is_file():
                snapshot_value = yaml.safe_load(snapshot_path.read_text(encoding="utf-8"))
                if isinstance(snapshot_value, dict):
                    saved_configs[side].append(snapshot_value)
        standalone_monostatic = False
        bs_config_path = root / "configs" / schema.ARTIFACT_CONFIG_BS_YAML
        if bs_config_path.is_file():
            bs_config = yaml.safe_load(bs_config_path.read_text(encoding="utf-8"))
            if isinstance(bs_config, dict):
                power_control = bs_config.get("power_control", {})
                standalone_monostatic = bool(
                    isinstance(power_control, dict)
                    and power_control.get("optimizer_standalone_monostatic", False)
                )
        summary = {
            "root": str(root),
            "dataset_id": dataset_id,
            "status": status,
            "profile": profile,
            "nodes": loader.list_nodes(),
            "roles": roles,
            "frame_count": frame_count,
            "validation_issues": validation,
            "recorder_stats": stats,
            "config_snapshots": config_snapshots,
            "standalone_monostatic": standalone_monostatic,
            "storage_integrity": getattr(loader, "storage_integrity", None),
        }
        datasets.append(summary)
        all_roles.update(roles)
        profiles.add(profile)
        if dataset_id in dataset_ids:
            _error(errors, "duplicate_dataset_id", f"Dataset ID 重複：{dataset_id}")
        dataset_ids.add(dataset_id)

        live_message(
            f"{dataset_id}: status={status} frames={frame_count} roles={sorted(roles)}",
            level="INFO",
        )
        if status != schema.DATASET_STATUS_COMPLETE:
            _error(
                errors,
                "dataset_not_complete",
                f"{dataset_id} status={status!r}，必須是 complete",
            )
        if frame_count <= 0:
            _error(errors, "empty_dataset", f"{dataset_id} 沒有 committed frame")
        for issue in validation:
            if issue.get("severity") == "error":
                _error(
                    errors,
                    "dataset_validation_error",
                    f"{dataset_id}: {issue.get('message')}",
                )
        required_snapshots = set()
        nodes = set(summary["nodes"])
        if "bs0" in nodes:
            required_snapshots.add(schema.ARTIFACT_CONFIG_BS_YAML)
        if "ue0" in nodes:
            required_snapshots.add(schema.ARTIFACT_CONFIG_UE_YAML)
        missing = [
            name for name in sorted(required_snapshots)
            if not config_snapshots[name]
        ]
        if missing:
            _error(
                errors,
                "missing_config_snapshot",
                f"{dataset_id} 缺少設定快照：{', '.join(missing)}",
            )
        if not isinstance(stats, dict):
            _error(errors, "missing_recorder_stats", f"{dataset_id} 缺少 recorder_stats.json")
        else:
            committed = int(stats.get("frames_committed", 0) or 0)
            if committed != frame_count:
                _error(
                    errors,
                    "committed_count_mismatch",
                    f"{dataset_id} frames_committed={committed}，index frames={frame_count}",
                )
            for field in ZERO_LOSS_FIELDS:
                value = int(stats.get(field, 0) or 0)
                if value != 0:
                    _error(
                        errors,
                        "recorder_loss",
                        f"{dataset_id} {field}={value}，不是無損錄製",
                    )

    communication_expected = bool(
        profiles & {"communication_minimal", "communication_full", "isac_full"}
    )
    pre_sync_diagnostic = schema.ROLE_UE_SYNC_SEARCH_RX in all_roles
    standalone_only = (
        len(datasets) == 1
        and bool(datasets[0].get("standalone_monostatic"))
    )

    def explicitly_disabled(side: str, section: str, key: str) -> bool:
        # Missing/ambiguous snapshots keep the conservative legacy checks.
        configs = saved_configs[side]
        return bool(configs) and all(
            cfg.get(section, {}).get(key) is False for cfg in configs
        )

    if communication_expected and not standalone_only:
        if pre_sync_diagnostic:
            expected_roles = {schema.ROLE_UE_SYNC_SEARCH_RX}
            if len(datasets) > 1 or schema.ROLE_BS_DOWNLINK_TX in all_roles:
                expected_roles.add(schema.ROLE_BS_DOWNLINK_TX)
        else:
            expected_roles = set(COMMUNICATION_ROLES)
        if len(datasets) == 1 and not pre_sync_diagnostic:
            nodes = set(datasets[0].get("nodes", []))
            if "bs0" in nodes or all_roles & {
                schema.ROLE_BS_DOWNLINK_TX,
                schema.ROLE_BS_UPLINK_RX,
            }:
                expected_roles = {
                    schema.ROLE_BS_DOWNLINK_TX,
                    schema.ROLE_BS_UPLINK_RX,
                }
            elif "ue0" in nodes or all_roles & {
                schema.ROLE_UE_DOWNLINK_RX,
                schema.ROLE_UE_UPLINK_TX,
            }:
                expected_roles = {
                    schema.ROLE_UE_DOWNLINK_RX,
                    schema.ROLE_UE_UPLINK_TX,
                }
        if explicitly_disabled("BS", "uplink", "enabled") and explicitly_disabled("UE", "uplink", "enabled"):
            expected_roles -= {schema.ROLE_BS_UPLINK_RX, schema.ROLE_UE_UPLINK_TX}
        for role in sorted(expected_roles - all_roles):
            _error(errors, "missing_communication_role", f"缺少通訊 role：{role}")

    sensing_expected = bool(profiles & {"sensing_paired", "sensing_full", "isac_full"})
    if sensing_expected and not pre_sync_diagnostic:
        nodes = {node for dataset in datasets for node in dataset.get("nodes", [])}
        expect_bs = len(datasets) > 1 or "bs0" in nodes or any(
            schema.is_monostatic_role(role) for role in all_roles
        )
        expect_ue = len(datasets) > 1 or "ue0" in nodes or schema.ROLE_UE_BISTATIC in all_roles
        if expect_bs and not any(schema.is_monostatic_role(role) for role in all_roles):
            _error(errors, "missing_monostatic_role", "缺少 BS monostatic sensing role")
        if expect_ue and not explicitly_disabled("UE", "sensing", "bi_enabled") and schema.ROLE_UE_BISTATIC not in all_roles:
            _error(errors, "missing_bistatic_role", "缺少 UE bistatic sensing role")

    report = {
        "analysis": "OpenISAC recording integrity check",
        "selected_path": str(selected),
        "dataset_count": len(datasets),
        "datasets": datasets,
        "all_roles": sorted(all_roles),
        "required_zero_loss_fields": list(ZERO_LOSS_FIELDS),
        "errors": errors,
        "health_ok": not errors,
    }
    live_message(
        f"錄製檢查完成：datasets={len(datasets)} roles={len(all_roles)} "
        f"health_ok={report['health_ok']}",
        level="OK" if report["health_ok"] else "ERROR",
    )
    return report


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        selected = (
            args.recording.expanduser().resolve()
            if args.recording is not None
            else choose_directory("選擇 OpenISAC 實驗或 Dataset 資料夾")
        )
        output = (
            args.output.expanduser().resolve()
            if args.output is not None
            else (
                selected / "derived" / "recording_check.json"
                if (selected / "dataset.json").is_file()
                else selected / "analysis" / "recording_check.json"
            )
        )
        report = inspect_recording(selected)
        if args.require_analysis_ready:
            from recording_contract import inspect_inputs
            report["analysis_inputs"] = inspect_inputs(discover_dataset_roots(selected))
            report["errors"].extend(report["analysis_inputs"]["errors"])
            report["health_ok"] = report["health_ok"] and report["analysis_inputs"]["ready"]
        write_json(output, report)
        live_message(f"檢查報告：{output} health_ok={report['health_ok']}",
                     level="OK" if report["health_ok"] else "ERROR")
        return 0 if report["health_ok"] else 2
    except Exception as exc:
        live_message(f"錄製檢查失敗：{exc}", level="ERROR")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
