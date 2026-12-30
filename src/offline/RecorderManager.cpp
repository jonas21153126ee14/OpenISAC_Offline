#include "offline/RecorderManager.hpp"

#include "offline/BinaryWriter.hpp"
#include "offline/NpyWriter.hpp"
#include "power_control/Phase3BsController.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstring>
#include <fstream>
#include <iomanip>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <system_error>

namespace openisac::offline {
namespace {

constexpr const char* kDatasetSchema = "openisac-offline-dataset";
constexpr const char* kDatasetVersion = "1.1";
constexpr const char* kFrameSchema = "openisac-offline-frame";
constexpr const char* kFrameVersion = "1.1";
constexpr const char* kRecorderVersion = "1.1.0";

std::string json_escape(const std::string& value) {
    std::ostringstream out;
    for (const unsigned char ch : value) {
        switch (ch) {
        case '"':
            out << "\\\"";
            break;
        case '\\':
            out << "\\\\";
            break;
        case '\b':
            out << "\\b";
            break;
        case '\f':
            out << "\\f";
            break;
        case '\n':
            out << "\\n";
            break;
        case '\r':
            out << "\\r";
            break;
        case '\t':
            out << "\\t";
            break;
        default:
            if (ch < 0x20U) {
                out << "\\u" << std::hex << std::setw(4) << std::setfill('0')
                    << static_cast<unsigned int>(ch) << std::dec;
            } else {
                out << static_cast<char>(ch);
            }
        }
    }
    return out.str();
}

std::string json_quote(const std::string& value) {
    return "\"" + json_escape(value) + "\"";
}

template <typename T>
std::string optional_integer_json(const std::optional<T>& value) {
    return value.has_value() ? std::to_string(*value) : "null";
}

std::string optional_bool_json(const std::optional<bool>& value) {
    if (!value.has_value()) return "null";
    return *value ? "true" : "false";
}

std::string finite_number(double value) {
    if (!std::isfinite(value)) return "null";
    std::ostringstream out;
    out << std::setprecision(17) << value;
    return out.str();
}

std::string allocation_plan_json(
    const char* field_name,
    const power_control::AllocationPlan& plan,
    const std::string& extra_fields = {})
{
    std::ostringstream json;
    json << "  \"" << field_name << "\": {\n"
         << extra_fields
         << "    \"contract\": "
         << json_quote(power_control::kPowerControlPhase0Contract) << ",\n"
         << "    \"wire_version\": "
         << power_control::kAllocationPlanWireVersion << ",\n"
         << "    \"plan_id\": " << plan.plan_id << ",\n"
         << "    \"activation_frame\": " << plan.activation_frame << ",\n"
         << "    \"sensing_mode\": "
         << json_quote(power_control::to_string(plan.sensing_mode)) << ",\n"
         << "    \"coherent_symbols\": " << plan.coherent_symbols << ",\n"
         << "    \"allocation_axis\": \"native_subcarrier_index\",\n"
         << "    \"constraints\": {"
         << "\"average_power\": " << finite_number(plan.average_power)
         << ", \"peak_power\": " << finite_number(plan.peak_power)
         << ", \"minimum_average_rate\": "
         << finite_number(plan.minimum_average_rate)
         << ", \"ber_threshold\": " << finite_number(plan.ber_threshold)
         << "},\n"
         << "    \"constellation_ids\": [";
    for (std::size_t i = 0; i < plan.constellation_ids.size(); ++i) {
        if (i != 0) json << ", ";
        json << static_cast<std::uint16_t>(plan.constellation_ids[i]);
    }
    json << "],\n    \"constellation_names\": [";
    for (std::size_t i = 0; i < plan.constellation_ids.size(); ++i) {
        if (i != 0) json << ", ";
        json << json_quote(power_control::to_string(plan.constellation_ids[i]));
    }
    json << "],\n    \"bits_per_symbol\": [";
    for (std::size_t i = 0; i < plan.constellation_ids.size(); ++i) {
        if (i != 0) json << ", ";
        json << static_cast<unsigned int>(
            power_control::constellation_definition(
                plan.constellation_ids[i]).bits_per_symbol);
    }
    json << "],\n    \"power_linear\": [";
    for (std::size_t i = 0; i < plan.power_linear.size(); ++i) {
        if (i != 0) json << ", ";
        json << finite_number(plan.power_linear[i]);
    }
    json << "]\n  },\n";
    return json.str();
}

std::string utc_now() {
    const auto now = std::chrono::system_clock::now();
    const auto seconds = std::chrono::time_point_cast<std::chrono::seconds>(now);
    const auto micros =
        std::chrono::duration_cast<std::chrono::microseconds>(now - seconds).count();
    const std::time_t time = std::chrono::system_clock::to_time_t(now);
    std::tm tm{};
#if defined(_WIN32)
    gmtime_s(&tm, &time);
#else
    gmtime_r(&time, &tm);
#endif
    std::ostringstream out;
    out << std::put_time(&tm, "%Y-%m-%dT%H:%M:%S")
        << '.' << std::setw(6) << std::setfill('0') << micros << 'Z';
    return out.str();
}

std::vector<std::uint8_t> read_file(const std::filesystem::path& path) {
    std::ifstream in(path, std::ios::binary);
    if (!in.is_open()) {
        throw std::runtime_error("failed to open recorder snapshot: " + path.string());
    }
    in.seekg(0, std::ios::end);
    const auto end = in.tellg();
    if (end < 0) {
        throw std::runtime_error("failed to size recorder snapshot: " + path.string());
    }
    std::vector<std::uint8_t> bytes(static_cast<std::size_t>(end));
    in.seekg(0, std::ios::beg);
    if (!bytes.empty()) {
        in.read(reinterpret_cast<char*>(bytes.data()), static_cast<std::streamsize>(bytes.size()));
        if (!in) {
            throw std::runtime_error("failed to read recorder snapshot: " + path.string());
        }
    }
    return bytes;
}

void write_raw_file(
    const std::filesystem::path& path,
    const std::uint8_t* bytes,
    std::size_t size,
    bool overwrite = false)
{
    if (!overwrite && std::filesystem::exists(path)) {
        throw std::runtime_error("refusing to overwrite recorder file: " + path.string());
    }
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out.is_open()) {
        throw std::runtime_error("failed to create recorder file: " + path.string());
    }
    if (size != 0) {
        out.write(reinterpret_cast<const char*>(bytes), static_cast<std::streamsize>(size));
    }
    out.flush();
    if (!out) {
        throw std::runtime_error("failed to write recorder file: " + path.string());
    }
}

void write_text_file(
    const std::filesystem::path& path,
    const std::string& text,
    bool overwrite = false)
{
    write_raw_file(
        path,
        reinterpret_cast<const std::uint8_t*>(text.data()),
        text.size(),
        overwrite);
}

void replace_text_file_atomic(const std::filesystem::path& path, const std::string& text) {
    const std::filesystem::path temporary = path.string() + ".tmp";
    std::error_code error;
    std::filesystem::remove(temporary, error);
    write_text_file(temporary, text);
    std::filesystem::remove(path, error);
    error.clear();
    std::filesystem::rename(temporary, path, error);
    if (error) {
        throw std::runtime_error(
            "failed to atomically replace recorder file " + path.string() + ": " +
            error.message());
    }
}

void append_jsonl(const std::filesystem::path& path, const std::string& row) {
    std::ofstream out(path, std::ios::binary | std::ios::app);
    if (!out.is_open()) {
        throw std::runtime_error("failed to append recorder stream: " + path.string());
    }
    out << row << '\n';
    out.flush();
    if (!out) {
        throw std::runtime_error("failed to flush recorder stream: " + path.string());
    }
}

std::uint32_t rotate_right(std::uint32_t value, unsigned int count) {
    return (value >> count) | (value << (32U - count));
}

std::string sha256(const std::vector<std::uint8_t>& input) {
    static constexpr std::array<std::uint32_t, 64> constants{{
        0x428a2f98U, 0x71374491U, 0xb5c0fbcfU, 0xe9b5dba5U,
        0x3956c25bU, 0x59f111f1U, 0x923f82a4U, 0xab1c5ed5U,
        0xd807aa98U, 0x12835b01U, 0x243185beU, 0x550c7dc3U,
        0x72be5d74U, 0x80deb1feU, 0x9bdc06a7U, 0xc19bf174U,
        0xe49b69c1U, 0xefbe4786U, 0x0fc19dc6U, 0x240ca1ccU,
        0x2de92c6fU, 0x4a7484aaU, 0x5cb0a9dcU, 0x76f988daU,
        0x983e5152U, 0xa831c66dU, 0xb00327c8U, 0xbf597fc7U,
        0xc6e00bf3U, 0xd5a79147U, 0x06ca6351U, 0x14292967U,
        0x27b70a85U, 0x2e1b2138U, 0x4d2c6dfcU, 0x53380d13U,
        0x650a7354U, 0x766a0abbU, 0x81c2c92eU, 0x92722c85U,
        0xa2bfe8a1U, 0xa81a664bU, 0xc24b8b70U, 0xc76c51a3U,
        0xd192e819U, 0xd6990624U, 0xf40e3585U, 0x106aa070U,
        0x19a4c116U, 0x1e376c08U, 0x2748774cU, 0x34b0bcb5U,
        0x391c0cb3U, 0x4ed8aa4aU, 0x5b9cca4fU, 0x682e6ff3U,
        0x748f82eeU, 0x78a5636fU, 0x84c87814U, 0x8cc70208U,
        0x90befffaU, 0xa4506cebU, 0xbef9a3f7U, 0xc67178f2U,
    }};
    std::array<std::uint32_t, 8> hash{{
        0x6a09e667U, 0xbb67ae85U, 0x3c6ef372U, 0xa54ff53aU,
        0x510e527fU, 0x9b05688cU, 0x1f83d9abU, 0x5be0cd19U,
    }};

    std::vector<std::uint8_t> padded = input;
    const std::uint64_t bit_count = static_cast<std::uint64_t>(input.size()) * 8U;
    padded.push_back(0x80U);
    while ((padded.size() % 64U) != 56U) padded.push_back(0U);
    for (int shift = 56; shift >= 0; shift -= 8) {
        padded.push_back(static_cast<std::uint8_t>((bit_count >> shift) & 0xffU));
    }

    for (std::size_t block = 0; block < padded.size(); block += 64U) {
        std::array<std::uint32_t, 64> words{};
        for (std::size_t i = 0; i < 16U; ++i) {
            const std::size_t offset = block + i * 4U;
            words[i] =
                (static_cast<std::uint32_t>(padded[offset]) << 24U) |
                (static_cast<std::uint32_t>(padded[offset + 1U]) << 16U) |
                (static_cast<std::uint32_t>(padded[offset + 2U]) << 8U) |
                static_cast<std::uint32_t>(padded[offset + 3U]);
        }
        for (std::size_t i = 16U; i < words.size(); ++i) {
            const std::uint32_t s0 =
                rotate_right(words[i - 15U], 7U) ^
                rotate_right(words[i - 15U], 18U) ^
                (words[i - 15U] >> 3U);
            const std::uint32_t s1 =
                rotate_right(words[i - 2U], 17U) ^
                rotate_right(words[i - 2U], 19U) ^
                (words[i - 2U] >> 10U);
            words[i] = words[i - 16U] + s0 + words[i - 7U] + s1;
        }

        std::uint32_t a = hash[0];
        std::uint32_t b = hash[1];
        std::uint32_t c = hash[2];
        std::uint32_t d = hash[3];
        std::uint32_t e = hash[4];
        std::uint32_t f = hash[5];
        std::uint32_t g = hash[6];
        std::uint32_t h = hash[7];
        for (std::size_t i = 0; i < words.size(); ++i) {
            const std::uint32_t sum1 =
                rotate_right(e, 6U) ^ rotate_right(e, 11U) ^ rotate_right(e, 25U);
            const std::uint32_t choose = (e & f) ^ ((~e) & g);
            const std::uint32_t temporary1 = h + sum1 + choose + constants[i] + words[i];
            const std::uint32_t sum0 =
                rotate_right(a, 2U) ^ rotate_right(a, 13U) ^ rotate_right(a, 22U);
            const std::uint32_t majority = (a & b) ^ (a & c) ^ (b & c);
            const std::uint32_t temporary2 = sum0 + majority;
            h = g;
            g = f;
            f = e;
            e = d + temporary1;
            d = c;
            c = b;
            b = a;
            a = temporary1 + temporary2;
        }
        hash[0] += a;
        hash[1] += b;
        hash[2] += c;
        hash[3] += d;
        hash[4] += e;
        hash[5] += f;
        hash[6] += g;
        hash[7] += h;
    }

    std::ostringstream out;
    out << std::hex << std::setfill('0');
    for (const std::uint32_t value : hash) {
        out << std::setw(8) << value;
    }
    return out.str();
}

std::string frame_name(std::uint64_t local_capture_index) {
    std::ostringstream out;
    out << "frame" << std::setw(9) << std::setfill('0') << local_capture_index;
    return out.str();
}

std::uint64_t directory_bytes(const std::filesystem::path& root) {
    std::uint64_t total = 0;
    for (const auto& entry : std::filesystem::recursive_directory_iterator(root)) {
        if (entry.is_regular_file()) {
            total += static_cast<std::uint64_t>(entry.file_size());
        }
    }
    return total;
}

std::vector<std::uint8_t> transpose_u8_grid(
    const std::vector<std::uint8_t>& symbol_major,
    std::size_t num_symbols,
    std::size_t fft_size)
{
    if (symbol_major.size() != num_symbols * fft_size) {
        throw std::invalid_argument("resource grid size does not match OFDM dimensions");
    }
    std::vector<std::uint8_t> canonical(symbol_major.size());
    for (std::size_t symbol = 0; symbol < num_symbols; ++symbol) {
        for (std::size_t subcarrier = 0; subcarrier < fft_size; ++subcarrier) {
            canonical[subcarrier * num_symbols + symbol] =
                symbol_major[symbol * fft_size + subcarrier];
        }
    }
    return canonical;
}

std::string link_direction(CaptureRole role) {
    switch (role) {
    case CaptureRole::BsDownlinkTx:
    case CaptureRole::UeDownlinkRx:
    case CaptureRole::UeSyncSearchRx:
    case CaptureRole::UeRawStreamRx:
        return "downlink";
    case CaptureRole::UeUplinkTx:
    case CaptureRole::BsUplinkRx:
        return "uplink";
    case CaptureRole::BsMonostaticRx:
    case CaptureRole::UeBistatic:
        return "sensing";
    }
    return "derived";
}

std::string capture_role_name(const CaptureRecord& record) {
    if (record.role == CaptureRole::BsMonostaticRx) {
        if (!record.logical_channel_id.has_value()) {
            throw std::invalid_argument(
                "monostatic sensing capture requires logical_channel_id");
        }
        return std::string("bs_monostatic_rx_ch") +
               std::to_string(*record.logical_channel_id);
    }
    return to_string(record.role);
}

std::string compiler_string() {
#if defined(__clang__)
    return std::string("Clang ") + __clang_version__;
#elif defined(__GNUC__)
    return std::string("GNU ") + __VERSION__;
#elif defined(_MSC_VER)
    return std::string("MSVC ") + std::to_string(_MSC_VER);
#else
    return "unknown";
#endif
}

}  // namespace

