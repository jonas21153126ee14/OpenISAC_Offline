#include "power_control/Phase4PlanProtocol.hpp"
#include "PilotFrameIdentity.hpp"
#include "power_control/CsiFeedback.hpp"

#include "power_control/Phase1Modem.hpp"

#include <cmath>
#include <cstring>
#include <limits>
#include <stdexcept>

namespace openisac::power_control {
namespace {

constexpr std::uint8_t kMagic[4] = {'P', 'C', 'P', '4'};
constexpr std::uint8_t kVersion = 1;
constexpr std::size_t kCommonHeaderSize = 24;
constexpr std::size_t kPlanHeaderSize = 68;
constexpr std::size_t kEntrySize = 5;

void append_u32(std::vector<std::uint8_t>& bytes, std::uint32_t value) {
    for (int shift = 0; shift < 32; shift += 8) {
        bytes.push_back(static_cast<std::uint8_t>(value >> shift));
    }
}

void append_u64(std::vector<std::uint8_t>& bytes, std::uint64_t value) {
    for (int shift = 0; shift < 64; shift += 8) {
        bytes.push_back(static_cast<std::uint8_t>(value >> shift));
    }
}

void append_float(std::vector<std::uint8_t>& bytes, float value) {
    std::uint32_t bits = 0;
    std::memcpy(&bits, &value, sizeof(bits));
    append_u32(bytes, bits);
}

void append_double(std::vector<std::uint8_t>& bytes, double value) {
    std::uint64_t bits = 0;
    std::memcpy(&bits, &value, sizeof(bits));
    append_u64(bytes, bits);
}

std::uint32_t read_u32(const std::uint8_t*& cursor) {
    std::uint32_t value = 0;
    for (int shift = 0; shift < 32; shift += 8) {
        value |= static_cast<std::uint32_t>(*cursor++) << shift;
    }
    return value;
}

std::uint64_t read_u64(const std::uint8_t*& cursor) {
    std::uint64_t value = 0;
    for (int shift = 0; shift < 64; shift += 8) {
        value |= static_cast<std::uint64_t>(*cursor++) << shift;
    }
    return value;
}

float read_float(const std::uint8_t*& cursor) {
    const std::uint32_t bits = read_u32(cursor);
    float value = 0.0F;
    std::memcpy(&value, &bits, sizeof(value));
    return value;
}

double read_double(const std::uint8_t*& cursor) {
    const std::uint64_t bits = read_u64(cursor);
    double value = 0.0;
    std::memcpy(&value, &bits, sizeof(value));
    return value;
}

void append_common(
    std::vector<std::uint8_t>& bytes,
    Phase4MessageType type,
    std::uint8_t plan_tag,
    std::uint64_t plan_id,
    std::uint64_t activation_frame)
{
    bytes.insert(bytes.end(), std::begin(kMagic), std::end(kMagic));
    bytes.push_back(kVersion);
    bytes.push_back(static_cast<std::uint8_t>(type));
    bytes.push_back(plan_tag);
    bytes.push_back(0);
    append_u64(bytes, plan_id);
    append_u64(bytes, activation_frame);
}

}  // namespace

void require_valid_phase4_runtime_config(
    const Phase4RuntimeConfig& config)
{
    if (config.announcement_interval_frames == 0) {
        throw std::invalid_argument(
            "Power_Control_Phase4 announcement interval must be positive");
    }
    if (config.announcement_only && (config.minimum_announcements == 0 ||
        config.announcement_guard_frames == 0 || config.maximum_announcement_retries != 0)) {
        throw std::invalid_argument("Announcement-only mode requires positive repeats/guard and unlimited retries");
    }
}

std::size_t phase4_plan_announcement_size(std::size_t subcarriers, bool checksummed) {
    return kPlanHeaderSize + kEntrySize * subcarriers + (checksummed ? sizeof(std::uint32_t) : 0);
}

std::vector<std::uint8_t> make_phase4_plan_announcement(
    const AllocationPlan& plan,
    std::uint8_t plan_tag, bool checksummed)
{
    require_valid_allocation_plan(plan);
    if (plan.constellation_ids.size() >
        std::numeric_limits<std::uint32_t>::max()) {
        throw std::length_error("Power_Control_Phase4 plan is too large");
    }
    std::vector<std::uint8_t> bytes;
    bytes.reserve(phase4_plan_announcement_size(plan.constellation_ids.size(), checksummed));
    append_common(
        bytes,
        Phase4MessageType::PlanAnnouncement,
        plan_tag,
        plan.plan_id,
        plan.activation_frame);
    bytes.push_back(static_cast<std::uint8_t>(plan.sensing_mode));
    bytes.push_back(0);
    bytes.push_back(0);
    bytes.push_back(0);
    append_u32(bytes, plan.coherent_symbols);
    append_u32(
        bytes, static_cast<std::uint32_t>(plan.constellation_ids.size()));
    append_double(bytes, plan.average_power);
    append_double(bytes, plan.peak_power);
    append_double(bytes, plan.minimum_average_rate);
    append_double(bytes, plan.ber_threshold);
    for (std::size_t index = 0;
         index < plan.constellation_ids.size();
         ++index) {
        bytes.push_back(static_cast<std::uint8_t>(
            plan.constellation_ids[index]));
        append_float(bytes, static_cast<float>(plan.power_linear[index]));
    }
    if (checksummed)
        append_u32(bytes, openisac::pilot_identity::crc32(bytes.data(), bytes.size()));
    return bytes;
}

std::vector<std::uint8_t> make_phase4_plan_acknowledgement(
    std::uint64_t plan_id,
    std::uint64_t activation_frame,
    std::uint8_t plan_tag)
{
    std::vector<std::uint8_t> bytes;
    bytes.reserve(kCommonHeaderSize);
    append_common(
        bytes,
        Phase4MessageType::PlanAcknowledgement,
        plan_tag,
        plan_id,
        activation_frame);
    return bytes;
}

std::vector<std::uint8_t> make_phase4_stop_recording(
    std::uint64_t plan_id, std::uint64_t activation_frame, std::uint8_t plan_tag)
{
    std::vector<std::uint8_t> bytes;
    append_common(bytes, Phase4MessageType::StopRecording, plan_tag, plan_id, activation_frame);
    return bytes;
}

bool looks_like_phase4_message(
    const std::uint8_t* data,
    std::size_t size) noexcept
{
    return data != nullptr && size >= sizeof(kMagic) &&
        std::memcmp(data, kMagic, sizeof(kMagic)) == 0;
}

std::vector<std::uint8_t> make_phase4_recorder_status(
    const Phase4Message& request, const Phase4RecorderStatus& status)
{
    std::vector<std::uint8_t> bytes;
    bytes.reserve(kCommonHeaderSize + 9);
    append_common(bytes, Phase4MessageType::RecorderStatus, request.plan_tag,
                  request.plan_id, request.activation_frame);
    bytes.push_back(static_cast<std::uint8_t>(status.state));
    append_u32(bytes, status.committed_frames);
    append_u32(bytes, status.target_frames);
    return bytes;
}

Phase4Message parse_phase4_message(
    const std::uint8_t* data,
    std::size_t size,
    std::size_t expected_subcarriers, bool checksummed)
{
    if (checksummed) {
        if (size != phase4_plan_announcement_size(expected_subcarriers, true))
            throw std::invalid_argument("Invalid checksummed plan length");
        size -= sizeof(std::uint32_t);
        const auto* checksum = data + size;
        if (read_u32(checksum) != openisac::pilot_identity::crc32(data, size))
            throw std::invalid_argument("Invalid plan checksum");
    }
    if (!looks_like_phase4_message(data, size) || size < kCommonHeaderSize) {
        throw std::invalid_argument(
            "Power_Control_Phase4 message header is invalid");
    }
    const std::uint8_t* cursor = data + sizeof(kMagic);
    if (*cursor++ != kVersion) {
        throw std::invalid_argument(
            "Power_Control_Phase4 message version is unsupported");
    }
    const auto type = static_cast<Phase4MessageType>(*cursor++);
    if (type != Phase4MessageType::PlanAnnouncement &&
        type != Phase4MessageType::PlanAcknowledgement &&
        type != Phase4MessageType::StopRecording &&
        type != Phase4MessageType::RecorderStatus) {
        throw std::invalid_argument(
            "Power_Control_Phase4 message type is invalid");
    }
    Phase4Message message;
    message.type = type;
    message.plan_tag = *cursor++;
    if (*cursor++ != 0) {
        throw std::invalid_argument(
            "Power_Control_Phase4 reserved byte is non-zero");
    }
    message.plan_id = read_u64(cursor);
    message.activation_frame = read_u64(cursor);
    if (type == Phase4MessageType::RecorderStatus) {
        if (size != kCommonHeaderSize + 9) {
            throw std::invalid_argument("Power_Control_Phase4 recorder status length is invalid");
        }
        Phase4RecorderStatus status;
        status.state = static_cast<Phase4RecorderStatus::State>(*cursor++);
        status.committed_frames = read_u32(cursor);
        status.target_frames = read_u32(cursor);
        if (status.state > Phase4RecorderStatus::State::Stopped ||
            status.target_frames > static_cast<std::uint32_t>(std::numeric_limits<std::int32_t>::max()) ||
            status.committed_frames > static_cast<std::uint32_t>(std::numeric_limits<std::int32_t>::max()) ||
            (status.target_frames != 0 && status.committed_frames > status.target_frames) ||
            (status.state == Phase4RecorderStatus::State::Waiting && status.committed_frames != 0)) {
            throw std::invalid_argument("Power_Control_Phase4 recorder status fields are invalid");
        }
        message.recorder_status = status;
        return message;
    }
    if (type == Phase4MessageType::PlanAcknowledgement || type == Phase4MessageType::StopRecording) {
        if (size != kCommonHeaderSize) {
            throw std::invalid_argument(
                "Power_Control_Phase4 acknowledgement length is invalid");
        }
        return message;
    }
    if (size < kPlanHeaderSize) {
        throw std::invalid_argument(
            "Power_Control_Phase4 announcement is truncated");
    }

    AllocationPlan plan;
    plan.plan_id = message.plan_id;
    plan.activation_frame = message.activation_frame;
    plan.sensing_mode = static_cast<SensingFilterMode>(*cursor++);
    if (*cursor++ != 0 || *cursor++ != 0 || *cursor++ != 0) {
        throw std::invalid_argument(
            "Power_Control_Phase4 announcement reserved bytes are non-zero");
    }
    plan.coherent_symbols = read_u32(cursor);
    const std::uint32_t count = read_u32(cursor);
    plan.average_power = read_double(cursor);
    plan.peak_power = read_double(cursor);
    plan.minimum_average_rate = read_double(cursor);
    plan.ber_threshold = read_double(cursor);
    if (count != expected_subcarriers ||
        size != kPlanHeaderSize + kEntrySize * static_cast<std::size_t>(count)) {
        throw std::invalid_argument(
            "Power_Control_Phase4 announcement subcarrier count is invalid");
    }
    plan.constellation_ids.reserve(count);
    plan.power_linear.reserve(count);
    for (std::uint32_t index = 0; index < count; ++index) {
        plan.constellation_ids.push_back(
            static_cast<ConstellationId>(*cursor++));
        plan.power_linear.push_back(static_cast<double>(read_float(cursor)));
    }
    // Float32 power is used to keep the in-band plan below one legacy-QPSK
    // frame. Preserve the exact received mean as the receiver constraint.
    plan.average_power = allocation_average_power(plan);
    require_valid_allocation_plan(plan, expected_subcarriers, 1.0e-5);
    message.plan = std::move(plan);
    return message;
}

Phase4BsPlanController::Phase4BsPlanController(
    Phase4RuntimeConfig config)
    : config_(config)
{
    require_valid_phase4_runtime_config(config_);
}

bool Phase4BsPlanController::stage_candidate(
    const AllocationPlan& plan, std::uint64_t valid_until_frame, double valid_until_steady_ms)
{
    require_valid_allocation_plan(plan);
    std::lock_guard<std::mutex> lock(mutex_);
    if (pending_plan_.has_value()) return false;
    if (active_plan_.has_value() &&
        active_plan_->plan_id == plan.plan_id) return false;
    pending_plan_ = plan;
    pending_valid_until_frame_ = valid_until_frame;
    pending_valid_until_ms_ = valid_until_steady_ms;
    pending_acknowledged_ = false;
    transmitted_announcements_ = 0;
    last_announcement_tx_frame_.reset();
    ready_after_frame_.reset();
    last_announcement_frame_.reset();
    announcement_count_ = 0;
    return true;
}

bool Phase4BsPlanController::expire_candidate(std::uint64_t current_air_frame) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (pending_plan_ && (current_air_frame > pending_valid_until_frame_ || csi_steady_ms() > pending_valid_until_ms_)) {
        pending_plan_.reset();pending_acknowledged_=false;return true;
    }
    return false;
}

