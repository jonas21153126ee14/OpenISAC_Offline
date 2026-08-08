#include "offline/RecorderManager.hpp"

#include <complex>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>

namespace {

using namespace openisac::offline;

void write_snapshot(const std::filesystem::path& path, const char* text) {
    std::ofstream out(path, std::ios::binary);
    out << text;
    if (!out) throw std::runtime_error("failed to write sensing fixture YAML");
}

void fill_common(CaptureRecord& record, std::uint64_t local_index) {
    record.role = CaptureRole::BsMonostaticRx;
    record.logical_channel_id = 2;
    record.identity.local_capture_index = local_index;
    record.identity.air_frame_seq = 9;
    record.identity.frame_start_symbol_index = 18;
    record.identity.generation = 4;
    record.identity.host_time_ns = recorder_host_time_ns();
    record.ofdm.fft_size = 4;
    record.ofdm.cp_length = 1;
    record.ofdm.num_symbols = 2;
    record.ofdm.sync_pos = 0;
    record.ofdm.sample_rate_hz = 4.0e6;
    record.ofdm.bandwidth_hz = 4.0e6;
    record.rf.center_frequency_hz = 2.4e9;
    record.rf.rx_gain_db = 12.0;
    record.rf.clock_source = "internal";
    record.rf.time_source = "internal";
    record.rf.duplex_mode = "tdd";
    record.sensing.mode = "monostatic";
    record.sensing.range_fft_size = 4;
    record.sensing.doppler_fft_size = 2;
}

void fill_runtime_rd(CaptureRecord& record) {
    // Reference produced by the same OpenISAC MTI + symmetric Hamming +
    // unnormalised range-IFFT/Doppler-FFT pipeline used by Offline RD replay.
    record.artifacts.rd_complex = {
        {0.420878798F, 0.097746491F}, {-0.260511160F, 0.081143379F},
        {0.052486122F, 0.0F}, {-0.181164011F, -0.160490528F},
        {0.067853726F, -0.097746491F}, {0.004070336F, 0.059151590F},
        {0.008461745F, 0.0F}, {-0.075276822F, 0.020195555F},
    };
}

}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc != 2) {
            throw std::invalid_argument(
                "usage: OfflineSensingRecorderFixture <output-directory>");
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
        config.dataset_id = "cpp_sensing_recorder_fixture";
        config.node_id = "bs0";
        config.profile = CaptureProfile::SensingPaired;
        config.queue_capacity_frames = 4;
        config.max_frames = 2;
        config.yaml_snapshots = {bs_yaml, ue_yaml};

        RecorderSessionInfo info;
        info.application = "BS";
        info.radio_backend = "sim";
        info.sample_rate_hz = 4.0e6;
        info.build_type = "Test";

        RecorderManager manager(config, info);
        manager.start();

        const auto pair_index = manager.reserve_sensing_pair(0);
        CaptureRecord pair;
        fill_common(pair, pair_index.value());
        pair.kind = CaptureKind::PairedRadioFrame;
        pair.sensing.symbol_count = 2;
        pair.sensing.symbol_stride = 1;
        pair.sensing.selected_symbol_indices = {18, 19};
        pair.artifacts.raw_iq = {
            {0.0F, 0.0F}, {1.0F, -1.0F}, {2.0F, -2.0F}, {3.0F, -3.0F},
            {4.0F, -4.0F}, {5.0F, -5.0F}, {6.0F, -6.0F}, {7.0F, -7.0F},
            {8.0F, -8.0F}, {9.0F, -9.0F},
        };
        pair.artifacts.tx_symbol_grid = {
            {1.0F, 0.0F}, {0.0F, 1.0F}, {-1.0F, 0.0F}, {0.0F, -1.0F},
            {0.0F, 1.0F}, {-1.0F, 0.0F}, {0.0F, -1.0F}, {1.0F, 0.0F},
        };
        if (!manager.submit(std::move(pair))) {
            throw std::runtime_error("paired sensing fixture submission failed");
        }

        // max_frames=1 is intentionally independent for the batch stream.
        const auto batch_index = manager.reserve_sensing_batch(0);
        CaptureRecord batch;
        fill_common(batch, batch_index.value());
        batch.kind = CaptureKind::SensingBatch;
        batch.sensing.symbol_count = 2;
        batch.sensing.symbol_stride = 3;
        batch.sensing.selected_symbol_indices = {18, 21};
        batch.sensing.selected_subcarrier_indices = {-2, -1, 0, 1};
        batch.sensing.mti_enabled = true;
        batch.sensing.calibration_applied = true;
        batch.sensing.calibration_file = "sensing_system_response_monostatic_ch2.bin";
        batch.sensing.calibration_sha256 =
            "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
        batch.channel_calibration_applied = true;
        batch.channel_stage =
            "post_channel_estimate_post_calibration_pre_mti";
        batch.artifacts.sensing_channel_pre_mti = {
            {1.0F, 0.0F}, {2.0F, 0.0F}, {3.0F, 0.0F}, {4.0F, 0.0F},
            {1.0F, 1.0F}, {2.0F, 1.0F}, {3.0F, 1.0F}, {4.0F, 1.0F},
        };
        batch.artifacts.sensing_channel_post_mti = {
            {0.75753534F, 0.0F}, {1.5150707F, 0.0F},
            {2.2726064F, 0.0F}, {3.0301414F, 0.0F},
            {0.54718876F, 0.75753534F}, {1.0943775F, 0.75753534F},
            {1.6415670F, 0.75753534F}, {2.1887550F, 0.75753534F},
        };
        fill_runtime_rd(batch);
        if (!manager.submit(std::move(batch))) {
            throw std::runtime_error("sensing batch fixture submission failed");
        }

        const auto bistatic_index = manager.reserve_sensing_batch(1);
        CaptureRecord bistatic;
        fill_common(bistatic, bistatic_index.value());
        bistatic.role = CaptureRole::UeBistatic;
        bistatic.logical_channel_id.reset();
        bistatic.kind = CaptureKind::SensingBatch;
        bistatic.sensing.mode = "bistatic";
        bistatic.sensing.range_reference_bin = 1;
        bistatic.sensing.range_reference = "los_tracking_excess_path";
        bistatic.sensing.symbol_count = 2;
        bistatic.sensing.symbol_stride = 3;
        bistatic.sensing.selected_symbol_indices = {18, 21};
        bistatic.sensing.selected_subcarrier_indices = {-2, -1, 0, 1};
        bistatic.sensing.mti_enabled = true;
        bistatic.artifacts.sensing_channel_pre_mti = {
            {1.0F, 0.0F}, {2.0F, 0.0F}, {3.0F, 0.0F}, {4.0F, 0.0F},
            {1.0F, 1.0F}, {2.0F, 1.0F}, {3.0F, 1.0F}, {4.0F, 1.0F},
        };
        bistatic.artifacts.sensing_channel_post_mti = {
            {0.75753534F, 0.0F}, {1.5150707F, 0.0F},
            {2.2726064F, 0.0F}, {3.0301414F, 0.0F},
            {0.54718876F, 0.75753534F}, {1.0943775F, 0.75753534F},
            {1.6415670F, 0.75753534F}, {2.1887550F, 0.75753534F},
        };
        fill_runtime_rd(bistatic);
        if (!manager.submit(std::move(bistatic))) {
            throw std::runtime_error("bistatic sensing fixture submission failed");
        }

        manager.stop();
        std::cout << manager.session_root().string() << '\n';
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "OfflineSensingRecorderFixture failed: "
                  << error.what() << '\n';
        return 1;
    }
}