std::int64_t recorder_host_time_ns() noexcept {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::system_clock::now().time_since_epoch()).count();
}

RecorderManager::RecorderManager(RecorderConfig config, RecorderSessionInfo session_info)
    : config_(std::move(config)),
      session_info_(std::move(session_info)),
      session_root_(config_.output_dir / config_.dataset_id),
      records_(std::max<std::size_t>(1, config_.queue_capacity_frames)),
      // Events are much smaller than IQ captures and may arrive in bursts
      // during acquisition/handshake. Keep them independent of the frame
      // queue so diagnostics are not lost before a payload-triggered run arms.
      events_(std::max<std::size_t>(32768, config_.queue_capacity_frames * 16U))
{
    validate_recorder_config(config_);
    if (session_info_.compiler == "unknown") {
        session_info_.compiler = compiler_string();
    }
}

RecorderManager::~RecorderManager() {
    stop();
}

void RecorderManager::start() {
    if (!config_.enable) return;
    bool expected = false;
    if (!started_.compare_exchange_strong(expected, true, std::memory_order_acq_rel)) {
        return;
    }

    try {
        snapshots_.clear();
        for (const auto& source : config_.yaml_snapshots) {
            if (!std::filesystem::is_regular_file(source)) {
                throw std::runtime_error(
                    "offline recorder YAML snapshot is not a regular file: " + source.string());
            }
            Snapshot snapshot;
            snapshot.name = source.filename().string();
            if (snapshot.name.empty()) {
                throw std::runtime_error(
                    "offline recorder YAML snapshot has no filename: " + source.string());
            }
            const auto duplicate = std::find_if(
                snapshots_.begin(), snapshots_.end(), [&](const Snapshot& existing) {
                    return existing.name == snapshot.name;
                });
            if (duplicate != snapshots_.end()) {
                throw std::runtime_error(
                    "duplicate offline recorder YAML snapshot filename: " + snapshot.name);
            }
            snapshot.bytes = read_file(source);
            snapshot.sha256 = sha256(snapshot.bytes);
            snapshots_.push_back(std::move(snapshot));
        }

        std::filesystem::create_directories(config_.output_dir);
        if (!std::filesystem::create_directory(session_root_)) {
            throw std::runtime_error(
                "offline recorder session already exists; refusing to overwrite: " +
                session_root_.string());
        }
        created_utc_ = utc_now();
        const bool immediate = config_.start_trigger == StartTrigger::Immediate;
        finished_.store(false, std::memory_order_release);
        armed_.store(immediate, std::memory_order_release);
        downlink_armed_.store(immediate, std::memory_order_release);
        uplink_armed_.store(immediate, std::memory_order_release);
        write_session_start();
        stop_requested_.store(false, std::memory_order_release);
        writer_failed_.store(false, std::memory_order_release);
        accepting_.store(true, std::memory_order_release);
        writer_thread_ = std::thread(&RecorderManager::writer_loop, this);
    } catch (...) {
        accepting_.store(false, std::memory_order_release);
        started_.store(false, std::memory_order_release);
        throw;
    }
}

void RecorderManager::stop() noexcept {
    if (!config_.enable || !started_.load(std::memory_order_acquire)) return;
    accepting_.store(false, std::memory_order_release);
    stop_requested_.store(true, std::memory_order_release);
    wake_.notify_one();
    if (writer_thread_.joinable()) {
        writer_thread_.join();
    }
    try {
        write_event(RecorderEvent{
            "recording_stopped",
            "",
            std::nullopt,
            std::nullopt,
            0,
            recorder_host_time_ns(),
        });
        write_session_final(writer_failed_.load(std::memory_order_acquire));
    } catch (...) {
        writer_failed_.store(true, std::memory_order_release);
    }
    started_.store(false, std::memory_order_release);
}

bool RecorderManager::enabled() const noexcept {
    return config_.enable;
}

bool RecorderManager::accepting() const noexcept {
    return accepting_.load(std::memory_order_acquire);
}

bool RecorderManager::armed() const noexcept {
    return !measurement_finished() && armed_.load(std::memory_order_acquire);
}

void RecorderManager::notify_payload_activity(const char* detail) noexcept {
    notify_payload_activity(PayloadDirection::Any, detail);
}

void RecorderManager::notify_payload_activity(
    PayloadDirection direction,
    const char* detail) noexcept
{
    if (!accepting() || measurement_finished() || config_.start_trigger != StartTrigger::FirstPayload) return;
    if (config_.trigger_from_downlink_only && direction != PayloadDirection::Downlink) return;
    std::atomic<bool>* direction_flag = nullptr;
    const char* direction_name = "communication";
    if (direction == PayloadDirection::Downlink) {
        direction_flag = &downlink_armed_;
        direction_name = "downlink";
    } else if (direction == PayloadDirection::Uplink) {
        direction_flag = &uplink_armed_;
        direction_name = "uplink";
    }
    bool newly_armed = false;
    if (direction_flag == nullptr) {
        // Do not combine these exchanges directly with ||: short-circuiting
        // would leave the uplink disarmed whenever downlink was newly armed.
        const bool downlink_new =
            !downlink_armed_.exchange(true, std::memory_order_acq_rel);
        const bool uplink_new =
            !uplink_armed_.exchange(true, std::memory_order_acq_rel);
        newly_armed = downlink_new || uplink_new;
    } else {
        bool expected = false;
        newly_armed = direction_flag->compare_exchange_strong(
            expected, true, std::memory_order_acq_rel, std::memory_order_relaxed);
    }
    armed_.store(true, std::memory_order_release);
    if (!newly_armed) {
        return;
    }
    RecorderEvent event;
    event.event = std::string("recording_armed_") + direction_name;
    event.detail = detail == nullptr ? "first communication payload" : detail;
    event.host_time_ns = recorder_host_time_ns();
    emit_event(std::move(event));
}