void Phase4BsPlanController::cancel_pending_candidate() {
    std::lock_guard<std::mutex> lock(mutex_);
    pending_plan_.reset();
    pending_acknowledged_ = false;
}

bool Phase4BsPlanController::stage_local_candidate(
    const AllocationPlan& plan)
{
    require_valid_allocation_plan(plan);
    std::lock_guard<std::mutex> lock(mutex_);
    if (pending_plan_.has_value()) return false;
    if (active_plan_.has_value() &&
        active_plan_->plan_id == plan.plan_id) return false;
    pending_plan_ = plan;
    pending_acknowledged_ = true;
    pending_valid_until_frame_ = std::numeric_limits<std::uint64_t>::max();
    pending_valid_until_ms_ = std::numeric_limits<double>::infinity();
    last_announcement_frame_.reset();
    announcement_count_ = 0;
    return true;
}

bool Phase4BsPlanController::reject_untransmitted_plan(std::uint64_t plan_id) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (!active_plan_ || active_plan_->plan_id != plan_id) return false;
    active_plan_ = std::move(previous_active_plan_);
    previous_active_plan_.reset();
    return true;
}

std::optional<std::vector<std::uint8_t>>
Phase4BsPlanController::announcement_if_due(
    std::uint64_t current_air_frame)
{
    std::lock_guard<std::mutex> lock(mutex_);
    const auto& announced_plan = pending_plan_ ? pending_plan_ : active_plan_;
    if (config_.announcement_only ? !announced_plan.has_value()
                                 : (!pending_plan_.has_value() || pending_acknowledged_)) {
        return std::nullopt;
    }
    if (config_.maximum_announcement_retries != 0 &&
        announcement_count_ >= config_.maximum_announcement_retries) {
        return std::nullopt;
    }
    if (last_announcement_frame_.has_value() &&
        current_air_frame < *last_announcement_frame_ +
            config_.announcement_interval_frames) {
        return std::nullopt;
    }
    last_announcement_frame_ = current_air_frame;
    ++announcement_count_;
    return make_phase4_plan_announcement(
        *announced_plan, allocation_plan_tag(*announced_plan), config_.fast_dynamic_control);
}

