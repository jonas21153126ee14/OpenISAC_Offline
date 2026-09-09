#!/usr/bin/env python3
from __future__ import annotations

import re
import shutil
import tempfile
import unittest
from pathlib import Path
from urllib.parse import unquote

from scripts.preflight_recording import (
    _recording_monostatic_issues,
    load_yaml,
)


class RepositoryContractsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.repo = Path(__file__).resolve().parents[1]

    def test_docs_root_contains_only_maintained_entries(self) -> None:
        expected = {
            "Config_Setting.md",
            "Implenment_Guide.md",
            "Simulation_Guide.md",
            "Offline",
            "Power_Control",
        }
        actual = {entry.name for entry in (self.repo / "docs").iterdir()}
        self.assertEqual(actual, expected)

    def test_local_markdown_links_exist(self) -> None:
        documents = [
            self.repo / "README.md",
            self.repo / "Start_Guide_zh-TW.md",
            *(self.repo / "docs").rglob("*.md"),
        ]
        pattern = re.compile(r"(?<!!)\[[^\]]*\]\(([^)]+)\)")
        missing: list[str] = []
        for document in documents:
            for match in pattern.finditer(document.read_text(encoding="utf-8")):
                target = match.group(1).strip().strip("<>")
                if target.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                relative = unquote(target.split("#", 1)[0])
                if relative and not (document.parent / relative).exists():
                    missing.append(f"{document.relative_to(self.repo)}: {target}")
        self.assertEqual(missing, [])

    def test_docs_do_not_reference_retired_offline_test_tree(self) -> None:
        references = [
            str(document.relative_to(self.repo))
            for document in (self.repo / "docs").rglob("*.md")
            if "offline/tests/" in document.read_text(encoding="utf-8")
        ]
        self.assertEqual(references, [])

    def test_documented_script_paths_exist(self) -> None:
        pattern = re.compile(r"scripts/[A-Za-z0-9_./-]+\.(?:py|bash|sh)")
        missing: list[str] = []
        for document in (self.repo / "docs").rglob("*.md"):
            for relative in pattern.findall(document.read_text(encoding="utf-8")):
                if not (self.repo / relative).is_file():
                    missing.append(f"{document.relative_to(self.repo)}: {relative}")
        self.assertEqual(missing, [])

    def test_one_n310_template_passes_monostatic_contract(self) -> None:
        source = self.repo / "config" / "BS_N310_Monostatic_1USRP.yaml"
        config = load_yaml(source)
        with tempfile.TemporaryDirectory(prefix="openisac-monostatic-contract-") as tmp:
            launch_dir = Path(tmp)
            shutil.copyfile(source, launch_dir / "BS.yaml")
            errors, _ = _recording_monostatic_issues(config, launch_dir)
        self.assertEqual(errors, [])
        self.assertGreaterEqual(
            float(config["power_control"]["optimizer_minimum_average_rate"]),
            6.0,
        )


if __name__ == "__main__":
    unittest.main()