std::optional<std::uint64_t> RecorderManager::reserve(
    std::uint64_t source_frame_index) noexcept
{
    if (!accepting()) return std::nullopt;
    frames_considered_.fetch_add(1, std::memory_order_relaxed);
    if (measurement_finished() || !downlink_armed_.load(std::memory_order_acquire)) {
        frames_rejected_filter_.fetch_add(1, std::memory_order_relaxed);
        return std::nullopt;
    }
    if (source_frame_index < config_.start_frame ||
        ((source_frame_index - config_.start_frame) % config_.frame_stride) != 0U) {
        frames_rejected_filter_.fetch_add(1, std::memory_order_relaxed);
        return std::nullopt;
    }

    std::uint64_t selected =
        primary_frames_selected_.load(std::memory_order_relaxed);
    while (true) {
        if (config_.max_frames != 0 && selected >= config_.max_frames) {
            frames_rejected_filter_.fetch_add(1, std::memory_order_relaxed);
            return std::nullopt;
        }
        if (primary_frames_selected_.compare_exchange_weak(
                selected, selected + 1U, std::memory_order_acq_rel, std::memory_order_relaxed)) {
            frames_selected_.fetch_add(1, std::memory_order_relaxed);
            return next_local_capture_index_.fetch_add(
                1, std::memory_order_relaxed);
        }
    }
}

std::optional<std::uint64_t> RecorderManager::reserve_sensing_batch(
    std::uint64_t source_frame_index) noexcept
{
    if (!accepting()) return std::nullopt;
    frames_considered_.fetch_add(1, std::memory_order_relaxed);
    if (!armed()) {
        frames_rejected_filter_.fetch_add(1, std::memory_order_relaxed);
        return std::nullopt;
    }
    if (source_frame_index < config_.start_frame ||
        ((source_frame_index - config_.start_frame) % config_.frame_stride) != 0U) {
        frames_rejected_filter_.fetch_add(1, std::memory_order_relaxed);
        return std::nullopt;
    }

    std::uint64_t selected =
        sensing_batches_selected_.load(std::memory_order_relaxed);
    while (true) {
        if (config_.max_frames != 0 && selected >= config_.max_frames) {
            frames_rejected_filter_.fetch_add(1, std::memory_order_relaxed);
            return std::nullopt;
        }
        if (sensing_batches_selected_.compare_exchange_weak(
                selected, selected + 1U,
                std::memory_order_acq_rel,
                std::memory_order_relaxed)) {
            frames_selected_.fetch_add(1, std::memory_order_relaxed);
            return next_sensing_local_capture_index_.fetch_add(
                1, std::memory_order_relaxed);
        }
    }
}

std::optional<std::uint64_t> RecorderManager::reserve_uplink(
    std::uint64_t source_frame_index) noexcept
{
    if (!accepting()) return std::nullopt;
    frames_considered_.fetch_add(1, std::memory_order_relaxed);
    if (measurement_finished() || !uplink_armed_.load(std::memory_order_acquire)) {
        frames_rejected_filter_.fetch_add(1, std::memory_order_relaxed);
        return std::nullopt;
    }
    if (source_frame_index < config_.start_frame ||
        ((source_frame_index - config_.start_frame) % config_.frame_stride) != 0U) {
        frames_rejected_filter_.fetch_add(1, std::memory_order_relaxed);
        return std::nullopt;
    }

    std::uint64_t selected =
        uplink_frames_selected_.load(std::memory_order_relaxed);
    while (true) {
        if (config_.max_frames != 0 && selected >= config_.max_frames) {
            frames_rejected_filter_.fetch_add(1, std::memory_order_relaxed);
            return std::nullopt;
        }
        if (uplink_frames_selected_.compare_exchange_weak(
                selected, selected + 1U,
                std::memory_order_acq_rel,
                std::memory_order_relaxed)) {
            frames_selected_.fetch_add(1, std::memory_order_relaxed);
            return next_uplink_local_capture_index_.fetch_add(
                1, std::memory_order_relaxed);
        }
    }
}

std::optional<std::uint64_t> RecorderManager::reserve_sensing_pair(
    std::uint64_t source_frame_index) noexcept
{
    if (!accepting()) return std::nullopt;
    frames_considered_.fetch_add(1, std::memory_order_relaxed);
    if (!armed()) {
        frames_rejected_filter_.fetch_add(1, std::memory_order_relaxed);
        return std::nullopt;
    }
    if (source_frame_index < config_.start_frame ||
        ((source_frame_index - config_.start_frame) % config_.frame_stride) != 0U) {
        frames_rejected_filter_.fetch_add(1, std::memory_order_relaxed);
        return std::nullopt;
    }

    std::uint64_t selected =
        sensing_pairs_selected_.load(std::memory_order_relaxed);
    while (true) {
        if (config_.max_frames != 0 && selected >= config_.max_frames) {
            frames_rejected_filter_.fetch_add(1, std::memory_order_relaxed);
            return std::nullopt;
        }
        if (sensing_pairs_selected_.compare_exchange_weak(
                selected, selected + 1U,
                std::memory_order_acq_rel,
                std::memory_order_relaxed)) {
            frames_selected_.fetch_add(1, std::memory_order_relaxed);
            return next_sensing_local_capture_index_.fetch_add(
                1, std::memory_order_relaxed);
        }
    }
}

std::optional<std::uint64_t> RecorderManager::reserve_rx_stream() noexcept {
    if (!accepting() || !config_.capture_rx_stream_raw_iq) return std::nullopt;
    auto index = next_rx_stream_index_.load(std::memory_order_relaxed);
    if (index >= config_.rx_stream_max_batches) return std::nullopt;
    next_rx_stream_index_.store(index + 1, std::memory_order_relaxed); // RX thread only
    frames_considered_.fetch_add(1, std::memory_order_relaxed);
    frames_selected_.fetch_add(1, std::memory_order_relaxed);
    return index;
}

std::optional<std::uint64_t> RecorderManager::reserve_pre_sync(
    std::uint64_t source_batch_index) noexcept
{
    if (!accepting() || !config_.capture_pre_sync_raw_iq) {
        return std::nullopt;
    }
    frames_considered_.fetch_add(1, std::memory_order_relaxed);
    pre_sync_batches_considered_.fetch_add(1, std::memory_order_relaxed);
    if (source_batch_index < config_.pre_sync_start_batch ||
        ((source_batch_index - config_.pre_sync_start_batch) %
         config_.pre_sync_batch_stride) != 0U) {
        frames_rejected_filter_.fetch_add(1, std::memory_order_relaxed);
        return std::nullopt;
    }

    std::uint64_t selected =
        pre_sync_batches_selected_.load(std::memory_order_relaxed);
    while (true) {
        if (selected >= config_.pre_sync_max_batches) {
            frames_rejected_filter_.fetch_add(1, std::memory_order_relaxed);
            return std::nullopt;
        }
        if (pre_sync_batches_selected_.compare_exchange_weak(
                selected,
                selected + 1U,
                std::memory_order_acq_rel,
                std::memory_order_relaxed)) {
            frames_selected_.fetch_add(1, std::memory_order_relaxed);
            return next_pre_sync_local_capture_index_.fetch_add(
                1, std::memory_order_relaxed);
        }
    }
}

bool RecorderManager::submit(CaptureRecord&& record) noexcept {
    if (!accepting()) return false;
    const std::uint64_t local_capture_index = record.identity.local_capture_index;
    const std::uint64_t air_frame_seq = record.identity.air_frame_seq.value_or(0);
    const bool has_air_frame_seq = record.identity.air_frame_seq.has_value();
    const std::uint64_t generation = record.identity.generation;
    const bool queued = records_.try_push(std::move(record));
    if (!queued) {
        frames_dropped_queue_full_.fetch_add(1, std::memory_order_relaxed);
        RecorderEvent event;
        event.event = "recorder_queue_drop";
        event.detail = "capture record queue full";
        event.local_capture_index = local_capture_index;
        if (has_air_frame_seq) event.air_frame_seq = air_frame_seq;
        event.generation = generation;
        event.host_time_ns = recorder_host_time_ns();
        emit_event(std::move(event));
        if (config_.drop_policy == DropPolicy::StopRecording) {
            accepting_.store(false, std::memory_order_release);
        }
        return false;
    }
    frames_accepted_.fetch_add(1, std::memory_order_relaxed);
    note_queue_depth(static_cast<std::uint64_t>(records_.size()));
    wake_.notify_one();
    return true;
}

bool RecorderManager::submit_wait(CaptureRecord&& record) noexcept {
    if (!accepting()) return false;
    const std::uint64_t local_capture_index = record.identity.local_capture_index;
    const std::uint64_t generation = record.identity.generation;
    const auto deadline = std::chrono::steady_clock::now() +
        std::chrono::seconds(30);

    while (accepting() && std::chrono::steady_clock::now() < deadline) {
        const bool queued = records_.try_push(std::move(record));
        if (queued) {
            frames_accepted_.fetch_add(1, std::memory_order_relaxed);
            note_queue_depth(static_cast<std::uint64_t>(records_.size()));
            wake_.notify_one();
            return true;
        }
        wake_.notify_one();
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }

    frames_dropped_queue_full_.fetch_add(1, std::memory_order_relaxed);
    RecorderEvent event;
    event.event = "recorder_shutdown_drain_failed";
    event.detail = "timed out while draining in-memory diagnostic capture";
    event.local_capture_index = local_capture_index;
    event.generation = generation;
    event.host_time_ns = recorder_host_time_ns();
    emit_event(std::move(event));
    return false;
}

bool RecorderManager::emit_event(RecorderEvent&& event) noexcept {
    if (!started_.load(std::memory_order_acquire)) return false;
    if (event.host_time_ns == 0) event.host_time_ns = recorder_host_time_ns();
    const bool queued = events_.try_push(std::move(event));
    if (!queued) {
        events_dropped_queue_full_.fetch_add(1, std::memory_order_relaxed);
        return false;
    }
    wake_.notify_one();
    return true;
}

const RecorderConfig& RecorderManager::config() const noexcept {
    return config_;
}

const std::filesystem::path& RecorderManager::session_root() const noexcept {
    return session_root_;
}

