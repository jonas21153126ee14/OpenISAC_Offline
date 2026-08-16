#include "Common.hpp"
#include "OFDMCore.hpp"

#include <algorithm>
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
    require(
        bs.power_control.enabled == ue.power_control.enabled,
        "BS/UE power-control mode mismatch");
    require(
        !bs.power_control.enabled,
        "retained entrypoint templates must default to legacy QPSK");
    require(
        !bs.power_control.phase3.enabled &&
            !ue.power_control.phase3.enabled,
        "retained entrypoint templates must default Phase3 optimizer off");
    require(
        !bs.power_control.phase4.enabled &&
            !ue.power_control.phase4.enabled,
        "retained entrypoint templates must default Phase4 dynamic mode off");
}

void check_power_control_fragment(
    const std::filesystem::path& path,
    bool expect_all_256qam)
{
    const YAML::Node root = YAML::LoadFile(path.string());
    PowerControlConfig config;
    require(
        config_detail::load_power_control_config(
            root["power_control"], 1024, config),
        "failed to parse " + path.string());
    require(config.enabled, "fixed fragment must enable power control");
    require(
        power_control_fixed_mode_enabled(config),
        "fixed fragment must select fixed mode");
    require(
        config.static_plan.constellation_ids.size() == 1024,
        "Phase1 fragment allocation length mismatch");
    require(
        config.static_plan.power_linear.size() == 1024,
        "Phase1 fragment power length mismatch");
    require(
        config.plan_tag ==
            openisac::power_control::allocation_plan_tag(
                config.static_plan),
        "Phase1 fragment cached plan tag mismatch");
    if (expect_all_256qam) {
        require(
            std::all_of(
                config.static_plan.constellation_ids.begin(),
                config.static_plan.constellation_ids.end(),
                [](openisac::power_control::ConstellationId id) {
                    return id ==
                        openisac::power_control::ConstellationId::Qam256;
                }),
            "256QAM fragment did not select 256QAM on every subcarrier");
    } else {
        for (const auto& definition :
             openisac::power_control::constellation_catalog()) {
            require(
                std::find(
                    config.static_plan.constellation_ids.begin(),
                    config.static_plan.constellation_ids.end(),
                    definition.id) !=
                    config.static_plan.constellation_ids.end(),
                std::string("mixed fragment is missing ") +
                    definition.name);
        }
    }
}

void check_power_control_header_contract() {
    const std::uint16_t payload_len = 1024;
    const LdpcMiniHeader header{
        LdpcPacketFraming::kPowerControlVersion,
        LdpcPacketFraming::kFlagPowerControl,
        payload_len,
        0,
        77,
        0xA5,
    };
    const std::uint64_t word =
        LdpcPacketFraming::pack_header(header);
    LdpcMiniHeader decoded;
    require(
        LdpcPacketFraming::unpack_header(word, decoded),
        "Phase1 mini-header failed round trip");
    require(
        LdpcPacketFraming::is_power_control(decoded),
        "Phase1 mini-header lost its mode");
    require(
        decoded.plan_tag == header.plan_tag,
        "Phase1 mini-header lost its plan tag");
    require(
        decoded.payload_blocks ==
            LdpcPacketFraming::payload_blocks_field_for_len(
                payload_len),
        "Phase1 mini-header did not derive payload blocks");

    bool rejected = false;
    try {
        auto invalid = header;
        invalid.flags = LdpcPacketFraming::kFlags;
        (void)LdpcPacketFraming::pack_header(invalid);
    } catch (const std::runtime_error&) {
        rejected = true;
    }
    require(
        rejected,
        "Phase1 header without power-control flag was accepted");
}

void check_phase3_fragment(const std::filesystem::path& path) {
    const YAML::Node root = YAML::LoadFile(path.string());
    PowerControlConfig config;
    require(
        config_detail::load_power_control_config(
            root["power_control"], 1024, config),
        "failed to parse " + path.string());
    require(config.enabled, "optimizer fragment must enable power control");
    require(
        power_control_optimizer_enabled(config),
        "optimizer fragment must enable the BS optimizer");
    require(
        !power_control_modem_enabled(config),
        "optimizer-only fragment must not apply a modem plan");
    require(
        config.phase3.sensing_mode ==
            openisac::power_control::SensingFilterMode::MatchedFilter,
        "Phase3 fragment must parse MF mode");
    require(
        config.phase3.optimizer.minimum_average_rate == 6.0 &&
            config.phase3.optimizer.average_power == 6.0 &&
            config.phase3.optimizer.peak_power == 10.0,
        "Phase3 fragment optimizer constraints mismatch");
    require(
        config.phase3.csi_min_observations == 8 &&
            config.phase3.update_interval_frames == 128,
        "Phase3 fragment CSI cadence mismatch");
    openisac::power_control::Phase3CsiAccumulator accumulator(
        config.phase3, 1024);
    require(
        accumulator.observation_count() == 0,
        "Phase3 fragment failed to construct CSI accumulator");
}

void check_phase4_fragment(const std::filesystem::path& path) {
    const YAML::Node root = YAML::LoadFile(path.string());
    PowerControlConfig config;
    require(
        config_detail::load_power_control_config(
            root["power_control"], 1024, config),
        "failed to parse " + path.string());
    require(config.enabled, "dynamic fragment must enable power control");
    require(
        power_control_optimizer_enabled(config),
        "dynamic BS fragment must enable optimizer");
    require(
        power_control_dynamic_mode_enabled(config),
        "dynamic fragment must enable dynamic mode");
    require(
        config.phase4.announcement_interval_frames == 16 &&
            config.phase4.maximum_announcement_retries == 0,
        "Phase4 announcement policy mismatch");
    openisac::power_control::require_valid_phase4_runtime_config(
        config.phase4);
}

void check_power_control_master_switch_contract() {
    const YAML::Node invalid = YAML::Load(R"yaml(
power_control:
  enabled: false
  optimizer_enabled: true
  dynamic_enabled: true
)yaml");
    PowerControlConfig config;
    require(
        !config_detail::load_power_control_config(
            invalid["power_control"], 1024, config),
        "disabled master switch accepted active subfeatures");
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
    if (argc != 10) {
        std::cerr
            << "usage: ConfigTemplateTests BS_SIM UE_SIM BS_N310_MONO "
               "BS_N310_BI UE_N310_BI PC_256QAM PC_MIXED7 PC_PHASE3 PC_PHASE4\n";
        return 2;
    }
    try {
        check_pair(argv[1], argv[2], "sim", true);
        check_n310_monostatic(argv[3]);
        check_pair(argv[4], argv[5], "uhd", false);
        check_n310_bistatic(argv[4], argv[5]);
        check_power_control_fragment(argv[6], true);
        check_power_control_fragment(argv[7], false);
        check_power_control_header_contract();
        check_phase3_fragment(argv[8]);
        check_phase4_fragment(argv[9]);
        check_power_control_master_switch_contract();
        std::cout << "all retained config templates parsed and passed pair invariants\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
