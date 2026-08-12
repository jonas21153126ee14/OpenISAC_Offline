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
    const std::string& expected_backend,
    bool expected_uplink) {
    Config bs = make_default_bs_config();
    Config ue = make_default_ue_config();
    require(load_bs_config_from_yaml(bs, bs_path.string()), "failed to parse " + bs_path.string());
    require(load_ue_config_from_yaml(ue, ue_path.string()), "failed to parse " + ue_path.string());
    require(bs.radio.radio_backend == expected_backend, "unexpected BS radio backend");
    require(ue.radio.radio_backend == expected_backend, "unexpected UE radio backend");
    require(
        bs.uplink.enabled == expected_uplink && ue.uplink.enabled == expected_uplink,
        "unexpected uplink state");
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

void check_n310_common(const Config& config, const std::string& label) {
    require(config.radio.radio_backend == "uhd", label + " must use UHD");
    require(config.rf_sampling.sample_rate == 51200000.0, label + " sample rate must be 51.2 MS/s");
    require(
        config.usrp_device.device_args.find("type=n3xx") != std::string::npos &&
            config.usrp_device.device_args.find("addr=192.168.20.2") != std::string::npos &&
            config.usrp_device.device_args.find("master_clock_rate=122.88e6") != std::string::npos,
        label + " must carry the verified N310 device arguments");
}

void check_n310_monostatic(const std::filesystem::path& path) {
    Config config = make_default_bs_config();
    require(load_bs_config_from_yaml(config, path.string()), "failed to parse " + path.string());
    check_n310_common(config, "N310 monostatic BS");
    require(!config.uplink.enabled, "monostatic template must disable uplink");
    require(config.clock_time.clock_source == "internal", "one-N310 clock must default to internal");
    require(config.clock_time.time_source == "internal", "one-N310 time must default to internal");
    require(config.downlink.tx_channel == 0, "N310 monostatic TX must use channel 0");
    require(config.sensing.rx_channel_count == 1, "N310 monostatic must use one sensing RX");
    require(config.sensing.rx_channels.size() == 1, "N310 monostatic RX map must have one entry");
    require(config.sensing.rx_channels[0].usrp_channel == 1, "N310 monostatic RX must use channel 1");
    require(config.sensing.rx_channels[0].rx_antenna == "TX/RX", "N310 RX antenna must match hardware");
    require(config.sensing.backend_processing_enabled, "N310 monostatic must preserve runtime RD");
    require(
        config.offline_recorder.profile == openisac::offline::CaptureProfile::SensingFull,
        "N310 monostatic must use sensing_full, never tx_only");
    require(
        config.offline_recorder.start_trigger == openisac::offline::StartTrigger::Immediate,
        "N310 monostatic must start without a UE payload");
    require(
        config.offline_recorder.yaml_snapshots.size() == 1 &&
            config.offline_recorder.yaml_snapshots[0].filename() == "BS.yaml",
        "N310 monostatic must snapshot only BS.yaml");
}

void check_n310_bistatic(
    const std::filesystem::path& bs_path,
    const std::filesystem::path& ue_path) {
    Config bs = make_default_bs_config();
    Config ue = make_default_ue_config();
    require(load_bs_config_from_yaml(bs, bs_path.string()), "failed to parse " + bs_path.string());
    require(load_ue_config_from_yaml(ue, ue_path.string()), "failed to parse " + ue_path.string());
    check_n310_common(bs, "N310 bistatic BS");
    check_n310_common(ue, "N310 bistatic UE");
    require(
        bs.clock_time.clock_source == "external" && bs.clock_time.time_source == "external" &&
            ue.clock_time.clock_source == "external" && ue.clock_time.time_source == "external",
        "two-N310 test must require shared external clock and PPS");
    require(bs.sensing.backend_processing_enabled, "bistatic BS must preserve runtime RD");
    require(ue.sensing.backend_processing_enabled && ue.sensing.bi_enabled,
            "bistatic UE must enable and preserve bistatic sensing");
}

}  // namespace

int main(int argc, char** argv) {
    if (argc != 6) {
        std::cerr << "usage: ConfigTemplateTests BS_SIM UE_SIM BS_N310_MONO BS_N310_BI UE_N310_BI\n";
        return 2;
    }
    try {
        check_pair(argv[1], argv[2], "sim", true);
        check_n310_monostatic(argv[3]);
        check_pair(argv[4], argv[5], "uhd", false);
        check_n310_bistatic(argv[4], argv[5]);
        std::cout << "all retained config templates parsed and passed pair invariants\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
