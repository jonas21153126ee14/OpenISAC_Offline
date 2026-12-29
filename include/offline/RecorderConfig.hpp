#pragma once

#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <optional>
#include <stdexcept>
#include <string>
#include <vector>

namespace openisac::offline {

enum class CaptureProfile {
    MetadataOnly,
    CommunicationMinimal,
    CommunicationFull,
    SensingPaired,
    SensingFull,
    IsacFull,
    TxOnly,
    RxOnly,
};

enum class StartTrigger {
    Immediate,
    FirstPayload,
};

enum class DropPolicy {
    DropNewest,
    StopRecording,
};

inline const char* to_string(CaptureProfile profile) noexcept {
    switch (profile) {
    case CaptureProfile::MetadataOnly:
        return "metadata_only";
    case CaptureProfile::CommunicationMinimal:
        return "communication_minimal";
    case CaptureProfile::CommunicationFull:
        return "communication_full";
    case CaptureProfile::SensingPaired:
        return "sensing_paired";
    case CaptureProfile::SensingFull:
        return "sensing_full";
    case CaptureProfile::IsacFull:
        return "isac_full";
    case CaptureProfile::TxOnly:
        return "tx_only";
    case CaptureProfile::RxOnly:
        return "rx_only";
    }
    return "metadata_only";
}

inline const char* to_string(StartTrigger trigger) noexcept {
    switch (trigger) {
    case StartTrigger::Immediate:
        return "immediate";
    case StartTrigger::FirstPayload:
        return "first_payload";
    }
    return "immediate";
}

inline const char* to_string(DropPolicy policy) noexcept {
    switch (policy) {
    case DropPolicy::DropNewest:
        return "drop_newest";
    case DropPolicy::StopRecording:
        return "stop_recording";
    }
    return "drop_newest";
}

inline CaptureProfile parse_capture_profile(const std::string& value) {
    if (value == "metadata_only") return CaptureProfile::MetadataOnly;
    if (value == "communication_minimal") return CaptureProfile::CommunicationMinimal;
    if (value == "communication_full") return CaptureProfile::CommunicationFull;
    if (value == "sensing_paired") return CaptureProfile::SensingPaired;
    if (value == "sensing_full") return CaptureProfile::SensingFull;
    if (value == "isac_full") return CaptureProfile::IsacFull;
    if (value == "tx_only") return CaptureProfile::TxOnly;
    if (value == "rx_only") return CaptureProfile::RxOnly;
    throw std::invalid_argument("unknown offline recorder profile: " + value);
}

inline StartTrigger parse_start_trigger(const std::string& value) {
    if (value == "immediate") return StartTrigger::Immediate;
    if (value == "first_payload") return StartTrigger::FirstPayload;
    throw std::invalid_argument("unknown offline recorder start trigger: " + value);
}

inline DropPolicy parse_drop_policy(const std::string& value) {
    if (value == "drop_newest") return DropPolicy::DropNewest;
    if (value == "stop_recording") return DropPolicy::StopRecording;
    throw std::invalid_argument("unknown offline recorder drop policy: " + value);
}

struct RecorderConfig {
    bool enable = false;
    std::filesystem::path output_dir{"capture"};
    std::string dataset_id{"openisac_capture"};
    std::string node_id;
    CaptureProfile profile = CaptureProfile::CommunicationFull;
    std::size_t queue_capacity_frames = 8;
    StartTrigger start_trigger = StartTrigger::Immediate;
    bool trigger_from_downlink_only = false;
    std::uint64_t start_frame = 0;
    std::uint64_t max_frames = 0;
    std::uint64_t frame_stride = 1;
    DropPolicy drop_policy = DropPolicy::DropNewest;

    // UE synchronization-search capture is intentionally independent of the
    // normal communication trigger/budget.  A first_payload session cannot
    // arm before synchronization, so enabling this hook always captures from
    // UE startup while the ordinary roles retain their configured trigger.
    bool capture_pre_sync_raw_iq = false;
    std::uint64_t pre_sync_start_batch = 0;
    std::uint64_t pre_sync_max_batches = 16;
    std::uint64_t pre_sync_batch_stride = 1;
    bool pre_sync_stop_after_normal = true;

    // Independent, bounded tap directly after the radio backend and before
    // synchronization/NCO/resampling. Starts with the first received samples.
    bool capture_rx_stream_raw_iq = false;
    std::uint64_t rx_stream_max_batches = 2048;

    // Optional values distinguish a YAML override from profile defaults.
    std::optional<bool> save_raw_iq;
    std::optional<bool> save_grid;
    std::optional<bool> save_bits;
    bool link_identical_mti = false; // read-only datasets on hard-link capable filesystems
    std::optional<bool> save_channel;
    std::optional<bool> save_llr;
    std::optional<bool> save_rd;
    std::vector<std::filesystem::path> yaml_snapshots;