void Phase4BsPlanController::announcement_transmitted(
    std::uint64_t plan_id, std::uint64_t air_frame)
{
    std::lock_guard<std::mutex> lock(mutex_);
    if (!config_.announcement_only || !pending_plan_ || pending_plan_->plan_id != plan_id ||
        (last_announcement_tx_frame_ && air_frame <= *last_announcement_tx_frame_)) return;
    last_announcement_tx_frame_ = air_frame;
    if (transmitted_announcements_ < config_.minimum_announcements) ++transmitted_announcements_;
    if (transmitted_announcements_ >= config_.minimum_announcements && !ready_after_frame_ &&
        air_frame <= std::numeric_limits<std::uint64_t>::max() - config_.announcement_guard_frames)
        ready_after_frame_ = air_frame + config_.announcement_guard_frames;
}

bool Phase4BsPlanController::accept_acknowledgement(
    const Phase4Message& acknowledgement)
{
    if (config_.announcement_only) return false;
    if (acknowledgement.type !=
        Phase4MessageType::PlanAcknowledgement) return false;
    std::lock_guard<std::mutex> lock(mutex_);
    if (!pending_plan_.has_value() ||
        acknowledgement.plan_id != pending_plan_->plan_id ||
        acknowledgement.activation_frame !=
            pending_plan_->activation_frame ||
        acknowledgement.plan_tag !=
            allocation_plan_tag(*pending_plan_)) {
        return false;
    }
    pending_acknowledged_ = true;
    return true;
}

