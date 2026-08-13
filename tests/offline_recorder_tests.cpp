#include "offline/CaptureQueue.hpp"
#include "offline/RecorderConfig.hpp"
#include "offline/RecorderManager.hpp"

#include <atomic>
#include <chrono>
#include <complex>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

namespace {

using openisac::offline::CaptureProfile;
using openisac::offline::CaptureQueue;
using openisac::offline::CaptureRecord;
using openisac::offline::CaptureRole;
using openisac::offline::DropPolicy;
using openisac::offline::PayloadDirection;
using openisac::offline::RecorderConfig;
using openisac::offline::RecorderManager;
using openisac::offline::RecorderSessionInfo;
using openisac::offline::StartTrigger;
using openisac::power_control::AllocationPlan;
using openisac::power_control::ConstellationId;
using openisac::power_control::SensingFilterMode;

class TemporaryDirectory final {
public:
    TemporaryDirectory() {
        const auto nonce = std::chrono::high_resolution_clock::now().time_since_epoch().count();
        path_ = std::filesystem::temp_directory_path() /
                ("openisac-offline-recorder-tests-" + std::to_string(nonce));
        if (!std::filesystem::create_directory(path_)) {
            throw std::runtime_error("failed to create test directory");
        }
    }

    ~TemporaryDirectory() {
        std::error_code error;
        std::filesystem::remove_all(path_, error);
    }

    const std::filesystem::path& path() const noexcept { return path_; }

private:
    std::filesystem::path path_;
};

class TestContext final {
public:
    void check(bool condition, const std::string& message) {
        ++checks_;
        if (!condition) {
            ++failures_;
            std::cerr << "FAIL: " << message << '\n';
        }
    }

    template <typename Callable>
    void expect_throw(Callable&& callable, const std::string& message) {
        ++checks_;
        try {
            callable();
            ++failures_;
            std::cerr << "FAIL: expected exception: " << message << '\n';
        } catch (const std::exception&) {
        }
    }

