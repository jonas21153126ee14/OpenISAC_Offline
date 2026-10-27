#include "offline/RecorderManager.hpp"
#include "SensingReceiver.hpp"

#include <fstream>
#include <iostream>
#include <iterator>

int main() {
    using namespace openisac::offline;
    try {
        RecorderConfig cfg;
        cfg.enable = true;
        cfg.output_dir = "sensing_receiver_test_data";
        cfg.dataset_id = "receiver_" + std::to_string(recorder_host_time_ns());
        cfg.node_id = "bs0";
        cfg.profile = CaptureProfile::SensingFull;
        RecorderManager recorder(cfg, {});
        recorder.start();
        std::uint64_t frame = 0;
        for (const auto* name : {"RF", "MF"}) {
            const auto mode = openisac::sensing::parse_receiver_mode(name);
            CaptureRecord record;
            const auto selected = recorder.reserve_sensing_batch(frame);
            if (!selected) throw std::runtime_error("recording selection failed");
            record.identity.local_capture_index = *selected;
            record.identity.air_frame_seq = frame++;
            record.role = CaptureRole::BsMonostaticRx;
            record.kind = CaptureKind::SensingBatch;
            record.logical_channel_id = 0;
            record.ofdm.fft_size = 8;
            record.ofdm.num_symbols = 1;
            record.sensing.mode = "monostatic";
            record.sensing.receiver = name;
            record.sensing.symbol_count = 1;
            record.sensing.range_fft_size = 8;
            record.sensing.doppler_fft_size = 1;
            record.sensing.tx_backoff_compensated = mode == openisac::sensing::ReceiverMode::ReciprocalFilter;
            record.artifacts.sensing_channel_pre_mti.assign(8,
                openisac::sensing::filter_sample({4, 2}, {2, 0}, mode));
            if (!recorder.submit_wait(std::move(record))) throw std::runtime_error("recording submission failed");
        }
        recorder.stop();
        if (recorder.stats().frames_committed != 2 || recorder.stats().writer_failures != 0)
            throw std::runtime_error("recording writer failed");
        unsigned found_rf = 0, found_mf = 0;
        for (const auto& file : std::filesystem::recursive_directory_iterator(recorder.session_root())) {
            if (file.path().filename() != "metadata.json") continue;
            std::ifstream input(file.path());
            const std::string text((std::istreambuf_iterator<char>(input)), {});
            if (text.find("\"receiver\": \"RF\"") != std::string::npos) {
                ++found_rf;
                if (text.find("\"tx_backoff_compensated\": true") == std::string::npos)
                    throw std::runtime_error("RF backoff metadata missing");
            }
            if (text.find("\"receiver\": \"MF\"") != std::string::npos) {
                ++found_mf;
                if (text.find("\"tx_backoff_compensated\": false") == std::string::npos)
                    throw std::runtime_error("MF backoff metadata incorrect");
            }
        }
        if (found_rf != 1 || found_mf != 1) throw std::runtime_error("receiver metadata lost");
        std::cout << "PASS: recorded RF/MF output artifacts and receiver metadata at " << recorder.session_root() << '\n';
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