std::optional<AllocationPlan> Phase4BsPlanController::tx_plan(
    std::uint64_t current_air_frame)
{
    std::lock_guard<std::mutex> lock(mutex_);
    if (pending_plan_ && (current_air_frame > pending_valid_until_frame_ ||
        csi_steady_ms() > pending_valid_until_ms_)) {
        pending_plan_.reset();
        pending_acknowledged_ = false;
    }
    const bool ready = config_.announcement_only
        ? (ready_after_frame_ && current_air_frame >= *ready_after_frame_)
        : pending_acknowledged_;
    if (pending_plan_.has_value() && ready &&
        current_air_frame >= pending_plan_->activation_frame) {
        previous_active_plan_ = active_plan_;
        active_plan_ = std::move(pending_plan_);
        pending_plan_.reset();
        pending_acknowledged_ = false;
        last_announcement_frame_.reset();
    }
    return active_plan_;
}

std::optional<AllocationPlan> Phase4BsPlanController::pending_plan() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return pending_plan_;
}

std::optional<AllocationPlan> Phase4BsPlanController::active_plan() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return active_plan_;
}

std::array<std::uint64_t, 3> Phase4BsPlanController::retained_plan_ids() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return {pending_plan_ ? pending_plan_->plan_id : 0,
            active_plan_ ? active_plan_->plan_id : 0,
            previous_active_plan_ ? previous_active_plan_->plan_id : 0};
}

