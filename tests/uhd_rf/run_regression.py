#!/usr/bin/env python3
"""Build the real UHD backend and prove RF fault-test sensitivity with mutations.

No hardware is discovered: the executable selects type=openisac_rf_test.
Mutations are generated only under the output directory; source is never edited.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def execute(args, log, env, timeout=120):
    result = subprocess.run(args, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, env=env, timeout=timeout)
    log.write_text(result.stdout, encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()
    suite = Path(__file__).resolve().parent
    repo = suite.parent.parent
    backend = repo / "src/UhdBackend.cpp"
    output = args.output.resolve()
    if output == repo or output == suite or output in repo.parents:
        parser.error("output must be a dedicated build/evidence directory")
    output.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, UHD_LOG_CONSOLE_LEVEL="error")
    original = backend.read_text(encoding="utf-8")
    variants = [("production", original, None)]
    mutations = [
        ("no_restore", "_rf_state.restore(*_usrp);", "/* mutation: no restoration */",
         "reset_rx_bandwidth"),
    ]
    for trigger, reason in [("tx_rate", "TX rate"), ("rx_rate", "RX rate"),
                            ("tx_bandwidth", "TX bandwidth"),
                            ("rx_bandwidth", "RX bandwidth")]:
        mutations.append(("omit_" + trigger, f'_restore_rf_state("{reason}");',
                          "/* mutation: omitted recovery hook */", "reset_" + trigger))
    for name, old, new, must_fail in mutations:
        if original.count(old) != 1:
            raise RuntimeError(f"{name}: mutation anchor is no longer unique")
        variants.append((name, original.replace(old, new), must_fail))
    raw_tunes, count = re.subn(
        r"resolved_rf_tune\(\s*request, result, uhd::tune_request_t::POLICY_MANUAL\)",
        "request", original)
    if count != 2:
        raise RuntimeError("raw_tune_request: expected exactly two tune-save sites")
    variants.append(("raw_tune_request", raw_tunes, "tracking_partial_policy_and_coercion"))
    source_paths = [backend, *sorted((repo / "include").glob("*Backend.hpp")),
                    repo / "include/RadioTypes.hpp", repo / "include/RfStateRestorer.hpp",
                    repo / "include/ShmRing.hpp", suite / "UhdRfIntegration.cpp",
                    suite / "RfFaultDevice.hpp",
                    suite / "OriginalAppRfModule.cpp",
                    suite / "CMakeLists.txt", Path(__file__).resolve()]
    initial_hashes = {str(p.relative_to(repo)): digest(p) for p in source_paths}
    report = {"started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "source_sha256": initial_hashes, "variants": [], "passed": False,
              "scope": "production UhdBackend + real libuhd + modeled RFIC reset; "
                       "no RFNoC/MPM/FPGA/network/analog hardware validation"}
    for command, name in [(["uhd_config_info", "--version"], "uhd_version"),
                           (["g++", "--version"], "compiler"),
                           (["cmake", "--version"], "cmake")]:
        result = execute(command, output / (name + ".log"), env)
        if result.returncode:
            raise RuntimeError(f"failed to identify {name}")
        report[name] = result.stdout.strip().splitlines()[0]
    report_path = output / "report.json"
    for name, text, must_fail in variants:
        work = output / name
        work.mkdir(exist_ok=True)
        chosen_source = backend
        if name != "production":
            chosen_source = work / "UhdBackend.mutated.cpp"
            chosen_source.write_text(text, encoding="utf-8")
        for command, label in [
            (["cmake", "-S", str(suite), "-B", str(work / "build"),
              "-DCMAKE_BUILD_TYPE=Debug",
              "-DOPENISAC_UHD_BACKEND_SOURCE=" + str(chosen_source)], "configure"),
            (["cmake", "--build", str(work / "build"), "-j", str(args.jobs)], "build")]:
            result = execute(command, work / (label + ".log"), env)
            if result.returncode:
                raise RuntimeError(f"{name} {label} failed: see {work}")
        binary = work / "build/UhdRfIntegration"
        result = execute([str(binary)], work / "run.log", env, timeout=60)
        cases = re.findall(r"^CASE (\S+) (PASS|FAIL)(.*)$", result.stdout, re.MULTILINE)
        case_results = {case: status for case, status, _ in cases}
        summary = re.search(r"^SUMMARY total=(\d+) passed=(\d+) failed=(\d+)$",
                            result.stdout, re.MULTILINE)
        valid = (summary is not None and len(cases) == int(summary[1])
                 and len(case_results) == len(cases)
                 and case_results.get("fault_model_stale_readback") == "PASS")
        passed = valid and ((must_fail is None and result.returncode == 0
                             and all(status == "PASS" for _, status, _ in cases))
                            or (must_fail is not None and result.returncode == 1
                                and case_results.get(must_fail) == "FAIL"))
        entry = {"name": name, "returncode": result.returncode, "accepted": bool(passed),
                 "expected_failing_case": must_fail, "cases": case_results,
                 "source_sha256": digest(chosen_source), "binary_sha256": digest(binary)}
        report["variants"].append(entry)
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"{name}: {'PASS' if passed else 'FAIL'} "
              f"({sum(status == 'FAIL' for _, status, _ in cases)} failing cases)", flush=True)
        if not passed:
            raise RuntimeError(f"{name}: unexpected result, see {work / 'run.log'}")
        if name == "production":
            ctest = execute(["ctest", "--test-dir", str(work / "build"),
                             "--output-on-failure"], work / "ctest.log", env)
            if ctest.returncode:
                raise RuntimeError("production CTest failed")
            execute(["ldd", str(binary)], work / "linked_libraries.log", env)
    if any(digest(repo / p) != sha for p, sha in initial_hashes.items()):
        raise RuntimeError("production source changed during validation")
    report["passed"] = True
    report["finished_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Report: {report_path}", flush=True)


if __name__ == "__main__":
    main()
