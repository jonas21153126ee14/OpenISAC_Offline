from __future__ import annotations

import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
START_GUIDES = (
    DOCS / "Getting_Started_Record_Analyze_Replay_zh-TW.md",
    DOCS / "Getting_Started_Record_Analyze_Replay.md",
)
RETAINED_CONFIGS = {
    "BS_Sim_Record.yaml",
    "UE_Sim_Record.yaml",
    "BS_N310_Monostatic.yaml",
    "BS_N310_Bistatic.yaml",
    "UE_N310_Bistatic.yaml",
}
RETIRED_CONFIG_REFERENCES = (
    "BS_Sim.yaml",
    "UE_Sim.yaml",
    "BS_Sim_Duplex.yaml",
    "UE_Sim_Duplex.yaml",
    "BS_Sim_eRTM.yaml",
    "UE_Sim_eRTM.yaml",
    "BS_B210_Duplex.yaml",
    "UE_B210_Duplex.yaml",
    "BS_X310_Duplex.yaml",
    "UE_X310_Duplex.yaml",
)
RECORDER_PROFILES = (
    "metadata_only",
    "communication_minimal",
    "communication_full",
    "sensing_paired",
    "sensing_full",
    "isac_full",
    "tx_only",
    "rx_only",
)


class DocumentationContractTests(unittest.TestCase):
    def test_normal_build_excludes_power_control_phase_test_binaries(self):
        text = (ROOT / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertRegex(
            text,
            r"option\(\s*OPENISAC_BUILD_POWER_CONTROL_PHASE_TESTS"
            r"[\s\S]*?\sOFF\s*\)",
        )
        guard = text.index("if(OPENISAC_BUILD_POWER_CONTROL_PHASE_TESTS)")
        guard_end = text.index("\n    endif()\n\n    # Phase 4", guard)
        guarded_text = text[guard:guard_end]
        for phase in range(5):
            self.assertIn(
                f"add_executable(PowerControlPhase{phase}Tests",
                guarded_text,
            )

    def test_manual_power_control_guide_uses_flat_build_layout(self):
        text = (
            ROOT / "docs" / "Power_Control" /
            "Manual_Power_Control_Simulation_zh-TW.md"
        ).read_text(encoding="utf-8")
        self.assertIn("./ChannelSimulator BS.yaml", text)
        self.assertIn("./BS", text)
        self.assertIn("./UE", text)
        self.assertIn("build/data/<RUN_ID>", text)
        self.assertIn("dynamic_constellation_counts_by_role", text)
        self.assertIn("PowerControlCase2Report", text)
        self.assertNotIn("build/bin", text)
        self.assertNotIn("build-release", text)

    def test_config_directory_has_only_supported_entrypoints(self):
        actual = {path.name for path in (ROOT / "config").glob("*.yaml")}
        self.assertEqual(actual, RETAINED_CONFIGS)

    def test_start_guides_are_portable_release_only_and_activate_once(self):
        for path in START_GUIDES:
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"/home/[^/\s`]+/workarea/OpenISAC_Offline")
            self.assertNotRegex(text, r"(?i)\w+@\w+-VMware")
            self.assertIn("~/workarea/OpenISAC_Offline", text)
            self.assertEqual(text.count("source .venv/bin/activate"), 1)
            self.assertNotRegex(text, r"build-phase\d|build-debug")
            self.assertNotRegex(text, r"(?m)^\s*export\s+")
            self.assertIn("cmake -S . -B build", text)
            self.assertNotIn("OpenISAC_Offline/build-release", text)
            self.assertIn("python3 -B scripts/check_recording.py", text)
            self.assertRegex(text, r"(?mi)^## 6\. .*(?:select|選擇)")
            self.assertIn("packet_sequence", text)
            self.assertIn("0p1x.mp4", text)
            self.assertIn("0p01x.mp4", text)
            self.assertIn("BS_N310_Monostatic.yaml", text)
            self.assertIn("BS_N310_Bistatic.yaml", text)
            self.assertIn("UE_N310_Bistatic.yaml", text)
            for profile in RECORDER_PROFILES:
                self.assertIn(f"`{profile}`", text)

    def test_published_and_source_docs_do_not_reference_retired_configs(self):
        candidates = list(DOCS.rglob("*.md")) + list(DOCS.rglob("*.html"))
        candidates += list((ROOT / "site" / "src").rglob("*.md"))
        offenders: list[str] = []
        for path in candidates:
            text = path.read_text(encoding="utf-8")
            for retired in RETIRED_CONFIG_REFERENCES:
                if retired in text:
                    offenders.append(f"{path.relative_to(ROOT)} -> {retired}")
        self.assertEqual(offenders, [])

    def test_offline_documents_live_below_offline_directory(self):
        for name in (
            "Dataset_Format.md",
            "Offline_Analysis_Framework_Specification.md",
            "OpenISAC_Hook_Design.md",
            "Phase0_Dataset_IO_ch.md",
            "Phase4_Replay_zh-TW.md",
            "Common_Issues_And_Solutions_zh-TW.md",
            "Offline_System_Architecture_zh-TW.md",
        ):
            self.assertFalse((DOCS / name).exists())
            self.assertTrue((DOCS / "Offline" / name).is_file())

    def test_relative_markdown_links_resolve(self):
        markdown_files = list(START_GUIDES) + list((DOCS / "Offline").glob("*.md"))
        pattern = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
        missing: list[str] = []
        for source in markdown_files:
            text = source.read_text(encoding="utf-8")
            for raw_target in pattern.findall(text):
                target = raw_target.split("#", 1)[0].strip()
                if not target or "://" in target or target.startswith("mailto:"):
                    continue
                resolved = (source.parent / target).resolve()
                if not resolved.exists():
                    missing.append(f"{source.relative_to(ROOT)} -> {target}")
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
