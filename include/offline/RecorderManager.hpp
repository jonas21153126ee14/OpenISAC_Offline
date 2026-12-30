#pragma once

#include "offline/CaptureQueue.hpp"
#include "offline/RecorderConfig.hpp"
#include "offline/RecorderTypes.hpp"

#include <atomic>
#include <condition_variable>
#include <cstdint>
#include <filesystem>
#include <mutex>
#include <optional>
#include <string>
#include <thread>
#include <vector>

namespace openisac::offline {

enum class PayloadDirection {
    Any,
    Downlink,
    Uplink,
};

class RecorderManager final {
public:
    RecorderManager(RecorderConfig config, RecorderSessionInfo session_info);
    ~RecorderManager();

    void start();
    void stop() noexcept;

    bool enabled() const noexcept;
    bool accepting() const noexcept;
    bool armed() const noexcept;
    // Close admission only. Pending captures can still reach the writer.
    void finish_measurement() noexcept { finished_.store(true, std::memory_order_release); }
    bool measurement_finished() const noexcept { return finished_.load(std::memory_order_acquire); }

    // Arms a first_payload session. Calls are idempotent and safe from radio
    // worker threads. Immediate sessions are armed when start() returns.
    void notify_payload_activity(const char* detail = nullptr) noexcept;
    void notify_payload_activity(
        PayloadDirection direction,
        const char* detail = nullptr) noexcept;

    /**
     * Apply start/max/stride filters before expensive capture copies.
     *
     * The returned index is stable even if the later non-blocking submission
     * is dropped, so gaps remain observable.
     */
    std::optional<std::uint64_t> reserve(std::uint64_t source_frame_index) noexcept;
    // Uplink communication has a separate max_frames budget so continuously
    // running downlink hooks cannot consume every selection before UL starts.
    std::optional<std::uint64_t> reserve_uplink(
        std::uint64_t source_frame_index) noexcept;
    // Sensing pairs have their own max_frames budget when an ISAC profile also
    // enables communication hooks.
    std::optional<std::uint64_t> reserve_sensing_pair(
        std::uint64_t source_frame_index) noexcept;
    // Sensing batches have a separate max_frames budget from paired radio
    // frames so a long symbol-stride accumulation cannot be starved by the
    // earlier raw-pair records.
    std::optional<std::uint64_t> reserve_sensing_batch(
        std::uint64_t source_frame_index) noexcept;
    // UE pre-sync batches have their own immediate trigger and selection
    // budget; normal first_payload recording remains unchanged.
    std::optional<std::uint64_t> reserve_pre_sync(
        std::uint64_t source_batch_index) noexcept;
    std::optional<std::uint64_t> reserve_rx_stream() noexcept;

    bool submit(CaptureRecord&& record) noexcept;
    // Non-realtime shutdown path used to drain bounded in-memory diagnostic
    // captures without converting a temporary full queue into data loss.
    bool submit_wait(CaptureRecord&& record) noexcept;
    bool emit_event(RecorderEvent&& event) noexcept;

    const RecorderConfig& config() const noexcept;
    const std::filesystem::path& session_root() const noexcept;
    RecorderStats stats() const noexcept;
    std::uint64_t committed_count(CaptureRole role) const noexcept;
    static std::string file_sha256(const std::filesystem::path& path);
    static std::string bytes_sha256(
        const std::uint8_t* bytes,
        std::size_t size);

    RecorderManager(const RecorderManager&) = delete;
    RecorderManager& operator=(const RecorderManager&) = delete;

private:
    struct Snapshot {
        std::string name;
        std::vector<std::uint8_t> bytes;
        std::string sha256;
    };

    void writer_loop() noexcept;
    void write_session_start();
    void write_session_final(bool failed);
    void write_record(CaptureRecord& record);
    void write_event(const RecorderEvent& event);
    void note_queue_depth(std::uint64_t depth) noexcept;

    RecorderConfig config_;
    RecorderSessionInfo session_info_;
    std::filesystem::path session_root_;
    std::string created_utc_;
    std::vector<Snapshot> snapshots_;
    CaptureQueue<CaptureRecord> records_;
    CaptureQueue<RecorderEvent> events_;

    std::atomic<bool> started_{false};
    std::atomic<bool> accepting_{false};
    std::atomic<bool> stop_requested_{false};
    std::atomic<bool> writer_failed_{false};
    std::atomic<bool> finished_{false};
    std::atomic<bool> armed_{false};
    std::atomic<bool> downlink_armed_{false};
    std::atomic<bool> uplink_armed_{false};
    std::thread writer_thread_;
    std::condition_variable wake_;
    std::mutex wake_mutex_;

    std::atomic<std::uint64_t> frames_considered_{0};
    std::atomic<std::uint64_t> frames_selected_{0};
    std::atomic<std::uint64_t> primary_frames_selected_{0};
    std::atomic<std::uint64_t> uplink_frames_selected_{0};
    std::atomic<std::uint64_t> sensing_pairs_selected_{0};
    std::atomic<std::uint64_t> sensing_batches_selected_{0};
    std::atomic<std::uint64_t> pre_sync_batches_considered_{0};
    std::atomic<std::uint64_t> pre_sync_batches_selected_{0};
    std::atomic<std::uint64_t> next_local_capture_index_{0};
    std::atomic<std::uint64_t> next_uplink_local_capture_index_{0};
    std::atomic<std::uint64_t> next_sensing_local_capture_index_{0};
    std::atomic<std::uint64_t> next_pre_sync_local_capture_index_{0};
    std::atomic<std::uint64_t> next_rx_stream_index_{0};
    std::atomic<std::uint64_t> frames_accepted_{0};
    std::atomic<std::uint64_t> frames_committed_{0};
    std::atomic<std::uint64_t> bs_downlink_committed_{0};
    std::atomic<std::uint64_t> bs_monostatic_pairs_committed_{0};
    std::atomic<std::uint64_t> ue_downlink_committed_{0};
    std::atomic<std::uint64_t> frames_dropped_queue_full_{0};
    std::atomic<std::uint64_t> frames_rejected_filter_{0};
    std::atomic<std::uint64_t> writer_failures_{0};
    std::atomic<std::uint64_t> events_dropped_queue_full_{0};
    std::atomic<std::uint64_t> bytes_written_{0};
    std::atomic<std::uint64_t> max_queue_depth_{0};
    std::atomic<std::uint64_t> total_write_latency_ns_{0};
    std::atomic<std::uint64_t> maximum_write_latency_ns_{0};
    std::atomic<std::uint64_t> writer_sequence_{0};
};

std::int64_t recorder_host_time_ns() noexcept;

}  // namespace openisac::offline
