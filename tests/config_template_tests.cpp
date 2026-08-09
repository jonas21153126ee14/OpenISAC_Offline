#include "Common.hpp"

#include <filesystem>
#include <iostream>
#include <stdexcept>
#include <string>

namespace {

void require(bool condition, const std::string& message) {
    if (!condition) {
        throw std::runtime_error(message);
    }
}

void check_pair(
    const std::filesystem::path& bs_path,
    const std::filesystem::path& ue_path,
    const std::string& expected_backend) {
    Config bs = make_default_bs_config();
    Config ue = make_default_ue_config();
    require(load_bs_config_from_yaml(bs, bs_path.string()), "failed to parse " + bs_path.string());
    require(load_ue_config_from_yaml(ue, ue_path.string()), "failed to parse " + ue_path.string());
    require(bs.radio.radio_backend == expected_backend, "unexpected BS radio backend");
    require(ue.radio.radio_backend == expected_backend, "unexpected UE radio backend");
    require(bs.uplink.enabled && ue.uplink.enabled, "uplink must be enabled on both endpoints");
    require(
        bs.uplink.duplex.mode == ue.uplink.duplex.mode,
        "BS/UE duplex mode mismatch");
    require(
        bs.uplink.duplex.ul_symbol_start == ue.uplink.duplex.ul_symbol_start &&
            bs.uplink.duplex.ul_symbol_count == ue.uplink.duplex.ul_symbol_count &&
            bs.uplink.duplex.ul_guard_symbols == ue.uplink.duplex.ul_guard_symbols,
        "BS/UE TDD window mismatch");
    require(
        bs.offline_recorder.enable && ue.offline_recorder.enable,
        "Offline Recorder must be enabled on both endpoints");
    require(
        bs.offline_recorder.profile == openisac::offline::CaptureProfile::IsacFull &&
            ue.offline_recorder.profile == openisac::offline::CaptureProfile::IsacFull,
        "retained templates must use isac_full");
    require(
        bs.offline_recorder.start_trigger == openisac::offline::StartTrigger::FirstPayload &&
            ue.offline_recorder.start_trigger == openisac::offline::StartTrigger::FirstPayload,
        "retained templates must use first_payload");
    require(
        bs.offline_recorder.start_frame == 0 && ue.offline_recorder.start_frame == 0,
        "first_payload templates must use start_frame=0");
    require(
        bs.offline_recorder.frame_stride == 1 && ue.offline_recorder.frame_stride == 1,
        "retained templates must use frame_stride=1");
    require(
        bs.offline_recorder.dataset_id != ue.offline_recorder.dataset_id,
        "BS/UE Dataset IDs must differ");
    require(
        bs.offline_recorder.output_dir == ue.offline_recorder.output_dir,
        "BS/UE output parent must match");
    require(
        bs.ofdm.fft_size == ue.ofdm.fft_size &&
            bs.ofdm.cp_length == ue.ofdm.cp_length &&
            bs.ofdm.num_symbols == ue.ofdm.num_symbols,
        "BS/UE OFDM dimensions mismatch");
}

}  // namespace

int main(int argc, char** argv) {
    if (argc != 7) {
        std::cerr << "usage: ConfigTemplateTests BS_SIM UE_SIM BS_X310 UE_X310 BS_B210 UE_B210\n";
        return 2;
    }
    try {
        check_pair(argv[1], argv[2], "sim");
        check_pair(argv[3], argv[4], "uhd");
        check_pair(argv[5], argv[6], "uhd");
        std::cout << "all retained config templates parsed and passed pair invariants\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
