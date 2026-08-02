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
    TxOnly,
    RxOnly,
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
    case CaptureProfile::TxOnly:
        return "tx_only";
    case CaptureProfile::RxOnly:
        return "rx_only";
    }
    return "metadata_only";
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
    if (value == "tx_only") return CaptureProfile::TxOnly;
    if (value == "rx_only") return CaptureProfile::RxOnly;
    throw std::invalid_argument("unknown offline recorder profile: " + value);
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
    std::uint64_t start_frame = 0;
    std::uint64_t max_frames = 0;
    std::uint64_t frame_stride = 1;
    DropPolicy drop_policy = DropPolicy::DropNewest;

    // Optional values distinguish a YAML override from profile defaults.
    std::optional<bool> save_raw_iq;
    std::optional<bool> save_grid;
    std::optional<bool> save_bits;
    std::optional<bool> save_channel;
    std::optional<bool> save_llr;
    std::optional<bool> save_rd;
    std::vector<std::filesystem::path> yaml_snapshots;

    bool wants_raw_iq() const noexcept {
        if (save_raw_iq.has_value()) return *save_raw_iq;
        return profile == CaptureProfile::CommunicationFull ||
               profile == CaptureProfile::SensingPaired ||
               profile == CaptureProfile::SensingFull ||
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
               profile == CaptureProfile::TxOnly ||
               profile == CaptureProfile::RxOnly;
    }

    bool wants_channel() const noexcept {
        if (save_channel.has_value()) return *save_channel;
        return profile == CaptureProfile::CommunicationMinimal ||
               profile == CaptureProfile::CommunicationFull ||
               profile == CaptureProfile::SensingPaired ||
               profile == CaptureProfile::SensingFull ||
               profile == CaptureProfile::RxOnly;
    }

    bool wants_llr() const noexcept {
        if (save_llr.has_value()) return *save_llr;
        return profile == CaptureProfile::CommunicationMinimal ||
               profile == CaptureProfile::CommunicationFull ||
               profile == CaptureProfile::RxOnly;
    }

    bool wants_rd() const noexcept {
        if (save_rd.has_value()) return *save_rd;
        return profile == CaptureProfile::SensingFull;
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
               profile == CaptureProfile::SensingFull;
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
    if (config.queue_capacity_frames < 1) {
        throw std::invalid_argument("offline_recorder.queue_capacity_frames must be >= 1");
    }
    if (config.frame_stride < 1) {
        throw std::invalid_argument("offline_recorder.frame_stride must be >= 1");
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
