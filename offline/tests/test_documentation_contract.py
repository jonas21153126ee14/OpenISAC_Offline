from __future__ import annotations

import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
ROOT_GUIDE = ROOT / "Start_Guide_zh-TW.md"
RETAINED_DOCS = (
    ROOT / "README.md",
    ROOT_GUIDE,
    DOCS / "Config_Setting.md",
    DOCS / "Simulation_Guide.md",
    DOCS / "Implenment_Guide.md",
    DOCS / "Common_Issues_And_Solutions_zh-TW.md",
    DOCS / "USRP_N310_2PC_4Antenna_Experiment_Checklist_zh-TW.md",
    DOCS / "Offline" / "Dataset_Format.md",
    DOCS / "Offline" / "Offline_Analysis_Framework_Specification.md",
    DOCS / "Offline" / "Offline_System_Architecture_zh-TW.md",
    DOCS / "Offline" / "OpenISAC_Hook_Design.md",
    DOCS / "Power_Control" / "README.md",
    DOCS / "Power_Control" / "Manual_Power_Control_Simulation_zh-TW.md",
)
RETIRED_DOCS = (
    DOCS / "Start_Guide_zh-TW.md",
    DOCS / "OCXO_PPM_MAPPING.md",
    DOCS / "Offline" / "OpenISAC_Architecture_Analysis.md",
    *(DOCS / "Offline" / name for name in (
        "Phase0_Dataset_IO_ch.md",
        "Phase1_Communication_Capture_ch.md",
        "Phase2_Sensing_Capture_zh-TW.md",
        "Phase3_Uplink_Capture_zh-TW.md",
        "Phase4_Replay_zh-TW.md",
    )),
    *(DOCS / "Power_Control" / f"Power_Control_Phase{phase}.md" for phase in range(5)),
)
RETAINED_CONFIGS = {
    "BS_Sim_Record.yaml",
    "UE_Sim_Record.yaml",
    "BS_N310_Monostatic_2USRP_SISO_Recording.yaml",
    "UE_N310_Monostatic_2USRP_SISO_Recording.yaml",
    "BS_N310_Monostatic_2USRP_SISO_Fixed_Constellation_Power_Control.yaml",
    "UE_N310_Monostatic_2USRP_SISO_Fixed_Constellation_Power_Control.yaml",
    "BS_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml",
    "UE_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml",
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
    "BS_N310_Monostatic.yaml",
    "BS_N310_Bistatic.yaml",
    "UE_N310_Bistatic.yaml",
)


class DocumentationContractTests(unittest.TestCase):
    def test_cmake_does_not_reference_deleted_cpp_sources(self):
        text = (ROOT / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertNotRegex(text, r"(?:tests|tools)/[^\s)]+\.cpp")
        self.assertNotIn("OPENISAC_BUILD_POWER_CONTROL_PHASE_TESTS", text)
        self.assertNotIn("PowerControlCase2Report", text)
        self.assertNotIn("LDPCFixedBench", text)

    def test_retained_and_retired_document_sets(self):
        for path in RETAINED_DOCS:
            self.assertTrue(path.is_file(), path.relative_to(ROOT))
        for path in RETIRED_DOCS:
            self.assertFalse(path.exists(), path.relative_to(ROOT))

    def test_config_directory_has_only_supported_entrypoints(self):
        actual = {path.name for path in (ROOT / "config").glob("*.yaml")}
        self.assertEqual(actual, RETAINED_CONFIGS)

    def test_root_guide_contains_current_entrypoints(self):
        text = ROOT_GUIDE.read_text(encoding="utf-8")
        self.assertIn("cmake -S . -B build", text)
        self.assertIn("python3 -B scripts/check_recording.py", text)
        self.assertIn("packet_sequence", text)
        self.assertIn("BS_N310_Monostatic_2USRP_SISO_Recording.yaml", text)
        self.assertIn("UE_N310_Monostatic_2USRP_SISO_Recording.yaml", text)
        self.assertIn("BS_N310_Monostatic_2USRP_SISO_Fixed_Constellation_Power_Control.yaml", text)
        self.assertIn("UE_N310_Monostatic_2USRP_SISO_Fixed_Constellation_Power_Control.yaml", text)
        self.assertIn("BS_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml", text)
        self.assertIn("UE_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml", text)

    def test_manual_power_control_guide_uses_current_targets(self):
        path = DOCS / "Power_Control" / "Manual_Power_Control_Simulation_zh-TW.md"
        text = path.read_text(encoding="utf-8")
        self.assertIn("./ChannelSimulator BS.yaml", text)
        self.assertIn("./BS", text)
        self.assertIn("./UE", text)
        self.assertIn("dynamic_constellation_counts_by_role", text)
        self.assertIn("--capture-mode isac", text)
        self.assertIn("graded_multitap_tdl", text)
        self.assertIn("codex_isac_full_graded5_snr22_rmin4p5_r10", text)
        self.assertNotIn("PowerControlCase2Report", text)
        self.assertNotIn("OPENISAC_BUILD_POWER_CONTROL_PHASE_TESTS", text)

    def test_power_control_handbooks_use_effective_payload_coverage(self):
        paths = (
            DOCS / "Implenment_Guide.md",
            DOCS / "N310_Monostatic_Implementation_Manual_zh-TW.md",
            DOCS / "N310_Monostatic_Troubleshooting_Manual_zh-TW.md",
            DOCS / "USRP_N310_2PC_4Antenna_Experiment_Checklist_zh-TW.md",
        )
        for path in paths:
            text = path.read_text(encoding="utf-8")
            self.assertIn("effective_payload_tx_frames", text, path.relative_to(ROOT))
            self.assertNotIn("matched_frames / rx_frames", text, path.relative_to(ROOT))
            self.assertNotIn("matched_frames/rx_frames", text, path.relative_to(ROOT))
            self.assertNotIn("matched/rx", text, path.relative_to(ROOT))

    def test_fixed_mixed16_example_covers_all_subcarriers(self):
        path = DOCS / "Power_Control" / "config" / "Power_Control_Phase1_Mixed16.yaml"
        text = path.read_text(encoding="utf-8")
        allocations = [
            (int(first), int(last), constellation)
            for first, last, constellation in re.findall(
                r"first_subcarrier:\s*(\d+).*?last_subcarrier:\s*(\d+).*?constellation:\s*([^,}\s]+)",
                text,
            )
        ]
        self.assertEqual(len(allocations), 16)
        self.assertEqual(allocations[0][0], 0)
        self.assertEqual(allocations[-1][1], 1023)
        for previous, current in zip(allocations, allocations[1:]):
            self.assertEqual(previous[1] + 1, current[0])
        self.assertEqual(len({entry[2] for entry in allocations}), 16)

    def test_documents_do_not_reference_retired_configs_or_docs(self):
        candidates = list(ROOT.glob("*.md")) + list(DOCS.rglob("*.md"))
        offenders: list[str] = []
        retained_names = {path.name for path in RETAINED_DOCS}
        retired_names = {
            path.name for path in RETIRED_DOCS if path.name not in retained_names
        }
        for path in candidates:
            text = path.read_text(encoding="utf-8")
            for retired in (*RETIRED_CONFIG_REFERENCES, *retired_names):
                if retired in text:
                    offenders.append(f"{path.relative_to(ROOT)} -> {retired}")
        self.assertEqual(offenders, [])

    def test_relative_markdown_links_resolve(self):
        markdown_files = list(ROOT.glob("*.md")) + list(DOCS.rglob("*.md"))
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