RecorderStats RecorderManager::stats() const noexcept {
    RecorderStats result;
    result.frames_considered = frames_considered_.load(std::memory_order_relaxed);
    result.frames_selected = frames_selected_.load(std::memory_order_relaxed);
    result.frames_accepted = frames_accepted_.load(std::memory_order_relaxed);
    result.frames_not_submitted =
        result.frames_selected > result.frames_accepted
            ? result.frames_selected - result.frames_accepted
            : 0;
    result.frames_committed = frames_committed_.load(std::memory_order_acquire);
    result.frames_dropped_queue_full =
        frames_dropped_queue_full_.load(std::memory_order_relaxed);
    result.frames_rejected_filter = frames_rejected_filter_.load(std::memory_order_relaxed);
    result.pre_sync_batches_considered =
        pre_sync_batches_considered_.load(std::memory_order_relaxed);
    result.pre_sync_batches_selected =
        pre_sync_batches_selected_.load(std::memory_order_relaxed);
    result.writer_failures = writer_failures_.load(std::memory_order_relaxed);
    result.events_dropped_queue_full =
        events_dropped_queue_full_.load(std::memory_order_relaxed);
    result.bytes_written = bytes_written_.load(std::memory_order_relaxed);
    result.max_queue_depth = max_queue_depth_.load(std::memory_order_relaxed);
    const std::uint64_t committed = result.frames_committed;
    const std::uint64_t total_ns = total_write_latency_ns_.load(std::memory_order_relaxed);
    result.average_write_latency_ms =
        committed == 0 ? 0.0 : static_cast<double>(total_ns) / committed / 1.0e6;
    result.maximum_write_latency_ms =
        static_cast<double>(maximum_write_latency_ns_.load(std::memory_order_relaxed)) / 1.0e6;
    return result;
}

std::string RecorderManager::file_sha256(const std::filesystem::path& path) {
    return sha256(read_file(path));
}

std::string RecorderManager::bytes_sha256(
    const std::uint8_t* bytes,
    std::size_t size)
{
    if (size == 0) {
        return sha256({});
    }
    if (bytes == nullptr) {
        throw std::invalid_argument(
            "cannot hash a null byte buffer with non-zero size");
    }
    return sha256(std::vector<std::uint8_t>(bytes, bytes + size));
}

void RecorderManager::note_queue_depth(std::uint64_t depth) noexcept {
    std::uint64_t maximum = max_queue_depth_.load(std::memory_order_relaxed);
    while (maximum < depth &&
           !max_queue_depth_.compare_exchange_weak(
               maximum, depth, std::memory_order_relaxed, std::memory_order_relaxed)) {
    }
}

std::uint64_t RecorderManager::committed_count(CaptureRole role) const noexcept {
    switch (role) {
        case CaptureRole::BsDownlinkTx: return bs_downlink_committed_.load(std::memory_order_relaxed);
        case CaptureRole::BsMonostaticRx: return bs_monostatic_pairs_committed_.load(std::memory_order_relaxed);
        case CaptureRole::UeDownlinkRx: return ue_downlink_committed_.load(std::memory_order_relaxed);
        default: return 0;
    }
}

void RecorderManager::writer_loop() noexcept {
    while (true) {
        bool did_work = false;
        RecorderEvent event;
        while (events_.try_pop(event)) {
            did_work = true;
            try {
                write_event(event);
            } catch (...) {
                writer_failures_.fetch_add(1, std::memory_order_relaxed);
                writer_failed_.store(true, std::memory_order_release);
                accepting_.store(false, std::memory_order_release);
            }
        }

        CaptureRecord record;
        while (records_.try_pop(record)) {
            did_work = true;
            const auto started = std::chrono::steady_clock::now();
            try {
                if (auto prepare = std::move(record.prepare_artifacts)) {
                    prepare(record.artifacts);
                }
                write_record(record);
                if (record.role == CaptureRole::BsDownlinkTx) {
                    bs_downlink_committed_.fetch_add(1, std::memory_order_relaxed);
                } else if (record.role == CaptureRole::UeDownlinkRx) {
                    ue_downlink_committed_.fetch_add(1, std::memory_order_relaxed);
                } else if (record.role == CaptureRole::BsMonostaticRx &&
                           record.kind == CaptureKind::PairedRadioFrame) {
                    bs_monostatic_pairs_committed_.fetch_add(1, std::memory_order_relaxed);
                }
                // Publish role counts before reporting the final write as complete.
                frames_committed_.fetch_add(1, std::memory_order_release);
            } catch (const std::exception& error) {
                writer_failures_.fetch_add(1, std::memory_order_relaxed);
                writer_failed_.store(true, std::memory_order_release);
                accepting_.store(false, std::memory_order_release);
                try {
                    write_event(RecorderEvent{
                        "writer_error",
                        error.what(),
                        record.identity.local_capture_index,
                        record.identity.air_frame_seq,
                        record.identity.generation,
                        recorder_host_time_ns(),
                    });
                } catch (...) {
                }
            }
            const auto elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(
                std::chrono::steady_clock::now() - started);
            const auto latency = static_cast<std::uint64_t>(elapsed.count());
            total_write_latency_ns_.fetch_add(latency, std::memory_order_relaxed);
            std::uint64_t maximum =
                maximum_write_latency_ns_.load(std::memory_order_relaxed);
            while (maximum < latency &&
                   !maximum_write_latency_ns_.compare_exchange_weak(
                       maximum, latency, std::memory_order_relaxed, std::memory_order_relaxed)) {
            }
        }

        if (stop_requested_.load(std::memory_order_acquire) &&
            records_.empty() && events_.empty()) {
            break;
        }
        if (!did_work) {
            std::unique_lock<std::mutex> lock(wake_mutex_);
            wake_.wait_for(lock, std::chrono::milliseconds(10));
        }
    }
}

void RecorderManager::write_session_start() {
    const std::filesystem::path configs_dir = session_root_ / "configs";
    const std::filesystem::path node_dir = session_root_ / "nodes" / config_.node_id;
    std::filesystem::create_directories(configs_dir);
    std::filesystem::create_directories(node_dir);
    for (const Snapshot& snapshot : snapshots_) {
        write_raw_file(
            configs_dir / snapshot.name,
            snapshot.bytes.data(),
            snapshot.bytes.size());
    }

    std::ostringstream manifest;
    manifest << "{\n"
             << "  \"schema\": " << json_quote(kDatasetSchema) << ",\n"
             << "  \"version\": " << json_quote(kDatasetVersion) << ",\n"
             << "  \"dataset_id\": " << json_quote(config_.dataset_id) << ",\n"
             << "  \"created_utc\": " << json_quote(created_utc_) << ",\n"
             << "  \"status\": \"recording\",\n"
             << "  \"endianness\": \"little\",\n"
             << "  \"complex_layout\": \"interleaved_iq\",\n"
             << "  \"grid_axis_order\": [\"subcarrier\", \"ofdm_symbol\"],\n"
             << "  \"git_commit\": " << json_quote(session_info_.git_commit) << ",\n"
             << "  \"git_dirty\": " << optional_bool_json(session_info_.git_dirty) << ",\n"
             << "  \"build_type\": " << json_quote(session_info_.build_type) << ",\n"
             << "  \"compiler\": " << json_quote(session_info_.compiler) << ",\n"
             << "  \"recorder_version\": " << json_quote(kRecorderVersion) << ",\n"
             << "  \"profile\": " << json_quote(to_string(config_.profile)) << ",\n"
             << "  \"start_trigger\": " << json_quote(to_string(config_.start_trigger)) << ",\n"
             << "  \"drop_policy\": " << json_quote(to_string(config_.drop_policy)) << ",\n"
             << "  \"pre_sync_capture\": {\"enabled\": "
             << (config_.capture_pre_sync_raw_iq ? "true" : "false")
             << ", \"start_batch\": " << config_.pre_sync_start_batch
             << ", \"max_batches\": " << config_.pre_sync_max_batches
             << ", \"batch_stride\": " << config_.pre_sync_batch_stride
             << ", \"stop_after_normal\": "
             << (config_.pre_sync_stop_after_normal ? "true" : "false")
             << "},\n"
             << "  \"nodes\": [" << json_quote(config_.node_id) << "]\n"
             << "}\n";
    write_text_file(session_root_ / "dataset.json", manifest.str());
    write_text_file(session_root_ / "index.jsonl", "");
    write_text_file(session_root_ / "events.jsonl", "");

    auto snapshot_json = [&](const char* name) {
        const auto it = std::find_if(
            snapshots_.begin(), snapshots_.end(), [&](const Snapshot& snapshot) {
                return snapshot.name == name;
            });
        if (it == snapshots_.end()) return std::string("null");
        return std::string("{\"path\": ") +
               json_quote(std::string("../../configs/") + it->name) +
               ", \"sha256\": " + json_quote(it->sha256) + "}";
    };
    std::ostringstream node;
    node << "{\n"
         << "  \"node_id\": " << json_quote(config_.node_id) << ",\n"
         << "  \"application\": " << json_quote(session_info_.application) << ",\n"
         << "  \"radio_backend\": " << json_quote(session_info_.radio_backend) << ",\n"
         << "  \"device_args_redacted\": " << json_quote(session_info_.device_args_redacted) << ",\n"
         << "  \"clock_source\": " << json_quote(session_info_.clock_source) << ",\n"
         << "  \"time_source\": " << json_quote(session_info_.time_source) << ",\n"
         << "  \"sample_rate_hz\": " << finite_number(session_info_.sample_rate_hz) << ",\n"
         << "  \"config_snapshots\": {\n"
         << "    \"BS.yaml\": " << snapshot_json("BS.yaml") << ",\n"
         << "    \"UE.yaml\": " << snapshot_json("UE.yaml") << "\n"
         << "  }\n"
         << "}\n";
    write_text_file(node_dir / "node.json", node.str());
    write_event(RecorderEvent{
        "recording_started",
        "",
        std::nullopt,
        std::nullopt,
        0,
        recorder_host_time_ns(),
    });
}

