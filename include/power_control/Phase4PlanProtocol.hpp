#pragma once

#include "power_control/AllocationPlan.hpp"

#include <array>
#include <cstddef>
#include <cstdint>
#include <mutex>
#include <limits>
#include <optional>
#include <vector>

namespace openisac::power_control {

inline constexpr const char* kPowerControlPhase4Contract =
    "Power_Control_Phase4";

struct Phase4RuntimeConfig {
    bool enabled = false;
    std::uint64_t announcement_interval_frames = 32;
    std::size_t maximum_announcement_retries = 0;  // 0 = unlimited
    bool announcement_only = false; // Send plans without waiting for a UE ACK.
    bool fast_dynamic_control = false;
    std::size_t minimum_announcements = 3;
    std::uint64_t announcement_guard_frames = 64;
};

void require_valid_phase4_runtime_config(
    const Phase4RuntimeConfig& config);

enum class Phase4MessageType : std::uint8_t {
    PlanAnnouncement = 1,
    PlanAcknowledgement = 2,
    RecorderStatus = 3,
    StopRecording = 4,
};

struct Phase4RecorderStatus {
    enum class State : std::uint8_t { Waiting, Recording, Failed, Stopped };
    State state = State::Waiting;
    std::uint32_t committed_frames = 0;
    std::uint32_t target_frames = 0;
};

struct Phase4Message {
    Phase4MessageType type = Phase4MessageType::PlanAnnouncement;
    std::uint8_t plan_tag = 0;
    std::uint64_t plan_id = 0;
    std::uint64_t activation_frame = 0;
    std::optional<AllocationPlan> plan;
    std::optional<Phase4RecorderStatus> recorder_status;
};

std::size_t phase4_plan_announcement_size(std::size_t subcarriers, bool checksummed);

std::vector<std::uint8_t> make_phase4_plan_announcement(
    const AllocationPlan& plan,
    std::uint8_t plan_tag, bool checksummed = false);

std::vector<std::uint8_t> make_phase4_plan_acknowledgement(
    std::uint64_t plan_id,
    std::uint64_t activation_frame,
    std::uint8_t plan_tag);

std::vector<std::uint8_t> make_phase4_stop_recording(
    std::uint64_t plan_id, std::uint64_t activation_frame, std::uint8_t plan_tag);

std::vector<std::uint8_t> make_phase4_recorder_status(
    const Phase4Message& request, const Phase4RecorderStatus& status);

bool looks_like_phase4_message(
    const std::uint8_t* data,
    std::size_t size) noexcept;

Phase4Message parse_phase4_message(
    const std::uint8_t* data,
    std::size_t size,
    std::size_t expected_subcarriers, bool checksummed = false);

class Phase4BsPlanController {
public:
    explicit Phase4BsPlanController(Phase4RuntimeConfig config);

    bool stage_candidate(const AllocationPlan& plan,
        std::uint64_t valid_until_frame = std::numeric_limits<std::uint64_t>::max(),
        double valid_until_steady_ms = std::numeric_limits<double>::infinity());
    bool expire_candidate(std::uint64_t current_air_frame);
    void cancel_pending_candidate();
    bool reject_untransmitted_plan(std::uint64_t plan_id);
    bool stage_local_candidate(const AllocationPlan& plan);
    std::optional<std::vector<std::uint8_t>> announcement_if_due(
        std::uint64_t current_air_frame);
    bool accept_acknowledgement(
        const Phase4Message& acknowledgement);
    // Count complete transmitted frames, not merely enqueued announcements.
    void announcement_transmitted(std::uint64_t plan_id, std::uint64_t air_frame);
    std::optional<AllocationPlan> tx_plan(
        std::uint64_t current_air_frame);

    std::optional<AllocationPlan> pending_plan() const;
    std::optional<AllocationPlan> active_plan() const;
    std::size_t announcement_count() const;
    std::array<std::uint64_t, 3> retained_plan_ids() const;

private:
    Phase4RuntimeConfig config_;
    mutable std::mutex mutex_;
    std::optional<AllocationPlan> pending_plan_;
    std::optional<AllocationPlan> active_plan_;
    std::optional<AllocationPlan> previous_active_plan_;
    bool pending_acknowledged_ = false;
    std::uint64_t pending_valid_until_frame_ = std::numeric_limits<std::uint64_t>::max();
    double pending_valid_until_ms_ = std::numeric_limits<double>::infinity();
    std::optional<std::uint64_t> last_announcement_frame_;
    std::size_t announcement_count_ = 0;
    std::size_t transmitted_announcements_ = 0;
    std::optional<std::uint64_t> last_announcement_tx_frame_;
    std::optional<std::uint64_t> ready_after_frame_;
};

class Phase4UePlanController {
public:
    explicit Phase4UePlanController(std::size_t expected_subcarriers);

    std::vector<std::uint8_t> accept_announcement(
        const Phase4Message& announcement, bool acknowledge = true);
    std::optional<AllocationPlan> select_plan(
        std::uint8_t plan_tag,
        bool activate);
    std::optional<AllocationPlan> pending_plan() const;
    std::optional<AllocationPlan> active_plan() const;

private:
    std::size_t expected_subcarriers_ = 0;
    mutable std::mutex mutex_;
    std::optional<AllocationPlan> pending_plan_;
    std::optional<AllocationPlan> active_plan_;
    std::uint8_t pending_tag_ = 0;
    std::uint8_t active_tag_ = 0;
};

}  // namespace openisac::power_control