    bool wants_raw_iq() const noexcept {
        if (save_raw_iq.has_value()) return *save_raw_iq;
        return profile == CaptureProfile::CommunicationFull ||
               profile == CaptureProfile::SensingPaired ||
               profile == CaptureProfile::SensingFull ||
               profile == CaptureProfile::IsacFull ||
               profile == CaptureProfile::TxOnly ||
               profile == CaptureProfile::RxOnly;
    }

    bool wants_grid() const noexcept {
        if (save_grid.has_value()) return *save_grid;
        return profile != CaptureProfile::MetadataOnly;
    }

    bool wants_bits() const noexcept {
        if (save_bits.has_value()) return *save_bits;
        return profile == CaptureProfile::CommunicationMinimal ||
               profile == CaptureProfile::CommunicationFull ||
               profile == CaptureProfile::IsacFull ||
               profile == CaptureProfile::TxOnly ||
               profile == CaptureProfile::RxOnly;
    }

    bool wants_channel() const noexcept {
        if (save_channel.has_value()) return *save_channel;
        return profile == CaptureProfile::CommunicationMinimal ||
               profile == CaptureProfile::CommunicationFull ||
               profile == CaptureProfile::SensingPaired ||
               profile == CaptureProfile::SensingFull ||
               profile == CaptureProfile::IsacFull ||
               profile == CaptureProfile::RxOnly;
    }

    bool wants_llr() const noexcept {
        if (save_llr.has_value()) return *save_llr;
        return profile == CaptureProfile::CommunicationMinimal ||
               profile == CaptureProfile::CommunicationFull ||
               profile == CaptureProfile::IsacFull ||
               profile == CaptureProfile::RxOnly;
    }

    bool wants_rd() const noexcept {
        if (save_rd.has_value()) return *save_rd;
        return profile == CaptureProfile::SensingFull ||
               profile == CaptureProfile::IsacFull;
    }

    bool captures_communication() const noexcept {
        return profile != CaptureProfile::SensingPaired &&
               profile != CaptureProfile::SensingFull;
    }

    bool captures_tx() const noexcept {
        return captures_communication() && profile != CaptureProfile::RxOnly;
    }

    bool captures_rx() const noexcept {
        return captures_communication() && profile != CaptureProfile::TxOnly;
    }

    bool captures_sensing() const noexcept {
        return profile == CaptureProfile::SensingPaired ||
               profile == CaptureProfile::SensingFull ||
               profile == CaptureProfile::IsacFull;
    }
};

inline bool recorder_identifier_is_safe(const std::string& value) noexcept {
    if (value.empty() || value == "." || value == "..") return false;
    for (const unsigned char ch : value) {
        const bool valid =
            (ch >= 'a' && ch <= 'z') ||
            (ch >= 'A' && ch <= 'Z') ||
            (ch >= '0' && ch <= '9') ||
            ch == '_' || ch == '-';
        if (!valid) return false;
    }
    return true;
}

inline void validate_recorder_config(const RecorderConfig& config) {
    if (config.capture_rx_stream_raw_iq && config.rx_stream_max_batches == 0) {
        throw std::invalid_argument("offline_recorder.rx_stream_max_batches must be >= 1");
    }
    if (config.queue_capacity_frames < 1) {
        throw std::invalid_argument("offline_recorder.queue_capacity_frames must be >= 1");
    }
    if (config.frame_stride < 1) {
        throw std::invalid_argument("offline_recorder.frame_stride must be >= 1");
    }
    if (config.pre_sync_batch_stride < 1) {
        throw std::invalid_argument(
            "offline_recorder.pre_sync_batch_stride must be >= 1");
    }
    if (config.capture_pre_sync_raw_iq && config.pre_sync_max_batches < 1) {
        throw std::invalid_argument(
            "offline_recorder.pre_sync_max_batches must be >= 1 when "
            "capture_pre_sync_raw_iq is enabled");
    }
    if (config.start_trigger == StartTrigger::FirstPayload &&
        config.start_frame != 0) {
        throw std::invalid_argument(
            "offline_recorder.start_frame must be 0 when start_trigger is first_payload");
    }
    if (config.output_dir.empty()) {
        throw std::invalid_argument("offline_recorder.output_dir must not be empty");
    }
    if (!recorder_identifier_is_safe(config.dataset_id)) {
        throw std::invalid_argument(
            "offline_recorder.dataset_id must contain only letters, digits, '_' or '-'");
    }
    if (config.enable && !recorder_identifier_is_safe(config.node_id)) {
        throw std::invalid_argument(
            "offline_recorder.node_id must contain only letters, digits, '_' or '-'");
    }
}

}  // namespace openisac::offline