void RecorderManager::write_session_final(bool failed) {
    const RecorderStats current = stats();
    const bool has_drops =
        current.frames_not_submitted != 0 ||
        current.frames_dropped_queue_full != 0 ||
        current.events_dropped_queue_full != 0;
    const char* status = failed
        ? "failed"
        : (has_drops ? "complete_with_drops" : "complete");

    std::ostringstream manifest;
    manifest << "{\n"
             << "  \"schema\": " << json_quote(kDatasetSchema) << ",\n"
             << "  \"version\": " << json_quote(kDatasetVersion) << ",\n"
             << "  \"dataset_id\": " << json_quote(config_.dataset_id) << ",\n"
             << "  \"created_utc\": " << json_quote(created_utc_) << ",\n"
             << "  \"status\": " << json_quote(status) << ",\n"
             << "  \"endianness\": \"little\",\n"
             << "  \"complex_layout\": \"interleaved_iq\",\n"
             << "  \"grid_axis_order\": [\"subcarrier\", \"ofdm_symbol\"],\n"
             << "  \"git_commit\": " << json_quote(session_info_.git_commit) << ",\n"
             << "  \"git_dirty\": " << optional_bool_json(session_info_.git_dirty) << ",\n"
             << "  \"build_type\": " << json_quote(session_info_.build_type) << ",\n"
             << "  \"compiler\": " << json_quote(session_info_.compiler) << ",\n"
             << "  \"recorder_version\": " << json_quote(kRecorderVersion) << ",\n"
             << "  \"profile\": " << json_quote(to_string(config_.profile)) << ",\n"
             << "  \"start_trigger\": " << json_quote(to_string(config_.start_trigger)) << ",\n"
             << "  \"drop_policy\": " << json_quote(to_string(config_.drop_policy)) << ",\n"
             << "  \"pre_sync_capture\": {\"enabled\": "
             << (config_.capture_pre_sync_raw_iq ? "true" : "false")
             << ", \"start_batch\": " << config_.pre_sync_start_batch
             << ", \"max_batches\": " << config_.pre_sync_max_batches
             << ", \"batch_stride\": " << config_.pre_sync_batch_stride
             << ", \"stop_after_normal\": "
             << (config_.pre_sync_stop_after_normal ? "true" : "false")
             << "},\n"
             << "  \"nodes\": [" << json_quote(config_.node_id) << "]\n"
             << "}\n";
    replace_text_file_atomic(session_root_ / "dataset.json", manifest.str());

    std::ostringstream stats_json;
    stats_json << "{\n"
               << "  \"frames_considered\": " << current.frames_considered << ",\n"
               << "  \"frames_selected\": " << current.frames_selected << ",\n"
               << "  \"frames_accepted\": " << current.frames_accepted << ",\n"
               << "  \"frames_not_submitted\": "
               << current.frames_not_submitted << ",\n"
               << "  \"frames_committed\": " << current.frames_committed << ",\n"
               << "  \"frames_dropped_queue_full\": "
               << current.frames_dropped_queue_full << ",\n"
               << "  \"frames_rejected_filter\": " << current.frames_rejected_filter << ",\n"
               << "  \"pre_sync_batches_considered\": "
               << current.pre_sync_batches_considered << ",\n"
               << "  \"pre_sync_batches_selected\": "
               << current.pre_sync_batches_selected << ",\n"
               << "  \"writer_failures\": " << current.writer_failures << ",\n"
               << "  \"events_dropped_queue_full\": "
               << current.events_dropped_queue_full << ",\n"
               << "  \"bytes_written\": " << current.bytes_written << ",\n"
               << "  \"max_queue_depth\": " << current.max_queue_depth << ",\n"
               << "  \"average_write_latency_ms\": "
               << finite_number(current.average_write_latency_ms) << ",\n"
               << "  \"maximum_write_latency_ms\": "
               << finite_number(current.maximum_write_latency_ms) << "\n"
               << "}\n";
    replace_text_file_atomic(session_root_ / "recorder_stats.json", stats_json.str());
}

void RecorderManager::write_event(const RecorderEvent& event) {
    std::ostringstream row;
    row << "{\"event\": " << json_quote(event.event)
        << ", \"node_id\": " << json_quote(config_.node_id)
        << ", \"detail\": " << json_quote(event.detail)
        << ", \"local_capture_index\": " << optional_integer_json(event.local_capture_index)
        << ", \"air_frame_seq\": " << optional_integer_json(event.air_frame_seq)
        << ", \"generation\": " << event.generation
        << ", \"host_time_ns\": " << event.host_time_ns << "}";
    append_jsonl(session_root_ / "events.jsonl", row.str());
}

