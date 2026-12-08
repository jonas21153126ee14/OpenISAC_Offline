#pragma once
#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace openisac::power_control {
enum class CommunicationCsiSource { UplinkReciprocity, DownlinkFeedback };
const char* to_string(CommunicationCsiSource source) noexcept;
CommunicationCsiSource communication_csi_source_from_string(const std::string& value);

struct CsiFeedbackConfig {
    CommunicationCsiSource source = CommunicationCsiSource::UplinkReciprocity;
    std::uint64_t interval_frames = 128;
    bool require_next_frame = false;
    bool use_transmitted_profile = false; // Short-profile mode uses the actual TX reference scale.
    std::uint64_t max_age_frames = 512;
    double max_age_ms = 2000.0;
    std::uint32_t group_size = 16; // minimum gain in each group, never an optimistic mean
};
struct CsiProbe {
    std::uint64_t token = 0;
    std::uint64_t plan_id = 0;
    std::uint64_t waveform_id = 0;
    std::uint32_t fft_size = 0;
    std::uint32_t group_size = 0;
};
struct DownlinkCsiFeedback {
    CsiProbe probe;
    std::uint64_t measurement_frame = 0; // UE-local; not a BS air-frame number
    std::uint64_t generation = 0;
    std::int64_t rx_time_ns = -1;
    double rx_gain_db = 0.0;
    double noise_power = 0.0; // pre-equalization FFT domain, same scale as |H|^2
    double ue_processing_ms = 0.0;
    std::vector<float> group_power_gains;
};
struct CsiTxReference {
    CsiProbe probe;
    std::uint64_t air_frame = 0;
    std::uint64_t actual_plan_id = 0;
    double reference_scale = 1.0; // includes the actual per-frame digital backoff
    double tx_gain_db = 0.0;
    double sent_steady_ms = 0.0;
};
double csi_steady_ms() noexcept;
void validate_csi_feedback_config(const CsiFeedbackConfig& config, std::size_t fft_size);
bool is_csi_probe(const std::uint8_t* data, std::size_t size) noexcept;
bool is_csi_feedback(const std::uint8_t* data, std::size_t size) noexcept;
std::vector<std::uint8_t> encode_csi_probe(const CsiProbe& probe);
CsiProbe decode_csi_probe(const std::uint8_t* data, std::size_t size);
std::vector<std::uint8_t> encode_csi_feedback(const DownlinkCsiFeedback& feedback);
DownlinkCsiFeedback decode_csi_feedback(const std::uint8_t* data, std::size_t size);
std::vector<float> conservative_csi_groups(const std::vector<double>& gains, std::size_t group_size);
// Validate identity, actual TX scale, age and gains before any solver call.
// Output is Es/N0 per unit allocation power at a conservative candidate TX scale.
std::vector<double> feedback_solver_gains(const DownlinkCsiFeedback& feedback,
    const CsiTxReference& reference, const CsiFeedbackConfig& config,
    std::uint64_t current_air_frame, std::uint64_t current_plan_id,
    double current_tx_gain_db, double now_steady_ms, double candidate_scale_floor);
} // namespace openisac::power_control
