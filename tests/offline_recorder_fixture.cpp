#include "offline/RecorderManager.hpp"

#include <complex>
#include <cmath>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>

namespace {

using openisac::offline::CaptureProfile;
using openisac::offline::CaptureRecord;
using openisac::offline::CaptureRole;
using openisac::offline::RecorderConfig;
using openisac::offline::RecorderManager;
using openisac::offline::RecorderSessionInfo;
using openisac::power_control::AllocationPlan;
using openisac::power_control::ConstellationId;
using openisac::power_control::SensingFilterMode;

AllocationPlan make_power_control_plan() {
    AllocationPlan plan;
    plan.plan_id = 42;
    plan.activation_frame = 42;
    plan.sensing_mode = SensingFilterMode::ReciprocalFilter;
    plan.constellation_ids = {
        ConstellationId::Qam256,
        ConstellationId::Qam64,
        ConstellationId::Apsk32,
    };
    plan.power_linear = {4.0, 6.0, 8.0};
    plan.average_power = 6.0;
    plan.peak_power = 10.0;
    plan.minimum_average_rate = 6.0;
    plan.ber_threshold = 1.0e-4;
    plan.coherent_symbols = 16;
    return plan;
}

void write_snapshot(const std::filesystem::path& path, const std::string& text) {
    std::ofstream out(path, std::ios::binary);
    out << text;
    if (!out) throw std::runtime_error("failed to write fixture YAML");
}

void fill_common(CaptureRecord& record, std::uint64_t local_index) {
    record.identity.local_capture_index = local_index;
    record.identity.air_frame_seq = 42 + local_index;
    record.identity.frame_start_symbol_index = 2 * local_index;
    record.identity.radio_time_ns = 1'000'000'000 + static_cast<std::int64_t>(local_index);
    record.identity.first_sample_index = 100 + static_cast<std::int64_t>(local_index) * 8;
    record.identity.generation = 3;
    record.identity.host_time_ns = openisac::offline::recorder_host_time_ns();
    record.ofdm.fft_size = 3;
    record.ofdm.cp_length = 1;
    record.ofdm.num_symbols = 2;
    record.ofdm.sync_pos = 0;
    record.ofdm.sample_rate_hz = 1.0e6;
    record.ofdm.bandwidth_hz = 1.0e6;
    record.rf.center_frequency_hz = 2.4e9;
    record.rf.clock_source = "internal";
    record.rf.time_source = "internal";
    record.rf.duplex_mode = "tdd";
}

CaptureRecord make_tx(std::uint64_t local_index) {
    CaptureRecord record;
    record.role = CaptureRole::BsDownlinkTx;
    fill_common(record, local_index);
    record.rf.tx_gain_db = 10.0;
    record.artifacts.raw_iq = {
        {0.0F, 0.0F}, {1.0F, -1.0F}, {2.0F, -2.0F}, {3.0F, -3.0F},
        {4.0F, -4.0F}, {5.0F, -5.0F}, {6.0F, -6.0F}, {7.0F, -7.0F},
    };
    record.artifacts.tx_symbol_grid = {
        {0.0F, 10.0F}, {1.0F, 11.0F}, {2.0F, 12.0F},
        {-0.70710678F, -0.70710678F}, {101.0F, 111.0F},
        {0.70710678F, 0.70710678F},
    };
    record.artifacts.tx_resource_type = {3, 3, 3, 1, 2, 1};
    record.artifacts.tx_payload = {0xa5U};
    record.artifacts.tx_information_bits = {1, 0, 1, 0, 0, 1, 0, 1};
    record.artifacts.tx_coded_bits = {1, 1, 0, 0};
    record.artifacts.tx_qpsk_indices = {3, 0};
    record.artifacts.tx_packets.push_back({
        9, 0, 0, 1, 0, 8, 0, 4, 0, 2,
    });
    record.power_control_plan = make_power_control_plan();
    openisac::offline::PowerControlCandidateMetadata candidate;
    candidate.plan = make_power_control_plan();
    candidate.plan.plan_id = 3007;
    candidate.plan.activation_frame = 74;
    candidate.source_air_frame = 42;
    candidate.csi_observations = 8;
    candidate.csi_raw_mean_gain = 0.75;
    candidate.csi_normalized_mean_gain = 1.0;
    candidate.matched_filter_metric = 12.5;
    candidate.reciprocal_filter_metric = 18.25;
    record.power_control_candidate = std::move(candidate);
    return record;
}

std::vector<std::complex<float>> make_cp_ofdm_iq(
    const std::vector<std::complex<float>>& symbol_major_grid,
    std::size_t fft_size,
    std::size_t cp_length,
    std::size_t symbols) {
    const float scale = 1.0F / std::sqrt(static_cast<float>(fft_size));
    const float two_pi = 2.0F * std::acos(-1.0F);
    std::vector<std::complex<float>> output;
    output.reserve(symbols * (fft_size + cp_length));
    for (std::size_t symbol = 0; symbol < symbols; ++symbol) {
        std::vector<std::complex<float>> body(fft_size);
        for (std::size_t sample = 0; sample < fft_size; ++sample) {
            std::complex<float> value{0.0F, 0.0F};
            for (std::size_t subcarrier = 0; subcarrier < fft_size; ++subcarrier) {
                const float phase = two_pi * static_cast<float>(subcarrier * sample) /
                                    static_cast<float>(fft_size);
                value += symbol_major_grid[symbol * fft_size + subcarrier] *
                         std::complex<float>(std::cos(phase), std::sin(phase));
            }
            body[sample] = value * scale;
        }
        output.insert(output.end(), body.end() - static_cast<std::ptrdiff_t>(cp_length), body.end());
        output.insert(output.end(), body.begin(), body.end());
    }
    return output;
}

CaptureRecord make_rx(std::uint64_t local_index) {
    CaptureRecord record;
    record.role = CaptureRole::UeDownlinkRx;
    fill_common(record, local_index);
    record.identity.air_frame_seq.reset();
    record.identity.frame_start_symbol_index.reset();
    record.rf.rx_gain_db = 20.0;
    record.rx_grid_stage = "post_fft_pre_equalizer";
    record.channel_estimator = "sync_lmmse";
    record.channel_stage = "pre_equalizer";
    record.artifacts.rx_symbol_grid = {
        {0.0F, 1.0F}, {1.0F, 2.0F}, {2.0F, 3.0F},
        {10.0F, 11.0F}, {11.0F, 12.0F}, {12.0F, 13.0F},
    };
    record.artifacts.raw_iq = make_cp_ofdm_iq(
        record.artifacts.rx_symbol_grid, 3, 1, 2);
    record.artifacts.rx_equalized_grid = {
        {0.0F, 0.5F}, {0.5F, 1.0F}, {1.0F, 1.5F},
        {-0.70710678F, -0.70710678F}, {5.5F, 6.0F},
        {0.70710678F, 0.70710678F},
    };
    record.artifacts.channel_anchor_count = 2;
    record.artifacts.channel_est = {
        {1.0F, 0.0F}, {2.0F, 0.0F}, {3.0F, 0.0F},
        {1.0F, 1.0F}, {2.0F, 1.0F}, {3.0F, 1.0F},
    };
    record.artifacts.channel_anchor_symbols = {0, 1};
    record.artifacts.llr = {-2.0F, -2.0F, 2.0F, 2.0F};
    record.artifacts.decoded_payload = {0xa5U};
    record.artifacts.rx_packets.push_back({9, 0, 0, 1});
    record.llr_scale = 2.0F;
    record.llr_noise_variance = 0.5;
    return record;
}

CaptureRecord make_ul_tx(std::uint64_t local_index) {
    CaptureRecord record = make_tx(local_index);
    record.role = CaptureRole::UeUplinkTx;
    record.rf.duplex_mode = "fdd";
    record.active_window_offset_samples = 0;
    record.active_window_sample_count = record.artifacts.raw_iq.size();
    record.timing_advance_samples = 3;
    record.rx_alignment_shift_samples = -1;
    record.waveform_enabled = true;
    record.idle_waveform = "zero";
    return record;
}

CaptureRecord make_ul_rx(std::uint64_t local_index) {
    CaptureRecord record = make_rx(local_index);
    record.role = CaptureRole::BsUplinkRx;
    record.rf.duplex_mode = "fdd";
    record.active_window_offset_samples = 0;
    record.active_window_sample_count = record.artifacts.raw_iq.size();
    return record;
}

}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc != 2) {
            throw std::invalid_argument("usage: OfflineRecorderFixture <output-directory>");
        }
        const std::filesystem::path output(argv[1]);
        std::filesystem::create_directories(output);
        const auto bs_yaml = output / "BS.yaml";
        const auto ue_yaml = output / "UE.yaml";
        write_snapshot(bs_yaml, "radio_backend: {value: sim}\n");
        write_snapshot(ue_yaml, "radio_backend: {value: sim}\n");

        RecorderConfig config;
        config.enable = true;
        config.output_dir = output;
        config.dataset_id = "cpp_recorder_fixture";
        config.node_id = "node0";
        config.profile = CaptureProfile::CommunicationFull;
        config.queue_capacity_frames = 4;
        config.yaml_snapshots = {bs_yaml, ue_yaml};

        RecorderSessionInfo info;
        info.application = "Fixture";
        info.radio_backend = "sim";
        info.sample_rate_hz = 1.0e6;
        info.build_type = "Test";

        RecorderManager manager(config, info);
        manager.start();
        const auto tx_index = manager.reserve(0);
        const auto rx_index = manager.reserve(1);
        const auto ul_tx_index = manager.reserve_uplink(0);
        const auto ul_rx_index = manager.reserve_uplink(1);
        if (!tx_index || !rx_index || !ul_tx_index || !ul_rx_index ||
            !manager.submit(make_tx(*tx_index)) ||
            !manager.submit(make_rx(*rx_index)) ||
            !manager.submit(make_ul_tx(*ul_tx_index)) ||
            !manager.submit(make_ul_rx(*ul_rx_index))) {
            throw std::runtime_error("fixture recorder submission failed");
        }
        manager.stop();
        std::cout << manager.session_root().string() << '\n';
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "OfflineRecorderFixture failed: " << error.what() << '\n';
        return 1;
    }
}