void RecorderManager::write_record(CaptureRecord& record) {
    if (record.ofdm.fft_size == 0 || record.ofdm.num_symbols == 0) {
        throw std::invalid_argument("capture record has invalid OFDM dimensions");
    }
    if (record.power_control_plan.has_value()) {
        power_control::require_valid_allocation_plan(
            *record.power_control_plan,
            record.ofdm.fft_size);
    }
    if (record.power_control_candidate.has_value()) {
        power_control::require_valid_allocation_plan(
            record.power_control_candidate->plan,
            record.ofdm.fft_size);
    }
    const std::uint64_t writer_sequence =
        writer_sequence_.fetch_add(1, std::memory_order_relaxed);
    const std::string role_name = capture_role_name(record);
    const std::string final_name = frame_name(record.identity.local_capture_index);
    std::ostringstream partial_suffix;
    partial_suffix << final_name << ".partial.writer"
                   << std::setw(9) << std::setfill('0') << writer_sequence;
    const std::filesystem::path frames_dir =
        session_root_ / "nodes" / config_.node_id / "roles" /
        role_name / "frames";
    const std::filesystem::path partial_dir = frames_dir / partial_suffix.str();
    const std::filesystem::path final_dir = frames_dir / final_name;
    std::filesystem::create_directories(frames_dir);
    if (std::filesystem::exists(final_dir) || std::filesystem::exists(partial_dir)) {
        throw std::runtime_error(
            "offline recorder frame transaction collision: " + final_dir.string());
    }
    std::filesystem::create_directory(partial_dir);

    std::vector<std::string> artifact_json;
    std::vector<std::string> artifact_names;
    auto add_artifact = [&](const std::string& name, const std::string& json) {
        artifact_names.push_back(name);
        artifact_json.push_back(json_quote(name) + ": " + json);
    };
    const auto one_dimensional = [](const char* path, const char* dtype, std::size_t count) {
        std::ostringstream json;
        json << "{\"path\": " << json_quote(path)
             << ", \"dtype\": " << json_quote(dtype)
             << ", \"shape\": [" << count << "]}";
        return json.str();
    };
    const std::size_t grid_count = record.ofdm.fft_size * record.ofdm.num_symbols;

    if (!record.artifacts.raw_iq.empty()) {
        const bool is_tx =
            record.role == CaptureRole::BsDownlinkTx ||
            record.role == CaptureRole::UeUplinkTx;
        const char* path = is_tx
            ? "tx_raw_iq.bin" : "rx_raw_iq.bin";
        const char* name = is_tx
            ? "tx_raw_iq" : "rx_raw_iq";
        BinaryWriter::write_complex64_iq_le(
            partial_dir / path,
            record.artifacts.raw_iq.data(),
            record.artifacts.raw_iq.size());
        std::ostringstream json;
        const std::string raw_stage = !record.raw_iq_stage.empty()
            ? record.raw_iq_stage
            : (is_tx ? "post_ifft_cp" : "aligned_rx");
        json << "{\"path\": " << json_quote(path)
             << ", \"dtype\": \"<f4-iq-interleaved\""
             << ", \"shape\": [" << record.artifacts.raw_iq.size() * 2U << "]"
             << ", \"sample_count\": " << record.artifacts.raw_iq.size()
             << ", \"sample_rate_hz\": " << finite_number(record.ofdm.sample_rate_hz)
             << ", \"contains_cp\": " << (record.contains_cp ? "true" : "false")
             << ", \"contains_full_frame\": "
             << (record.contains_full_frame ? "true" : "false")
             << ", \"contains_full_duplex_period\": "
             << (record.contains_full_duplex_period ? "true" : "false")
             << ", \"digital_scale\": " << finite_number(record.digital_scale)
             << ", \"stage\": " << json_quote(raw_stage)
             << "}";
        add_artifact(name, json.str());
    }

    auto write_grid = [&](const char* name,
                          const char* path,
                          const std::vector<std::complex<float>>& values,
                          const char* stage) {
        if (values.empty()) return;
        if (values.size() != grid_count) {
            throw std::invalid_argument(std::string(name) + " size does not match OFDM dimensions");
        }
        NpyWriter::write_complex64_grid_symbol_major(
            partial_dir / path,
            values.data(),
            record.ofdm.num_symbols,
            record.ofdm.fft_size);
        std::ostringstream json;
        json << "{\"path\": " << json_quote(path)
             << ", \"dtype\": \"<c8\", \"shape\": ["
             << record.ofdm.fft_size << ", " << record.ofdm.num_symbols
             << "], \"axes\": [\"subcarrier\", \"ofdm_symbol\"]"
             << ", \"fft_index_order\": \"native\", \"stage\": " << json_quote(stage) << "}";
        add_artifact(name, json.str());
    };
    write_grid(
        "tx_symbol_grid",
        "tx_symbol_grid.npy",
        record.artifacts.tx_symbol_grid,
        "post_resource_mapping_pre_ifft");
    write_grid(
        "rx_symbol_grid",
        "rx_symbol_grid.npy",
        record.artifacts.rx_symbol_grid,
        "post_fft_pre_equalizer");
    write_grid(
        "rx_equalized_grid",
        "rx_equalized_grid.npy",
        record.artifacts.rx_equalized_grid,
        "post_equalizer");

    if (record.power_control_candidate.has_value()) {
        const auto& candidate = *record.power_control_candidate;
        const auto write_optimizer_csi = [&](const char* name,
                                             const char* path,
                                             const std::vector<double>& values,
                                             const char* source) {
            if (values.empty()) return;
            if (values.size() != record.ofdm.fft_size) {
                throw std::invalid_argument(
                    std::string(name) + " size does not match fft_size");
            }
            NpyWriter::write_float64(
                partial_dir / path,
                values.data(),
                values.size(),
                {values.size()});
            std::ostringstream json;
            json << "{\"path\": " << json_quote(path)
                 << ", \"dtype\": \"<f8\", \"shape\": ["
                 << values.size()
                 << "], \"axes\": [\"subcarrier\"], "
                 << "\"fft_index_order\": \"native\", \"source\": "
                 << json_quote(source) << "}";
            add_artifact(name, json.str());
        };
        write_optimizer_csi(
            "power_control_communication_csi",
            "power_control_communication_csi.npy",
            candidate.communication_power_gains,
            "bs_uplink_reciprocal_csi");
        write_optimizer_csi(
            "power_control_monostatic_csi",
            "power_control_monostatic_csi.npy",
            candidate.monostatic_power_gains,
            "post_channel_estimate_post_calibration_pre_mti");
    }

    if (!record.artifacts.tx_resource_type.empty()) {
        const auto canonical = transpose_u8_grid(
            record.artifacts.tx_resource_type,
            record.ofdm.num_symbols,
            record.ofdm.fft_size);
        NpyWriter::write_uint8(
            partial_dir / "tx_resource_type.npy",
            canonical.data(),
            canonical.size(),
            {record.ofdm.fft_size, record.ofdm.num_symbols});
        std::ostringstream json;
        json << "{\"path\": \"tx_resource_type.npy\", \"dtype\": \"|u1\", \"shape\": ["
             << record.ofdm.fft_size << ", " << record.ofdm.num_symbols
             << "], \"axes\": [\"subcarrier\", \"ofdm_symbol\"], \"stage\": \"resource_map\"}";
        add_artifact("tx_resource_type", json.str());
    }

    if (!record.artifacts.tx_payload.empty()) {
        BinaryWriter::write_bytes(
            partial_dir / "tx_payload.bin",
            record.artifacts.tx_payload.data(),
            record.artifacts.tx_payload.size());
        add_artifact(
            "tx_payload",
            one_dimensional("tx_payload.bin", "|u1", record.artifacts.tx_payload.size()));
    }
    if (!record.artifacts.decoded_payload.empty()) {
        BinaryWriter::write_bytes(
            partial_dir / "decoded_payload.bin",
            record.artifacts.decoded_payload.data(),
            record.artifacts.decoded_payload.size());
        add_artifact(
            "decoded_payload",
            one_dimensional(
                "decoded_payload.bin", "|u1", record.artifacts.decoded_payload.size()));
    }
    if (!record.artifacts.tx_information_bits.empty()) {
        BinaryWriter::write_bits_u8(
            partial_dir / "tx_bits.bin",
            record.artifacts.tx_information_bits.data(),
            record.artifacts.tx_information_bits.size());
        add_artifact(
            "tx_bits",
            one_dimensional("tx_bits.bin", "|u1", record.artifacts.tx_information_bits.size()));
    }
    if (!record.artifacts.tx_coded_bits.empty()) {
        BinaryWriter::write_bits_u8(
            partial_dir / "tx_coded_bits.bin",
            record.artifacts.tx_coded_bits.data(),
            record.artifacts.tx_coded_bits.size());
        add_artifact(
            "tx_coded_bits",
            one_dimensional(
                "tx_coded_bits.bin", "|u1", record.artifacts.tx_coded_bits.size()));
    }
    if (!record.artifacts.tx_qpsk_indices.empty()) {
        NpyWriter::write_uint8(
            partial_dir / "tx_qpsk_indices.npy",
            record.artifacts.tx_qpsk_indices.data(),
            record.artifacts.tx_qpsk_indices.size(),
            {record.artifacts.tx_qpsk_indices.size()});
        add_artifact(
            "tx_qpsk_indices",
            one_dimensional(
                "tx_qpsk_indices.npy", "|u1", record.artifacts.tx_qpsk_indices.size()));
    }

    if (!record.artifacts.channel_est.empty()) {
        std::vector<std::size_t> shape;
        std::string axes;
        if (record.artifacts.channel_anchor_count > 1) {
            if (record.artifacts.channel_est.size() !=
                record.artifacts.channel_anchor_count * record.ofdm.fft_size) {
                throw std::invalid_argument("channel anchor data size mismatch");
            }
            shape = {record.artifacts.channel_anchor_count, record.ofdm.fft_size};
            axes = "[\"anchor\", \"subcarrier\"]";
        } else {
            if (record.artifacts.channel_est.size() != record.ofdm.fft_size) {
                throw std::invalid_argument("channel estimate size mismatch");
            }
            shape = {record.ofdm.fft_size};
            axes = "[\"subcarrier\"]";
        }
        NpyWriter::write_complex64(
            partial_dir / "channel_est.npy",
            record.artifacts.channel_est.data(),
            record.artifacts.channel_est.size(),
            shape);
        std::ostringstream json;
        json << "{\"path\": \"channel_est.npy\", \"dtype\": \"<c8\", \"shape\": [";
        for (std::size_t i = 0; i < shape.size(); ++i) {
            if (i != 0) json << ", ";
            json << shape[i];
        }
        json << "], \"axes\": " << axes
             << ", \"estimator\": " << json_quote(record.channel_estimator)
             << ", \"stage\": " << json_quote(record.channel_stage)
             << ", \"fft_index_order\": \"native\", \"calibration_applied\": "
             << (record.channel_calibration_applied ? "true" : "false") << "}";
        add_artifact("channel_est", json.str());
    }
    if (!record.artifacts.channel_anchor_symbols.empty()) {
        NpyWriter::write_int32(
            partial_dir / "channel_anchor_symbols.npy",
            record.artifacts.channel_anchor_symbols.data(),
            record.artifacts.channel_anchor_symbols.size(),
            {record.artifacts.channel_anchor_symbols.size()});
        add_artifact(
            "channel_anchor_symbols",
            one_dimensional(
                "channel_anchor_symbols.npy",
                "<i4",
                record.artifacts.channel_anchor_symbols.size()));
    }
    if (!record.artifacts.llr.empty()) {
        NpyWriter::write_float32(
            partial_dir / "llr.npy",
            record.artifacts.llr.data(),
            record.artifacts.llr.size(),
            {record.artifacts.llr.size()});
        std::ostringstream json;
        json << "{\"path\": \"llr.npy\", \"dtype\": \"<f4\", \"shape\": ["
             << record.artifacts.llr.size()
             << "], \"llr_convention\": \"positive_is_bit_0\""
             << ", \"bit_order\": \"payload_resource_then_iq\""
             << ", \"scale\": " << finite_number(record.llr_scale)
             << ", \"noise_variance\": " << finite_number(record.llr_noise_variance)
             << ", \"resource_order\": \"ofdm_symbol_then_subcarrier\"}";
        add_artifact("llr", json.str());
    }
    if (!record.artifacts.llr_i16.empty()) {
        NpyWriter::write_int16(
            partial_dir / "llr_i16.npy",
            record.artifacts.llr_i16.data(),
            record.artifacts.llr_i16.size(),
            {record.artifacts.llr_i16.size()});
        std::ostringstream json;
        json << "{\"path\": \"llr_i16.npy\", \"dtype\": \"<i2\", \"shape\": ["
             << record.artifacts.llr_i16.size()
             << "], \"llr_convention\": \"positive_is_bit_0\""
             << ", \"bit_order\": \"payload_resource_then_iq\""
             << ", \"scale\": " << finite_number(record.llr_scale)
             << ", \"noise_variance\": " << finite_number(record.llr_noise_variance)
             << ", \"resource_order\": \"ofdm_symbol_then_subcarrier\"}";
        add_artifact("llr_i16", json.str());
    }

    if (!record.artifacts.sensing_channel_pre_mti.empty()) {
        const std::size_t rows = record.sensing.symbol_count;
        const std::size_t cols = record.sensing.range_fft_size;
        if (rows == 0 || cols == 0 ||
            record.artifacts.sensing_channel_pre_mti.size() != rows * cols) {
            throw std::invalid_argument(
                "sensing pre-MTI channel size does not match sensing dimensions");
        }
        NpyWriter::write_complex64(
            partial_dir / "sensing_channel_pre_mti.npy",
            record.artifacts.sensing_channel_pre_mti.data(),
            record.artifacts.sensing_channel_pre_mti.size(),
            {rows, cols});
        std::ostringstream json;
        json << "{\"path\": \"sensing_channel_pre_mti.npy\", "
             << "\"dtype\": \"<c8\", \"shape\": [" << rows << ", " << cols
             << "], \"axes\": [\"slow_time\", \"subcarrier_or_zero_pad\"], "
             << "\"stage\": \"post_channel_estimate_post_calibration_pre_mti\", "
             << "\"fft_index_order\": \"shifted\"}";
        add_artifact("sensing_channel_pre_mti", json.str());
    }

    if (record.artifacts.post_mti_is_pre || !record.artifacts.sensing_channel_post_mti.empty()) {
        const auto& post = record.artifacts.post_mti_is_pre ?
            record.artifacts.sensing_channel_pre_mti : record.artifacts.sensing_channel_post_mti;
        const std::size_t rows = record.sensing.symbol_count;
        const std::size_t cols = record.sensing.range_fft_size;
        if (!rows || !cols || post.size() != rows * cols)
            throw std::invalid_argument("sensing post-MTI channel size does not match sensing dimensions");
        const auto path = partial_dir / "sensing_channel_post_mti.npy";
        std::error_code ec;
        if (record.artifacts.post_mti_is_pre)
            std::filesystem::create_hard_link(partial_dir / "sensing_channel_pre_mti.npy", path, ec);
        if (!record.artifacts.post_mti_is_pre || ec)
            NpyWriter::write_complex64(path, post.data(), post.size(), {rows, cols});
        std::ostringstream json;
        json << "{\"path\": \"sensing_channel_post_mti.npy\", "
             << "\"dtype\": \"<c8\", \"shape\": [" << rows << ", " << cols
             << "], \"axes\": [\"slow_time\", \"subcarrier_or_zero_pad\"], "
             << "\"stage\": \"post_channel_estimate_post_calibration_post_mti\", "
             << "\"fft_index_order\": \"shifted\"}";
        add_artifact("sensing_channel_post_mti", json.str());
    }

    if (!record.artifacts.rd_complex.empty()) {
        const std::size_t rows = record.sensing.doppler_fft_size;
        const std::size_t cols = record.sensing.range_fft_size;
        if (rows == 0 || cols == 0 ||
            record.artifacts.rd_complex.size() != rows * cols) {
            throw std::invalid_argument(
                "runtime RD size does not match sensing Doppler/range dimensions");
        }
        NpyWriter::write_complex64(
            partial_dir / "rd_complex.npy",
            record.artifacts.rd_complex.data(),
            record.artifacts.rd_complex.size(),
            {rows, cols});
        std::ostringstream json;
        json << "{\"path\": \"rd_complex.npy\", \"dtype\": \"<c8\", \"shape\": ["
             << rows << ", " << cols
             << "], \"axes\": [\"doppler_bin\", \"range_bin\"], "
             << "\"stage\": \"runtime_post_mti_post_window_range_ifft_doppler_fft\", "
             << "\"doppler_order\": \"native\"}";
        add_artifact("rd_complex", json.str());
    }

    auto snapshot_entry = [&](const char* name) {
        const auto it = std::find_if(
            snapshots_.begin(), snapshots_.end(), [&](const Snapshot& snapshot) {
                return snapshot.name == name;
            });
        if (it == snapshots_.end()) {
            return std::string("{\"path\": null, \"sha256\": null}");
        }
        // The immutable bytes already live below DatasetRoot/configs. Point
        // every frame at that portable session-level copy instead of creating
        // one hard link (or a full fallback copy on hgfs) per frame.
        const std::filesystem::path source = session_root_ / "configs" / it->name;
        const std::filesystem::path relative = source.lexically_relative(partial_dir);
        if (relative.empty()) {
            throw std::runtime_error("failed to make config snapshot path relative to frame");
        }
        return std::string("{\"path\": ") +
               json_quote(relative.generic_string()) +
               ", \"sha256\": " + json_quote(it->sha256) + "}";
    };
    const std::string bs_snapshot = snapshot_entry("BS.yaml");
    const std::string ue_snapshot = snapshot_entry("UE.yaml");

    std::string power_control_json;
    if (record.power_control_plan.has_value()) {
        power_control_json = allocation_plan_json(
            "power_control", *record.power_control_plan);
    }
    if (record.power_control_candidate.has_value()) {
        const auto& candidate = *record.power_control_candidate;
        std::ostringstream extra;
        extra << "    \"phase_contract\": "
              << json_quote(power_control::kPowerControlPhase3Contract)
              << ",\n"
              << "    \"status\": " << json_quote(candidate.status) << ",\n"
              << "    \"source\": " << json_quote(candidate.source) << ",\n"
              << "    \"source_air_frame\": "
              << candidate.source_air_frame << ",\n"
              << "    \"csi_observations\": "
              << candidate.csi_observations << ",\n"
              << "    \"csi_raw_mean_gain\": "
              << finite_number(candidate.csi_raw_mean_gain) << ",\n"
              << "    \"csi_raw_minimum_gain\": "
              << finite_number(candidate.csi_raw_minimum_gain) << ",\n"
              << "    \"csi_raw_maximum_gain\": "
              << finite_number(candidate.csi_raw_maximum_gain) << ",\n"
              << "    \"csi_normalized_mean_gain\": "
              << finite_number(candidate.csi_normalized_mean_gain) << ",\n"
              << "    \"matched_filter_metric\": "
              << finite_number(candidate.matched_filter_metric) << ",\n"
              << "    \"reciprocal_filter_metric\": "
              << finite_number(candidate.reciprocal_filter_metric) << ",\n"
              << "    \"communication_ber_enforced\": " << (candidate.communication_ber_enforced ? "true" : "false") << ",\n"
              << "    \"communication_csi_source\": \"" << json_escape(candidate.communication_csi_source) << "\",\n"
              << "    \"communication_measurement_frame\": " << candidate.communication_measurement_frame << ",\n"
              << "    \"communication_measured_plan_id\": " << candidate.communication_measured_plan_id << ",\n"
              << "    \"communication_feedback_token\": " << candidate.communication_feedback_token << ",\n"
              << "    \"communication_measurement_noise\": " << finite_number(candidate.communication_measurement_noise) << ",\n"
              << "    \"communication_rx_gain_db\": " << finite_number(candidate.communication_rx_gain_db) << ",\n"
              << "    \"communication_tx_gain_db\": " << finite_number(candidate.communication_tx_gain_db) << ",\n"
              << "    \"communication_candidate_scale_floor\": " << finite_number(candidate.communication_candidate_scale_floor) << ",\n"
              << "    \"objective_model\": \"" << json_escape(candidate.objective_model) << "\",\n"
              << "    \"allocated_subcarrier_count\": " << candidate.allocated_subcarrier_count << ",\n"
              << "    \"coherent_variance_factor\": " << finite_number(candidate.coherent_variance_factor) << ",\n"
              << "    \"sensing_noise\": " << finite_number(candidate.sensing_noise) << ",\n"
              << "    \"metric_tx_reference_scale\": " << finite_number(candidate.metric_tx_reference_scale) << ",\n"
              << "    \"channel_weighted_sensing_metric\": "
              << finite_number(candidate.channel_weighted_sensing_metric)
              << ",\n"
              << "    \"joint_csi_age_frames\": "
              << candidate.joint_csi_age_frames << ",\n";
        if (candidate.monostatic_source_air_frame.has_value()) {
            extra << "    \"monostatic_source_air_frame\": "
                  << *candidate.monostatic_source_air_frame << ",\n"
                  << "    \"monostatic_csi_observations\": "
                  << candidate.monostatic_csi_observations << ",\n"
                  << "    \"monostatic_csi_raw_mean_gain\": "
                  << finite_number(candidate.monostatic_csi_raw_mean_gain)
                  << ",\n"
                  << "    \"monostatic_csi_raw_minimum_gain\": "
                  << finite_number(candidate.monostatic_csi_raw_minimum_gain)
                  << ",\n"
                  << "    \"monostatic_csi_raw_maximum_gain\": "
                  << finite_number(candidate.monostatic_csi_raw_maximum_gain)
                  << ",\n"
                  << "    \"monostatic_csi_normalized_mean_gain\": "
                  << finite_number(
                        candidate.monostatic_csi_normalized_mean_gain)
                  << ",\n";
        }
        power_control_json += allocation_plan_json(
            "power_control_candidate", candidate.plan, extra.str());
    }

    std::ostringstream metadata;
    metadata << "{\n"
             << "  \"schema\": " << json_quote(kFrameSchema) << ",\n"
             << "  \"version\": " << json_quote(kFrameVersion) << ",\n"
             << "  \"status\": \"complete\",\n"
             << "  \"dataset_id\": " << json_quote(config_.dataset_id) << ",\n"
             << "  \"node_id\": " << json_quote(config_.node_id) << ",\n"
             << "  \"role\": " << json_quote(role_name) << ",\n"
             << "  \"link_direction\": " << json_quote(link_direction(record.role)) << ",\n"
             << "  \"record_kind\": " << json_quote(to_string(record.kind)) << ",\n"
             << "  \"local_capture_index\": " << record.identity.local_capture_index << ",\n"
             << "  \"tx_mean_sample_power\": " << (record.tx_mean_sample_power ? finite_number(*record.tx_mean_sample_power) : "null") << ",\n"
             << "  \"tx_peak_sample_power\": " << (record.tx_peak_sample_power ? finite_number(*record.tx_peak_sample_power) : "null") << ",\n"
             << "  \"identity\": {\n"
             << "    \"air_frame_seq\": "
             << optional_integer_json(record.identity.air_frame_seq) << ",\n"
             << "    \"frame_start_symbol_index\": "
             << optional_integer_json(record.identity.frame_start_symbol_index) << ",\n"
             << "    \"radio_time_ns\": "
             << optional_integer_json(record.identity.radio_time_ns) << ",\n"
             << "    \"first_sample_index\": "
             << optional_integer_json(record.identity.first_sample_index) << ",\n"
             << "    \"generation\": " << record.identity.generation << ",\n"
             << "    \"host_time_ns\": " << record.identity.host_time_ns << "\n"
             << "  },\n"
             << "  \"ofdm\": {\n"
             << "    \"fft_size\": " << record.ofdm.fft_size << ",\n"
             << "    \"cp_length\": " << record.ofdm.cp_length << ",\n"
             << "    \"num_symbols\": " << record.ofdm.num_symbols << ",\n"
             << "    \"sync_pos\": " << record.ofdm.sync_pos << ",\n"
             << "    \"sample_rate_hz\": " << finite_number(record.ofdm.sample_rate_hz) << ",\n"
             << "    \"bandwidth_hz\": " << finite_number(record.ofdm.bandwidth_hz) << ",\n"
             << "    \"fft_index_order\": \"native\"\n"
             << "  },\n"
             << "  \"rf\": {\n"
             << "    \"center_frequency_hz\": "
             << finite_number(record.rf.center_frequency_hz) << ",\n"
             << "    \"tx_gain_db\": " << finite_number(record.rf.tx_gain_db) << ",\n"
             << "    \"rx_gain_db\": " << finite_number(record.rf.rx_gain_db) << ",\n"
             << "    \"clock_source\": " << json_quote(record.rf.clock_source) << ",\n"
             << "    \"time_source\": " << json_quote(record.rf.time_source) << ",\n"
             << "    \"rx_antenna\": "
             << (record.rf.rx_antenna.empty()
                     ? "null" : json_quote(record.rf.rx_antenna)) << "\n"
             << "  },\n"
             << "  \"waveform\": {\"modulation\": "
             << (record.power_control_plan.has_value()
                     ? "\"per_subcarrier\"" : "\"QPSK\"")
             << ", \"channel_code\": \"LDPC\", "
             << "\"duplex_mode\": " << json_quote(record.rf.duplex_mode) << "},\n"
             << power_control_json
             << "  \"provenance\": {\n"
             << "    \"tx_grid_source\": "
             << (!record.artifacts.tx_symbol_grid.empty()
                     ? "\"transmitter_ground_truth\"" : "null")
             << ",\n"
             << "    \"rx_grid_stage\": "
             << (record.rx_grid_stage.empty() ? "null" : json_quote(record.rx_grid_stage))
             << ",\n"
             << "    \"channel_stage\": "
             << (record.channel_stage.empty() ? "null" : json_quote(record.channel_stage))
             << "\n"
             << "  },\n"
             << "  \"ground_truth_provenance\": {\"tx_grid_source\": "
             << (!record.artifacts.tx_symbol_grid.empty()
                     ? "\"transmitter_ground_truth\"" : "null")
             << "},\n"
             << "  \"tx_send_complete\": "
             << (record.tx_send_complete ? "true" : "false") << ",\n"
             << "  \"duplex_period\": {\"active_window_offset_samples\": "
             << record.active_window_offset_samples
             << ", \"active_window_sample_count\": "
             << record.active_window_sample_count
             << ", \"timing_advance_samples\": "
             << optional_integer_json(record.timing_advance_samples)
             << ", \"rx_alignment_shift_samples\": "
             << optional_integer_json(record.rx_alignment_shift_samples)
             << ", \"waveform_enabled\": "
             << (record.waveform_enabled.has_value()
                     ? (*record.waveform_enabled ? "true" : "false")
                     : "null")
             << ", \"idle_waveform\": "
             << (record.idle_waveform.empty()
                     ? "null" : json_quote(record.idle_waveform))
             << "},\n";
    if (record.clock_tracking_enabled) {
        metadata << "  \"clock_tracking\": {\"cfo_removed_hz\": "
                 << finite_number(record.clock_cfo_removed_hz)
                 << ", \"sro_ppm\": " << finite_number(record.clock_sro_ppm)
                 << ", \"source_advance_samples\": " << finite_number(record.clock_advance_samples)
                 << ", \"timestamp_domain\": \"raw_receiver_clock\"},\n";
    }
    if (!record.stream.state.empty()) {
        metadata << "  \"stream\": {\n"
                 << "    \"source_stream_index\": "
                 << record.stream.source_stream_index << ",\n"
                 << "    \"state\": " << json_quote(record.stream.state) << ",\n"
                 << "    \"requested_sample_count\": "
                 << record.stream.requested_sample_count << ",\n"
                 << "    \"transferred_sample_count\": "
                 << record.stream.transferred_sample_count << ",\n"
                 << "    \"call_count\": " << record.stream.call_count << ",\n"
                 << "    \"metadata_entries_dropped\": "
                 << record.stream.metadata_entries_dropped << ",\n"
                 << "    \"complete\": "
                 << (record.stream.complete ? "true" : "false") << ",\n"
                 << "    \"stale_generation\": "
                 << (record.stream.stale_generation ? "true" : "false") << ",\n"
                 << "    \"chunks\": [";
        for (std::size_t i = 0; i < record.stream.chunks.size(); ++i) {
            const auto& chunk = record.stream.chunks[i];
            if (i != 0) metadata << ", ";
            metadata << "{\"destination_sample_offset\": "
                     << chunk.destination_sample_offset
                     << ", \"requested_sample_count\": "
                     << chunk.requested_sample_count
                     << ", \"transferred_sample_count\": "
                     << chunk.transferred_sample_count
                     << ", \"radio_time_ns\": " << chunk.radio_time_ns
                     << ", \"host_time_ns\": " << chunk.host_time_ns
                     << ", \"error_code\": " << json_quote(chunk.error_code)
                     << ", \"has_time_spec\": "
                     << (chunk.has_time_spec ? "true" : "false")
                     << ", \"start_of_burst\": "
                     << (chunk.start_of_burst ? "true" : "false")
                     << ", \"end_of_burst\": "
                     << (chunk.end_of_burst ? "true" : "false")
                     << ", \"more_fragments\": "
                     << (chunk.more_fragments ? "true" : "false")
                     << ", \"fragment_offset\": " << chunk.fragment_offset
                     << ", \"out_of_sequence\": "
                     << (chunk.out_of_sequence ? "true" : "false") << "}";
        }
        metadata << "]\n  },\n";
    }
    if (record.kind == CaptureKind::SyncSearchBatch) {
        metadata << "  \"sync_search\": {\n"
                 << "    \"evaluated\": "
                 << (record.sync_search.evaluated ? "true" : "false") << ",\n"
                 << "    \"sync_found\": "
                 << (record.sync_search.sync_found ? "true" : "false") << ",\n"
                 << "    \"secondary_sync_enabled\": "
                 << (record.sync_search.secondary_sync_enabled ? "true" : "false") << ",\n"
                 << "    \"secondary_sync_used\": "
                 << (record.sync_search.secondary_sync_used ? "true" : "false") << ",\n"
                 << "    \"cfo_training_enabled\": "
                 << (record.sync_search.cfo_training_enabled ? "true" : "false") << ",\n"
                 << "    \"zc_root\": " << record.sync_search.zc_root << ",\n"
                 << "    \"cfo_training_period_samples\": "
                 << record.sync_search.cfo_training_period_samples << ",\n"
                 << "    \"zc_position_samples\": "
                 << record.sync_search.zc_position_samples << ",\n"
                 << "    \"zc_peak_power\": "
                 << finite_number(record.sync_search.zc_peak_power) << ",\n"
                 << "    \"zc_average_power\": "
                 << finite_number(record.sync_search.zc_average_power) << ",\n"
                 << "    \"zc_peak_to_average\": "
                 << finite_number(record.sync_search.zc_peak_to_average) << ",\n"
                 << "    \"zc_peak_to_average_db\": "
                 << finite_number(record.sync_search.zc_peak_to_average_db) << ",\n"
                 << "    \"zc_threshold_ratio\": "
                 << finite_number(record.sync_search.zc_threshold_ratio) << ",\n"
                 << "    \"secondary_sync_metric\": "
                 << finite_number(record.sync_search.secondary_sync_metric) << ",\n"
                 << "    \"cfo_training_metric\": "
                 << finite_number(record.sync_search.cfo_training_metric) << ",\n"
                 << "    \"cfo_valid\": "
                 << (record.sync_search.cfo_valid ? "true" : "false") << ",\n"
                 << "    \"cfo_hz\": "
                 << finite_number(record.sync_search.cfo_hz) << ",\n"
                 << "    \"available_symbols\": "
                 << record.sync_search.available_symbols << ",\n"
                 << "    \"alignment_scheduled\": "
                 << (record.sync_search.alignment_scheduled ? "true" : "false") << ",\n"
                 << "    \"alignment_samples\": "
                 << record.sync_search.alignment_samples << "\n"
                 << "  },\n";
    }
    metadata << "  \"configs\": {\n"
             << "    \"BS.yaml\": " << bs_snapshot << ",\n"
             << "    \"UE.yaml\": " << ue_snapshot << "\n"
             << "  },\n"
             << "  \"tx_packets\": [";
    for (std::size_t i = 0; i < record.artifacts.tx_packets.size(); ++i) {
        const auto& packet = record.artifacts.tx_packets[i];
        if (i != 0) metadata << ", ";
        metadata << "{\"packet_sequence\": " << packet.packet_sequence
                 << ", \"flags\": " << static_cast<unsigned int>(packet.flags)
                 << ", \"payload_offset\": " << packet.payload_offset
                 << ", \"payload_size\": " << packet.payload_size
                 << ", \"information_bit_offset\": " << packet.information_bit_offset
                 << ", \"information_bit_count\": " << packet.information_bit_count
                 << ", \"coded_bit_offset\": " << packet.coded_bit_offset
                 << ", \"coded_bit_count\": " << packet.coded_bit_count
                 << ", \"qpsk_offset\": " << packet.qpsk_offset
                 << ", \"qpsk_count\": " << packet.qpsk_count << "}";
    }
    metadata << "],\n";
    metadata << "  \"rx_packets\": [";
    for (std::size_t i = 0; i < record.artifacts.rx_packets.size(); ++i) {
        const auto& packet = record.artifacts.rx_packets[i];
        if (i != 0) metadata << ", ";
        metadata << "{\"packet_sequence\": " << packet.packet_sequence
                 << ", \"flags\": " << static_cast<unsigned int>(packet.flags)
                 << ", \"payload_offset\": " << packet.payload_offset
                 << ", \"payload_size\": " << packet.payload_size << "}";
    }
    metadata << "],\n";
    if (record.kind == CaptureKind::SensingBatch ||
        record.kind == CaptureKind::PairedRadioFrame) {
        metadata << "  \"sensing\": {\n"
                 << "    \"mode\": " << json_quote(record.sensing.mode) << ",\n"
                 << "    \"receiver\": " << json_quote(record.sensing.receiver) << ",\n"
                 << "    \"logical_channel_id\": "
                 << optional_integer_json(record.logical_channel_id) << ",\n"
                 << "    \"symbol_count\": " << record.sensing.symbol_count << ",\n"
                 << "    \"symbol_stride\": " << record.sensing.symbol_stride << ",\n"
                 << "    \"range_fft_size\": " << record.sensing.range_fft_size << ",\n"
                 << "    \"doppler_fft_size\": " << record.sensing.doppler_fft_size << ",\n"
                 << "    \"range_window\": " << json_quote(record.sensing.range_window) << ",\n"
                 << "    \"doppler_window\": " << json_quote(record.sensing.doppler_window) << ",\n"
                 << "    \"fft_shift_convention\": "
                 << json_quote(record.sensing.fft_shift_convention) << ",\n"
                 << "    \"range_reference_bin\": "
                 << record.sensing.range_reference_bin << ",\n"
                 << "    \"range_reference\": "
                 << json_quote(record.sensing.range_reference) << ",\n"
                 << "    \"mti_enabled\": "
                 << (record.sensing.mti_enabled ? "true" : "false") << ",\n"
                 << "    \"tx_reference_scale\": "
                 << finite_number(record.sensing.tx_reference_scale) << ",\n"
                 << "    \"tx_backoff_compensated\": "
                 << (record.sensing.tx_backoff_compensated ? "true" : "false") << ",\n"
                 << "    \"mti_initialization\": "
                 << json_quote(record.sensing.mti_initialization) << ",\n"
                 << "    \"selected_symbol_indices\": [";
        for (std::size_t i = 0; i < record.sensing.selected_symbol_indices.size(); ++i) {
            if (i != 0) metadata << ", ";
            metadata << record.sensing.selected_symbol_indices[i];
        }
        metadata << "],\n"
                 << "    \"selected_subcarrier_indices\": [";
        for (std::size_t i = 0; i < record.sensing.selected_subcarrier_indices.size(); ++i) {
            if (i != 0) metadata << ", ";
            metadata << record.sensing.selected_subcarrier_indices[i];
        }
        metadata << "],\n"
                 << "    \"calibration\": {\"applied\": "
                 << (record.sensing.calibration_applied ? "true" : "false")
                 << ", \"file\": "
                 << (record.sensing.calibration_file.empty()
                         ? "null" : json_quote(record.sensing.calibration_file))
                 << ", \"sha256\": "
                 << (record.sensing.calibration_sha256.empty()
                         ? "null" : json_quote(record.sensing.calibration_sha256))
                 << "}\n"
                 << "  },\n";
    }
    metadata
             << "  \"artifacts\": {\n";
    for (std::size_t i = 0; i < artifact_json.size(); ++i) {
        metadata << "    " << artifact_json[i];
        if (i + 1U != artifact_json.size()) metadata << ',';
        metadata << '\n';
    }
    metadata << "  },\n"
             << "  \"build\": {\"git_commit\": " << json_quote(session_info_.git_commit)
             << ", \"build_type\": " << json_quote(session_info_.build_type)
             << ", \"recorder_version\": " << json_quote(kRecorderVersion) << "}\n"
             << "}\n";
    write_text_file(partial_dir / "metadata.json", metadata.str());

    std::error_code rename_error;
    std::filesystem::rename(partial_dir, final_dir, rename_error);
    if (rename_error) {
        throw std::runtime_error(
            "failed to commit offline recorder frame transaction: " +
            rename_error.message());
    }
    const std::uint64_t frame_bytes = directory_bytes(final_dir);
    bytes_written_.fetch_add(frame_bytes, std::memory_order_relaxed);

    const std::filesystem::path relative =
        std::filesystem::relative(final_dir, session_root_);
    std::ostringstream index;
    index << "{\"node_id\": " << json_quote(config_.node_id)
          << ", \"role\": " << json_quote(role_name)
          << ", \"local_capture_index\": " << record.identity.local_capture_index
          << ", \"record_kind\": " << json_quote(to_string(record.kind))
          << ", \"path\": " << json_quote(relative.generic_string())
          << ", \"radio_time_ns\": " << optional_integer_json(record.identity.radio_time_ns)
          << ", \"air_frame_seq\": " << optional_integer_json(record.identity.air_frame_seq)
          << ", \"generation\": " << record.identity.generation
          << ", \"status\": \"complete\""
          << ", \"bytes\": " << frame_bytes
          << ", \"artifacts\": [";
    for (std::size_t i = 0; i < artifact_names.size(); ++i) {
        if (i != 0) index << ", ";
        index << json_quote(artifact_names[i]);
    }
    index << "], \"committed_utc\": " << json_quote(utc_now()) << "}";
    append_jsonl(session_root_ / "index.jsonl", index.str());
}

}  // namespace openisac::offline