    int result() const {
        if (failures_ == 0) {
            std::cout << "OfflineRecorderTests: " << checks_ << " checks passed\n";
            return 0;
        }
        std::cerr << "OfflineRecorderTests: " << failures_ << " of " << checks_
                  << " checks failed\n";
        return 1;
    }

private:
    std::size_t checks_ = 0;
    std::size_t failures_ = 0;
};

std::string read_text(const std::filesystem::path& path) {
    std::ifstream in(path, std::ios::binary);
    if (!in.is_open()) throw std::runtime_error("failed to read " + path.string());
    return std::string(
        std::istreambuf_iterator<char>(in),
        std::istreambuf_iterator<char>());
}

void write_snapshot(const std::filesystem::path& path, const std::string& text) {
    std::ofstream out(path, std::ios::binary);
    out << text;
    if (!out) throw std::runtime_error("failed to write snapshot");
}

void test_config(TestContext& test) {
    RecorderConfig config;
    test.check(!config.enable, "recorder must be disabled by default");
    test.check(config.wants_raw_iq(), "communication_full defaults to raw IQ");
    test.check(config.wants_grid(), "communication_full defaults to grids");
    test.check(config.wants_bits(), "communication_full defaults to bits");
    test.check(config.wants_channel(), "communication_full defaults to channel");
    test.check(config.wants_llr(), "communication_full defaults to LLR");
    test.check(!config.wants_rd(), "communication_full does not default to RD");
    test.check(
        config.captures_communication(),
        "communication_full enables communication capture");
    test.check(config.captures_tx(), "communication_full enables TX hooks");
    test.check(config.captures_rx(), "communication_full enables RX hooks");
    test.check(
        !config.captures_sensing(),
        "communication_full excludes sensing capture");

    config.profile = CaptureProfile::IsacFull;
    test.check(config.captures_communication(), "isac_full enables communication hooks");
    test.check(config.captures_sensing(), "isac_full enables sensing hooks");
    test.check(config.wants_bits(), "isac_full saves communication truth");
    test.check(config.wants_rd(), "isac_full requests range-Doppler artifacts when available");

    config.profile = CaptureProfile::MetadataOnly;
    test.check(!config.wants_raw_iq(), "metadata_only excludes raw IQ");
    test.check(!config.wants_grid(), "metadata_only excludes grids");
    config.save_grid = true;
    test.check(config.wants_grid(), "explicit artifact flag overrides profile");
    config.profile = CaptureProfile::SensingPaired;
    test.check(
        !config.captures_communication(),
        "sensing profile excludes communication hooks");
    test.check(
        config.captures_sensing(),
        "sensing profile enables sensing hooks");
    config.profile = CaptureProfile::TxOnly;
    test.check(config.captures_tx(), "tx_only enables TX hooks");
    test.check(!config.captures_rx(), "tx_only disables RX hooks");
    config.profile = CaptureProfile::RxOnly;
    test.check(!config.captures_tx(), "rx_only disables TX hooks");
    test.check(config.captures_rx(), "rx_only enables RX hooks");

    test.check(
        openisac::offline::parse_capture_profile("tx_only") == CaptureProfile::TxOnly,
        "known profile parses");
    test.check(
        openisac::offline::parse_capture_profile("isac_full") == CaptureProfile::IsacFull,
        "combined ISAC profile parses");
    test.check(
        openisac::offline::parse_start_trigger("first_payload") ==
            StartTrigger::FirstPayload,
        "first-payload trigger parses");
    test.check(
        openisac::offline::parse_drop_policy("stop_recording") ==
            DropPolicy::StopRecording,
        "known drop policy parses");
    test.expect_throw(
        [] { (void)openisac::offline::parse_capture_profile("typo"); },
        "unknown profile must fail");
    test.expect_throw(
        [] { (void)openisac::offline::parse_drop_policy("block_producer"); },
        "unsupported blocking policy must fail");
    test.expect_throw(
        [] { (void)openisac::offline::parse_start_trigger("wall_clock_guess"); },
        "unknown start trigger must fail");

    config.enable = true;
    config.node_id = "bs0";
    config.queue_capacity_frames = 0;
    test.expect_throw(
        [&] { openisac::offline::validate_recorder_config(config); },
        "zero queue capacity must fail");
    config.queue_capacity_frames = 1;
    config.start_trigger = StartTrigger::FirstPayload;
    config.start_frame = 1;
    test.expect_throw(
        [&] { openisac::offline::validate_recorder_config(config); },
        "first-payload trigger rejects an absolute start frame");
    config.start_trigger = StartTrigger::Immediate;
    config.start_frame = 0;
    config.dataset_id = "../escape";
    test.expect_throw(
        [&] { openisac::offline::validate_recorder_config(config); },
        "unsafe dataset identifier must fail");
}

void test_queue(TestContext& test) {
    CaptureQueue<int> queue(2);
    test.check(queue.capacity() == 2, "queue reports exact requested capacity");
    test.check(queue.try_push(10), "first queue push succeeds");
    test.check(queue.try_push(20), "second queue push succeeds");
    test.check(!queue.try_push(30), "full queue rejects newest without blocking");
    test.check(queue.size() == 2, "full queue size is bounded");
    int value = 0;
    test.check(queue.try_pop(value) && value == 10, "queue preserves FIFO item 1");
    test.check(queue.try_pop(value) && value == 20, "queue preserves FIFO item 2");
    test.check(!queue.try_pop(value), "empty queue returns immediately");
}

CaptureRecord make_metadata_record(std::uint64_t local_capture_index) {
    CaptureRecord record;
    record.role = CaptureRole::BsDownlinkTx;
    record.identity.local_capture_index = local_capture_index;
    record.identity.air_frame_seq = 7;
    record.identity.frame_start_symbol_index = 70;
    record.identity.radio_time_ns = 1'000'000;
    record.identity.first_sample_index = 1000;
    record.identity.generation = 1;
    record.identity.host_time_ns = openisac::offline::recorder_host_time_ns();
    record.ofdm.fft_size = 4;
    record.ofdm.cp_length = 1;
    record.ofdm.num_symbols = 2;
    record.ofdm.sync_pos = 0;
    record.ofdm.sample_rate_hz = 1.0e6;
    record.ofdm.bandwidth_hz = 1.0e6;
    record.rf.center_frequency_hz = 2.4e9;
    record.rf.duplex_mode = "tdd";
    return record;
}

AllocationPlan make_power_control_plan() {
    AllocationPlan plan;
    plan.plan_id = 7;
    plan.activation_frame = 7;
    plan.sensing_mode = SensingFilterMode::MatchedFilter;
    plan.constellation_ids = {
        ConstellationId::Qam256,
        ConstellationId::Qam64,
        ConstellationId::Apsk32,
        ConstellationId::Qam256,
    };
    plan.power_linear = {4.0, 6.0, 8.0, 6.0};
    plan.average_power = 6.0;
    plan.peak_power = 10.0;
    plan.minimum_average_rate = 6.0;
    plan.ber_threshold = 1.0e-4;
    plan.coherent_symbols = 16;
    return plan;
}

void test_manager_lifecycle(TestContext& test, const std::filesystem::path& root) {
    const auto bs_yaml = root / "BS.yaml";
    const auto ue_yaml = root / "UE.yaml";
    write_snapshot(bs_yaml, "offline_recorder:\n  enable: true\n");
    write_snapshot(ue_yaml, "offline_recorder:\n  enable: true\n");

    RecorderConfig config;
    config.enable = true;
    config.output_dir = root;
    config.dataset_id = "unit_dataset";
    config.node_id = "bs0";
    config.profile = CaptureProfile::MetadataOnly;
    config.queue_capacity_frames = 2;
    config.start_frame = 2;
    config.frame_stride = 2;
    config.max_frames = 1;
    config.yaml_snapshots = {bs_yaml, ue_yaml};

    RecorderSessionInfo info;
    info.application = "BS";
    info.radio_backend = "sim";
    info.sample_rate_hz = 1.0e6;

    RecorderManager manager(config, info);
    manager.start();
    test.check(manager.accepting(), "started recorder accepts frames");
    test.check(!manager.reserve(1).has_value(), "start_frame filters earlier source frame");
    const auto local = manager.reserve(2);
    test.check(local.has_value() && *local == 0, "first selected frame gets local index zero");
    test.check(!manager.reserve(4).has_value(), "max_frames filters later eligible frame");
    auto recorded = make_metadata_record(*local);
    recorded.power_control_plan = make_power_control_plan();
    openisac::offline::PowerControlCandidateMetadata candidate;
    candidate.plan = make_power_control_plan();
    candidate.plan.plan_id = 3001;
    candidate.plan.activation_frame = 39;
    candidate.source_air_frame = 7;
    candidate.csi_observations = 8;
    candidate.csi_raw_mean_gain = 0.5;
    candidate.csi_normalized_mean_gain = 1.0;
    candidate.matched_filter_metric = 10.0;
    candidate.reciprocal_filter_metric = 20.0;
    recorded.power_control_candidate = std::move(candidate);
    test.check(manager.submit(std::move(recorded)), "selected frame submits");
    manager.stop();
    manager.stop();

    const auto session = root / "unit_dataset";
    test.check(
        std::filesystem::is_regular_file(session / "dataset.json"),
        "session manifest exists");
    test.check(
        std::filesystem::is_regular_file(session / "recorder_stats.json"),
        "final statistics exist");
    test.check(
        std::filesystem::is_regular_file(session / "index.jsonl"),
        "index stream exists");
    test.check(
        std::filesystem::is_regular_file(session / "events.jsonl"),
        "event stream exists");
    test.check(
        std::filesystem::is_regular_file(
            session /
            "nodes/bs0/roles/bs_downlink_tx/frames/frame000000000/metadata.json"),
        "frame transaction committed");
    const auto frame_path = session /
        "nodes/bs0/roles/bs_downlink_tx/frames/frame000000000";
    test.check(
        std::filesystem::is_regular_file(session / "configs/BS.yaml") &&
            std::filesystem::is_regular_file(session / "configs/UE.yaml"),
        "session stores each config snapshot once");
    test.check(
        !std::filesystem::exists(frame_path / "config"),
        "frame does not duplicate config snapshots");
    test.check(
        read_text(frame_path / "metadata.json").find(
            "../../../../../../configs/BS.yaml") != std::string::npos,
        "frame metadata references the session-level config snapshot");
    const auto metadata_text = read_text(frame_path / "metadata.json");
    test.check(
        metadata_text.find("\"contract\": \"Power_Control_Phase0\"") !=
            std::string::npos,
        "frame metadata records the Power_Control_Phase0 contract");
    test.check(
        metadata_text.find("\"constellation_names\": [\"256QAM\"") !=
            std::string::npos,
        "frame metadata records 256QAM allocation");
    test.check(
        metadata_text.find("\"phase_contract\": \"Power_Control_Phase3\"") !=
            std::string::npos,
        "frame metadata records the Phase3 candidate contract");
    test.check(
        metadata_text.find("\"status\": \"candidate_not_applied\"") !=
            std::string::npos,
        "frame metadata keeps the Phase3 candidate diagnostic-only");
    test.check(
        read_text(session / "dataset.json").find("\"status\": \"complete\"") !=
            std::string::npos,
        "clean stop marks session complete");
    test.check(
        read_text(session / "recorder_stats.json").find("\"frames_committed\": 1") !=
            std::string::npos,
        "statistics report committed frame");

    RecorderManager collision(config, info);
    test.expect_throw([&] { collision.start(); }, "existing session must not be overwritten");

    config.dataset_id = "abandoned_selection";
    config.start_frame = 0;
    config.frame_stride = 1;
    RecorderManager abandoned(config, info);
    abandoned.start();
    test.check(
        abandoned.reserve(0).has_value(),
        "abandoned-selection fixture reserves one frame");
    abandoned.stop();
    test.check(
        read_text(root / "abandoned_selection/dataset.json").find(
            "\"status\": \"complete_with_drops\"") != std::string::npos,
        "selected but unsubmitted frame marks session complete_with_drops");
    test.check(
        read_text(root / "abandoned_selection/recorder_stats.json").find(
            "\"frames_not_submitted\": 1") != std::string::npos,
        "statistics expose selected frames that never reached the writer");

    config.dataset_id = "direction_budgets";
    config.max_frames = 1;
    RecorderManager directions(config, info);
    directions.start();
    const auto downlink = directions.reserve(0);
    const auto uplink = directions.reserve_uplink(0);
    test.check(
        downlink.has_value() && uplink.has_value() &&
        *downlink == 0 && *uplink == 0,
        "downlink and uplink have independent selection budgets");
    test.check(
        !directions.reserve(1).has_value() &&
        !directions.reserve_uplink(1).has_value(),
        "each direction independently enforces max_frames");
    auto downlink_record = make_metadata_record(*downlink);
    auto uplink_record = make_metadata_record(*uplink);
    uplink_record.role = CaptureRole::BsUplinkRx;
    test.check(
        directions.submit(std::move(downlink_record)) &&
        directions.submit(std::move(uplink_record)),
        "both direction selections submit");
    directions.stop();
    test.check(
        read_text(root / "direction_budgets/recorder_stats.json").find(
            "\"frames_committed\": 2") != std::string::npos,
        "independent direction budgets commit both records");

    config.dataset_id = "payload_trigger";
    config.start_trigger = StartTrigger::FirstPayload;
    config.start_frame = 0;
    config.max_frames = 1;
    config.queue_capacity_frames = 4;
    RecorderManager triggered(config, info);
    triggered.start();
    test.check(!triggered.armed(), "first-payload session starts armed=false");
    test.check(
        !triggered.reserve(99).has_value() &&
        !triggered.reserve_sensing_pair(99).has_value(),
        "pre-trigger communication and sensing do not consume selection budgets");
    triggered.notify_payload_activity("unit-test payload");
    triggered.notify_payload_activity("duplicate notification is harmless");
    test.check(triggered.armed(), "payload activity arms the whole recorder");
    const auto triggered_downlink = triggered.reserve(100);
    const auto triggered_sensing = triggered.reserve_sensing_pair(100);
    const auto triggered_batch = triggered.reserve_sensing_batch(100);
    test.check(
        triggered_downlink.has_value() && triggered_sensing.has_value() &&
        triggered_batch.has_value(),
        "communication, sensing pair, and sensing batch have independent budgets");
    auto triggered_downlink_record = make_metadata_record(*triggered_downlink);
    auto triggered_sensing_record = make_metadata_record(*triggered_sensing);
    triggered_sensing_record.role = CaptureRole::BsMonostaticRx;
    triggered_sensing_record.logical_channel_id = 0;
    auto triggered_batch_record = make_metadata_record(*triggered_batch);
    triggered_batch_record.role = CaptureRole::BsMonostaticRx;
    triggered_batch_record.logical_channel_id = 0;
    test.check(
        triggered.submit(std::move(triggered_downlink_record)) &&
        triggered.submit(std::move(triggered_sensing_record)) &&
        triggered.submit(std::move(triggered_batch_record)),
        "armed combined streams submit successfully");
    triggered.stop();
    const std::string triggered_stats =
        read_text(root / "payload_trigger/recorder_stats.json");
    test.check(
        triggered_stats.find("\"frames_committed\": 3") != std::string::npos,
        "combined stream budgets commit all three records");
    test.check(
        read_text(root / "payload_trigger/events.jsonl").find(
            "\"event\": \"recording_armed_communication\"") != std::string::npos,
        "arming transition is persisted as an event");

    config.dataset_id = "directional_payload_trigger";
    config.max_frames = 1;
    RecorderManager directional(config, info);
    directional.start();
    directional.notify_payload_activity(
        PayloadDirection::Downlink, "unit-test downlink payload");
    const auto directional_downlink = directional.reserve(200);
    test.check(
        directional_downlink.has_value(),
        "downlink payload independently arms downlink recording");
    test.check(
        !directional.reserve_uplink(200).has_value(),
        "downlink payload does not consume or arm the uplink budget");
    directional.notify_payload_activity(
        PayloadDirection::Uplink, "unit-test uplink payload");
    const auto directional_uplink = directional.reserve_uplink(201);
    test.check(
        directional_uplink.has_value(),
        "uplink payload independently arms uplink recording");
    auto directional_downlink_record = make_metadata_record(*directional_downlink);
    auto directional_uplink_record = make_metadata_record(*directional_uplink);
    directional_uplink_record.role = CaptureRole::BsUplinkRx;
    test.check(
        directional.submit(std::move(directional_downlink_record)) &&
        directional.submit(std::move(directional_uplink_record)),
        "directionally armed downlink and uplink captures both commit");
    directional.stop();
    const std::string directional_events =
        read_text(root / "directional_payload_trigger/events.jsonl");
    test.check(
        directional_events.find("recording_armed_downlink") != std::string::npos &&
        directional_events.find("recording_armed_uplink") != std::string::npos,
        "direction-specific arming events are persisted");

    config.dataset_id = "concurrent_producers";
    config.start_trigger = StartTrigger::Immediate;
    config.max_frames = 0;
    config.queue_capacity_frames = 512;
    RecorderManager concurrent(config, info);
    concurrent.start();
    constexpr std::size_t producer_count = 4;
    constexpr std::size_t records_per_producer = 40;
    std::atomic<std::size_t> ready_producers{0};
    std::atomic<bool> release_producers{false};
    std::atomic<bool> all_submitted{true};
    std::vector<std::thread> producers;
    producers.reserve(producer_count);
    for (std::size_t producer = 0; producer < producer_count; ++producer) {
        producers.emplace_back([&, producer] {
            ready_producers.fetch_add(1, std::memory_order_release);
            while (!release_producers.load(std::memory_order_acquire)) {
                std::this_thread::yield();
            }
            for (std::size_t item = 0; item < records_per_producer; ++item) {
                const std::uint64_t index =
                    static_cast<std::uint64_t>(producer * records_per_producer + item);
                auto record = make_metadata_record(index);
                record.role = CaptureRole::BsMonostaticRx;
                record.logical_channel_id = static_cast<std::uint32_t>(producer);
                if (!concurrent.submit(std::move(record))) {
                    all_submitted.store(false, std::memory_order_relaxed);
                }
            }
        });
    }
    while (ready_producers.load(std::memory_order_acquire) != producer_count) {
        std::this_thread::yield();
    }
    release_producers.store(true, std::memory_order_release);
    for (auto& producer : producers) producer.join();
    concurrent.stop();
    test.check(
        all_submitted.load(std::memory_order_relaxed),
        "simultaneous sensing producers do not cause false queue drops");
    const std::string concurrent_stats =
        read_text(root / "concurrent_producers/recorder_stats.json");
    test.check(
        concurrent_stats.find("\"frames_committed\": 160") != std::string::npos &&
            concurrent_stats.find("\"frames_dropped_queue_full\": 0") != std::string::npos,
        "concurrent producer fixture commits every record without contention loss");
}

}  // namespace

int main() {
    try {
        TemporaryDirectory temporary;
        TestContext test;
        test_config(test);
        test_queue(test);
        test_manager_lifecycle(test, temporary.path());
        return test.result();
    } catch (const std::exception& error) {
        std::cerr << "OfflineRecorderTests fatal error: " << error.what() << '\n';
        return 2;
    }
}