std::size_t Phase4BsPlanController::announcement_count() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return announcement_count_;
}

Phase4UePlanController::Phase4UePlanController(
    std::size_t expected_subcarriers)
    : expected_subcarriers_(expected_subcarriers)
{
    if (expected_subcarriers_ < 2) {
        throw std::invalid_argument(
            "Power_Control_Phase4 UE requires at least two subcarriers");
    }
}

std::vector<std::uint8_t> Phase4UePlanController::accept_announcement(
    const Phase4Message& announcement, bool acknowledge)
{
    if (announcement.type != Phase4MessageType::PlanAnnouncement ||
        !announcement.plan.has_value()) {
        throw std::invalid_argument(
            "Power_Control_Phase4 UE expected a plan announcement");
    }
    require_valid_allocation_plan(
        *announcement.plan, expected_subcarriers_, 1.0e-5);
    std::lock_guard<std::mutex> lock(mutex_);
    pending_plan_ = *announcement.plan;
    pending_tag_ = announcement.plan_tag;
    if (!acknowledge) return {};
    return make_phase4_plan_acknowledgement(
        announcement.plan_id,
        announcement.activation_frame,
        announcement.plan_tag);
}

std::optional<AllocationPlan> Phase4UePlanController::select_plan(
    std::uint8_t plan_tag,
    bool activate)
{
    std::lock_guard<std::mutex> lock(mutex_);
    if (pending_plan_.has_value() && pending_tag_ == plan_tag) {
        if (activate) {
            active_plan_ = pending_plan_;
            active_tag_ = pending_tag_;
            pending_plan_.reset();
        }
        return active_plan_.has_value() && active_tag_ == plan_tag
            ? active_plan_ : pending_plan_;
    }
    if (active_plan_.has_value() && active_tag_ == plan_tag) {
        return active_plan_;
    }
    return std::nullopt;
}

std::optional<AllocationPlan> Phase4UePlanController::pending_plan() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return pending_plan_;
}

std::optional<AllocationPlan> Phase4UePlanController::active_plan() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return active_plan_;
}

}  // namespace openisac::power_control
