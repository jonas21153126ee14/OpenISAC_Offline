#include <uhd/utils/safe_main.hpp>  // UHD_SAFE_MAIN entry macro only
#include <fftw3.h>
#include <algorithm>
#include <array>
#include <iostream>
#include <vector>
#include <complex>
#include <cmath>
#include <atomic>
#include <csignal>
#include <random>
#include <omp.h>
#include <fstream>
#include <iomanip>
#include <mutex>
#include <deque>
#include <cerrno>
#include <cstring>
#include <sys/socket.h>
#include <sys/mman.h>
#include <arpa/inet.h>
#include <unistd.h>
#include <Common.hpp>
#include "power_control/TxPowerNormalization.hpp"
#include "LDPCCodec.hpp"
#include "UplinkRxEngine.hpp"
#include "OFDMCore.hpp"
#include "SensingChannel.hpp"
#include "SharedTddRx.hpp"
#include "TimedBsRx.hpp"
#include "BBoxLiteBridge.hpp"
#include "IdleTxFallback.hpp"
#include "RadioBackend.hpp"
#include "offline/RecorderManager.hpp"
#include <functional>
#include <unordered_map>
#include <memory>
#include <filesystem>
#include <numeric>
#include <sstream>

// Type aliases are now defined in Common.hpp

static std::atomic<bool> stop_signal{false};

namespace {

std::string power_control_allocation_summary(
    const openisac::power_control::AllocationPlan& wire,
    const std::vector<std::size_t>& payload)
{
    // Pilot and null bins contain wire placeholders, not selected data.
    auto plan = wire;
    if (!payload.empty()) {
        plan.constellation_ids.clear();
        plan.power_linear.clear();
        for (const auto k : payload) {
            plan.constellation_ids.push_back(wire.constellation_ids.at(k));
            plan.power_linear.push_back(wire.power_linear.at(k));
        }
    }
    std::ostringstream summary;
    summary << "constellation_counts=";
    bool wrote_count = false;
    for (const auto& constellation :
         openisac::power_control::constellation_catalog()) {
        const auto count = std::count(
            plan.constellation_ids.begin(),
            plan.constellation_ids.end(),
            constellation.id);
        if (count == 0) continue;
        if (wrote_count) summary << '|';
        summary << constellation.name << ':' << count;
        wrote_count = true;
    }
    if (plan.power_linear.empty()) return summary.str();
    const auto [minimum, maximum] = std::minmax_element(
        plan.power_linear.begin(), plan.power_linear.end());
    const double mean = std::accumulate(
        plan.power_linear.begin(), plan.power_linear.end(), 0.0) /
        static_cast<double>(plan.power_linear.size());
    double variance = 0.0;
    for (const double power : plan.power_linear) {
        const double delta = power - mean;
        variance += delta * delta;
    }
    variance /= static_cast<double>(plan.power_linear.size());
    summary << ", power_min=" << *minimum
            << ", power_mean=" << mean
            << ", power_max=" << *maximum
            << ", power_std=" << std::sqrt(variance);
    return summary.str();
}

double power_control_digital_backoff(
    const std::optional<openisac::power_control::AllocationPlan>& plan,
    const std::vector<std::size_t>& payload_carriers = {})
{
    if (!plan.has_value()) {
        return 1.0;
    }
    double maximum_weighted_energy = 1.0;
    const auto count = payload_carriers.empty() ? plan->constellation_ids.size() : payload_carriers.size();
    for (std::size_t index = 0; index < count; ++index) {
        const auto subcarrier = payload_carriers.empty() ? index : payload_carriers[index];
        const auto& constellation =
            openisac::power_control::constellation_definition(
                plan->constellation_ids[subcarrier]);
        double peak_energy = 0.0;
        for (const auto& point : constellation.points) {
            peak_energy = std::max(
                peak_energy, std::norm(point.symbol));
        }
        maximum_weighted_energy = std::max(
            maximum_weighted_energy,
            plan->power_linear[subcarrier] * peak_energy);
    }
    return std::sqrt(maximum_weighted_energy);
}

const char* tx_async_event_code_to_string(radio::AsyncEvent event_code)
{
    switch (event_code) {
    case radio::AsyncEvent::BurstAck:
        return "BURST_ACK";
    case radio::AsyncEvent::Underflow:
        return "UNDERFLOW";
    case radio::AsyncEvent::SeqError:
        return "SEQ_ERROR";
    case radio::AsyncEvent::TimeError:
        return "TIME_ERROR";
    case radio::AsyncEvent::UnderflowInPacket:
        return "UNDERFLOW_IN_PACKET";
    case radio::AsyncEvent::SeqErrorInBurst:
        return "SEQ_ERROR_IN_BURST";
    case radio::AsyncEvent::UserPayload:
        return "USER_PAYLOAD";
    default:
        return "UNKNOWN";
    }
}

std::string csv_escape(const std::string& value)
{
    if (value.find_first_of(",\"\n") == std::string::npos) {
        return value;
    }
    std::string escaped;
    escaped.reserve(value.size() + 2);
    escaped.push_back('"');
    for (char ch : value) {
        if (ch == '"') {
            escaped.push_back('"');
        }
        escaped.push_back(ch);
    }
    escaped.push_back('"');
    return escaped;
}

bool append_csv_row(
    const std::string& path,
    const std::vector<std::string>& header,
    const std::vector<std::string>& row)
{
    if (path.empty() || header.size() != row.size()) {
        return false;
    }
    try {
        const std::filesystem::path csv_path(path);
        if (csv_path.has_parent_path()) {
            std::filesystem::create_directories(csv_path.parent_path());
        }
        const bool write_header = !std::filesystem::exists(csv_path);
        std::ofstream out(path, std::ios::app);
        if (!out) {
            return false;
        }
        auto write_line = [&out](const std::vector<std::string>& cols) {
            for (size_t i = 0; i < cols.size(); ++i) {
                if (i > 0) {
                    out << ',';
                }
                out << csv_escape(cols[i]);
            }
            out << '\n';
        };
        if (write_header) {
            write_line(header);
        }
        write_line(row);
        return true;
    } catch (const std::exception&) {
        return false;
    }
}

openisac::offline::RecorderSessionInfo make_bs_recorder_session_info(const Config& cfg)
{
    openisac::offline::RecorderSessionInfo info;
    info.application = "BS";
    info.radio_backend = cfg.radio.radio_backend;
    info.device_args_redacted =
        (cfg.downlink.tx_device_args.empty() && cfg.usrp_device.device_args.empty())
            ? ""
            : "[redacted]";
    info.clock_source = cfg.downlink.tx_clock_source.empty()
        ? cfg.clock_time.clock_source
        : cfg.downlink.tx_clock_source;
    info.time_source = cfg.downlink.tx_time_source.empty()
        ? cfg.clock_time.time_source
        : cfg.downlink.tx_time_source;
    info.sample_rate_hz = cfg.rf_sampling.sample_rate;
#if defined(NDEBUG)
    info.build_type = "Release";
#else
    info.build_type = "Debug";
#endif
    return info;
}

} // namespace

struct EncodedPacketGroundTruth {
    std::uint16_t packet_sequence{0};
    std::uint8_t flags{0};
    std::vector<std::uint8_t> payload;
    std::vector<std::uint8_t> information_bits;
    std::vector<std::uint8_t> coded_bits;
};

struct FastDlProfileSelection {
    size_t profile_index = 0;
    std::uint64_t source_frame = 0;
    std::uint64_t token = 0;
};

struct DownlinkPayload {
    std::vector<std::uint8_t> bytes;
    std::int64_t ingest_ns;
    std::uint32_t checksum;
};

struct QueuedDownlinkPayload {
    std::shared_ptr<const DownlinkPayload> payload;
    std::uint16_t wire_sequence;
};

struct EncodedPacket {
    std::shared_ptr<PreparedIdlePlan> prepared_plan;
    std::optional<QueuedDownlinkPayload> downlink_payload;
    std::optional<LdpcMiniHeader> fast_profile_header;
    std::optional<openisac::power_control::CsiProbe> csi_probe;
    // Travel with the packet; an independent timing FIFO races publication and
    // loses alignment when announcements/retransmissions have no UDP timestamp.
    int64_t ingest_time_ns = 0;
    int64_t encoded_time_ns = 0;
    std::optional<std::uint64_t> announced_plan_id;
    AlignedIntVector qpsk_indices;
    bool mixed_payload = false;
    std::shared_ptr<const openisac::power_control::AllocationPlan>
        power_control_plan;
    std::unique_ptr<EncodedPacketGroundTruth> ground_truth;
};

struct QueuedTxFrame {
    std::vector<QueuedDownlinkPayload> downlink_payloads;
    std::shared_ptr<const FastDlProfileSelection> fast_profile_selection;
    std::vector<openisac::power_control::CsiProbe> csi_probes;
    std::shared_ptr<const IdleTxFallback> idle_fallback;
    float sensing_tx_reference_scale = 1.0f;
    std::vector<std::uint64_t> announced_plan_ids;
    AlignedVector samples;
    std::shared_ptr<const SymbolVector> symbols;
    std::unique_ptr<openisac::offline::CaptureRecord> offline_capture;
    std::optional<std::uint64_t> power_control_plan_id;
    std::shared_ptr<const openisac::power_control::AllocationPlan> power_control_plan;
    std::uint8_t power_control_plan_tag{0};
    int64_t ingest_time_ns{0};    // T1: UDP packet received by _udp_recv_proc
    int64_t encoded_time_ns{0};   // T2: packet pushed into _data_packet_buffer (after LDPC encode)
    int64_t mod_done_time_ns{0};  // T3: frame pushed into _circular_buffer (after IFFT/CP)
};

/**
 * @brief OFDM ISAC (Integrated Sensing and Communication) Transmitter Engine.
 * 
 * Main class for OFDM Modulation and Sensing Transmission.
 * Implements a multi-threaded architecture:
 * - mod_thread: Generates OFDM symbols (IFFT) from data and pilots.
 * - tx_thread: Streams generated time-domain frames to USRP.
 * - rx_thread: Receives self-reflected signals (for sensing).
 * - sensing_thread: Processes received signals for further analysis.
 * - ldpc_encode_thread: Converts payload packets into LDPC/QPSK symbols.
 * - udp_recv_thread: Receives user UDP payloads for downlink transmission.
 */
class BSEngine {
public:
    explicit BSEngine(const Config& cfg)
      : _cfg(cfg),
        _offline_recorder(cfg.offline_recorder, make_bs_recorder_session_info(cfg)),
        _gen(std::random_device{}()),
        _dist(0, 3),
        _fft_in(cfg.ofdm.fft_size),
        _fft_out(cfg.ofdm.fft_size),
        _duplex_layout(build_duplex_frame_layout(cfg)),
        _data_resource_layout(build_data_resource_grid_layout(cfg)),
        _control_handler(cfg.network_output.mono_sensing_ip, cfg.network_output.control_port),
        _measurement_enabled(measurement_mode_enabled(cfg)),
        _frame_pool(32, [&cfg]() {
            return AlignedVector(cfg.samples_per_frame());
        }),
        _symbols_pool(32, [&cfg]() {
            SymbolVector sv;
            sv.resize(cfg.ofdm.num_symbols);
            for (size_t i = 0; i < cfg.ofdm.num_symbols; ++i) {
                sv[i].resize(cfg.ofdm.fft_size);
            }
            return sv;
        }),
        _data_packet_pool(64, []() {
            return AlignedIntVector();
        }, std::max<size_t>(
            64,
            cfg.downlink_pipeline.data_packet_buffer_size +
                cfg.network_output.arq_window_packets + 64)),
        _circular_buffer(cfg.downlink_pipeline.tx_circular_buffer_size),
        _data_packet_buffer(cfg.downlink_pipeline.data_packet_buffer_size),
        _uplink_channel_sender(2, [this](const auto& data) {
            _uplink_channel_pub->send_container(data);
        }, std::chrono::milliseconds(50), DataSender<std::complex<float>, AlignedAlloc>::DeliveryMode::LatestOnly,
           "BS uplink channel debug sender"),
        _uplink_pdf_sender(2, [this](const auto& data) {
            _uplink_pdf_pub->send_container(data);
        }, std::chrono::milliseconds(50), DataSender<std::complex<float>, AlignedAlloc>::DeliveryMode::LatestOnly,
           "BS uplink delay-spectrum debug sender"),
        _uplink_constellation_sender(10, [this](const auto& data) {
            _uplink_constellation_pub->send_container(data);
        }, std::chrono::milliseconds(50), DataSender<std::complex<float>, AlignedAlloc>::DeliveryMode::LatestOnly,
           "BS uplink constellation debug sender"),
        _uplink_self_channel_sender(2, [this](const auto& data) {
            _uplink_self_channel_pub->send_container(data);
        }, std::chrono::milliseconds(50), DataSender<std::complex<float>, AlignedAlloc>::DeliveryMode::LatestOnly,
           "BS uplink self-channel debug sender"),
        _uplink_self_pdf_sender(2, [this](const auto& data) {
            _uplink_self_pdf_pub->send_container(data);
        }, std::chrono::milliseconds(50), DataSender<std::complex<float>, AlignedAlloc>::DeliveryMode::LatestOnly,
           "BS uplink self-spectrum debug sender")
    {
        _measurement_tx_gain_x10.store(
            static_cast<int32_t>(std::llround(cfg.downlink.tx_gain * 10.0)),
            std::memory_order_relaxed);
        if (_one_shot() &&
            (!power_control_optimizer_enabled(_cfg.power_control) ||
             !power_control_dynamic_mode_enabled(_cfg.power_control) ||
             !_cfg.uplink.enabled || _cfg.power_control.fast_dl_profiles ||
             _cfg.power_control.phase4.announcement_only ||
             _cfg.power_control.phase3.communication_csi.require_next_frame || _measurement_enabled)) {
            throw std::invalid_argument(
                "one_shot BS requires joint optimization, dynamic UE ACK, normal UDP, and manual plan activation");
        }
        if (power_control_optimizer_enabled(_cfg.power_control)) {
            auto accumulator_config = _cfg.power_control.phase3;
            if (_one_shot()) accumulator_config.update_interval_frames = 1;
            const bool monostatic_only =
                openisac::power_control::uses_only_monostatic_csi(_cfg.power_control.phase3);
            if (_cfg.power_control.phase3.use_monostatic_csi &&
                !_cfg.uplink.enabled && !monostatic_only) {
                throw std::invalid_argument(
                    "joint communication/monostatic CSI requires uplink.enabled=true");
            }
            if (!monostatic_only && _cfg.power_control.phase3.communication_csi.source ==
                openisac::power_control::CommunicationCsiSource::UplinkReciprocity) {
                _phase3_communication_csi_accumulator = std::make_unique<
                    openisac::power_control::Phase3CsiAccumulator>(
                         accumulator_config,
                        _cfg.ofdm.fft_size);
            }
            if (_cfg.power_control.phase3.use_monostatic_csi) {
                _phase3_monostatic_csi_accumulator = std::make_unique<
                    openisac::power_control::Phase3CsiAccumulator>(
                         accumulator_config,
                        _cfg.ofdm.fft_size);
            }
            LOG_G_INFO_M(Sensing)
                << "[Power_Control_Phase3] BS CSI optimizer enabled: mode="
                << openisac::power_control::to_string(
                    _cfg.power_control.phase3.sensing_mode)
                << ", warmup="
                << _cfg.power_control.phase3.csi_min_observations
                << ", interval_frames="
                << _cfg.power_control.phase3.update_interval_frames
                << ", sensing_csi_source="
                << (_cfg.power_control.phase3.use_monostatic_csi
                        ? "monostatic"
                        : "analytic")
                << ", monostatic_only="
                << (monostatic_only ? "true" : "false");
        }
        if (power_control_dynamic_mode_enabled(_cfg.power_control)) {
            _phase4_plan_controller = std::make_unique<
                openisac::power_control::Phase4BsPlanController>(
                    _cfg.power_control.phase4);
            LOG_G_INFO_M(Sensing)
                << (_cfg.power_control.phase4.announcement_only
                        ? "[Power_Control_Phase4] downlink announcement-only mode; no UE CSI/ACK"
                        : _cfg.power_control.phase3.standalone_monostatic
                        ? "[Power_Control_Phase4] standalone local plan activation enabled"
                        : "[Power_Control_Phase4] dynamic BS/UE plan handshake enabled");
        }
        _bit_interleaver = std::make_unique<BitBlockInterleaver>(_ldpc.get_N(), 21);
        if (_measurement_enabled && !_cfg.measurement.measurement_output_dir.empty()) {
            _measurement_summary_path =
                (_cfg.measurement.measurement_output_dir.empty()
                    ? std::string()
                    : (_cfg.measurement.measurement_output_dir + "/bs_measurement_summary.csv"));
        }
        const CompactSensingMaskAnalysis compact_mask_analysis = analyze_compact_sensing_mask(_cfg);
        _shared_sensing_cfg.sensing_symbol_stride =
            compact_mask_analysis.local_delay_doppler_supported
                ? compact_mask_analysis.implicit_symbol_stride
                : cfg.sensing.symbol_stride;
        _shared_sensing_cfg.enable_mti = _cfg.sensing.mti_enabled;
        _shared_sensing_cfg.skip_sensing_fft = true;
        _shared_sensing_cfg.generation = 1;
        _shared_sensing_cfg.apply_symbol_index = 0;

        _build_sensing_channels();
        _init_fftw();
        _prepare_zc_sequence();
        _init_radio();
        _precalc_positions();

        const size_t total_data_samples = _data_resource_layout.non_pilot_re_count;
        _pregen_symbols.resize(total_data_samples);
        for (auto& x : _pregen_symbols) {
            x = _qpsk_symbol_from_int(_dist(_gen));
        }
        _build_symbol_templates();
        if (_cfg.sensing.continuous_tx_during_tdd &&
            _duplex_layout.mode == DuplexMode::TDD && _duplex_layout.uplink_enabled) {
            LOG_G_INFO_M(Sensing)
                << "BS sensing TX remains active in TDD guard/UL symbols; "
                   "communication payload remains DL-only.";
        }
        _idle_builder = std::make_unique<IdleTxFallbackBuilder>(_cfg);
        _phase3_idle_builder = std::make_unique<IdleTxFallbackBuilder>(_cfg);
        std::optional<openisac::power_control::AllocationPlan> initial_plan;
        if (power_control_fixed_mode_enabled(_cfg.power_control))
            initial_plan = _cfg.power_control.static_plan;
        if (_cfg.power_control.fast_dl_profiles)
            initial_plan = _cfg.power_control.dl_profiles[0];
        _initial_idle_plan = _idle_builder->prepare(_symbol_templates,
            _payload_subcarrier_indices_flat, initial_plan,
            power_control_digital_backoff(initial_plan, _cfg.power_control.phase3.allocation_subcarriers));
        if (_cfg.power_control.fast_dl_profiles) {
            _fast_idle_plans[0] = _initial_idle_plan;
            const auto& profile = _cfg.power_control.dl_profiles[1];
            _fast_idle_plans[1] = _idle_builder->prepare(_symbol_templates,
                _payload_subcarrier_indices_flat, profile,
                power_control_digital_backoff(profile, _cfg.power_control.phase3.allocation_subcarriers));
        }
        LOG_G_INFO_M(Sensing) << "Payload resource grid: " << _data_resource_layout.payload_re_count
                     << " payload RE out of " << _data_resource_layout.non_pilot_re_count
                     << " non-sync/non-pilot RE per frame, "
                     << _data_resource_layout.sensing_pilot_re_count << " sensing-pilot RE"
                     << (_cfg.resource_preview.data_resource_blocks_configured ? " (configured blocks)." : " (legacy full-grid mode).");
        if (_data_resource_layout.sensing_pilot_re_count > 0) {
            LOG_G_INFO_M(Sensing) << "Sensing-pilot sequence uses alternate ZC root "
                         << _sensing_pilot_zc_root
                         << " (sync root=" << _cfg.ofdm.zc_root << ").";
        }
        if (!_measurement_enabled && _data_resource_layout.payload_re_count == 0) {
            LOG_G_WARN_M(Config) << "Configured payload resource grid selects 0 RE. Incoming UDP payloads will be dropped.";
        }

        _register_commands();
    }

    ~BSEngine() {
        stop();
        if (_ifft_plan != nullptr) {
            fftwf_destroy_plan(_ifft_plan);
            _ifft_plan = nullptr;
        }
    }

    void start() {
        if (_cfg.uplink.bbox_one_enabled) {
            if (!_tx_dev->supports(radio::Capability::TimedTx) ||
                (!radio_is_sim(_cfg) && !_tx_dev->supports(radio::Capability::FreeRunningClock))) {
                throw std::runtime_error("BS BBox One requires a timed radio backend");
            }
            _bbox_one = std::make_unique<BBoxLiteBridge>("127.0.0.1",
                _cfg.uplink.bbox_one_bridge_port, _cfg.uplink.bbox_one_switch_timeout_ms);
            if (!_bbox_one->set_mode_with_retry(false)) {
                throw std::runtime_error("BS BBox One bridge failed to confirm initial RX mode");
            }
            LOG_G_INFO_M(Radio) << "[BS] BBox One TDD bridge ready on port "
                                 << _cfg.uplink.bbox_one_bridge_port;
        }
        _offline_recorder.start();
        _control_handler.start();
        _running.store(true);
        _next_frame_start_symbol.store(0, std::memory_order_relaxed);
        _next_tx_frame_seq.store(0, std::memory_order_relaxed);
        _start_phase3_worker();

        // Downlink ARQ: BS owns the DL TX window. The uplink path only carries
        // UE ACK feedback until a separate uplink ARQ namespace is added.
        _arq_enabled = _cfg.network_output.arq_enabled;
        if (_arq_enabled) {
            _dl_arq_tx.configure(_cfg.network_output);
            _dl_arq_tx.set_direction(0); // downlink
            LOG_G_INFO_M(Arq) << "[BS ARQ] enabled: window=" << _cfg.network_output.arq_window_packets
                         << " rto=" << _cfg.network_output.arq_retransmit_timeout_ms << "ms"
                         << " max_retries=" << _cfg.network_output.arq_max_retries;
        }
        if (_cfg.uplink_arq.arq_enabled) {
            _ul_arq_rx.configure(_cfg.uplink_arq);
            _ul_arq_rx.set_direction(1); // uplink
            LOG_G_INFO_M(ArqUl) << "[BS UL ARQ] enabled: window=" << _cfg.uplink_arq.arq_window_packets
                         << " ordered=" << _cfg.uplink_arq.arq_ordered_delivery
                         << " feedback_interval=" << _cfg.uplink_arq.arq_feedback_interval_ms
                         << "ms";
        }
        // Wire ARQ intercept on uplink RX if available
        if ((_arq_enabled || _cfg.uplink_arq.arq_enabled ||
             _cfg.power_control.fast_dl_profiles ||
             power_control_dynamic_mode_enabled(_cfg.power_control)) &&
            _uplink_rx) {
            _uplink_rx->set_arq_payload_intercept(
                [this](const uint8_t* data, size_t len, uint16_t seq, uint8_t flags) -> bool {
                    return _handle_arq_uplink_payload(data, len, seq, flags);
                });
        }

        _mod_thread = std::thread(&BSEngine::_modulation_proc, this);
        _ldpc_encode_thread = std::thread(&BSEngine::_ldpc_encode_proc, this);
        if (!_measurement_enabled) {
            _udp_recv_thread = std::thread(&BSEngine::_udp_recv_proc, this);
        }

        // Let modulation prefill as much as possible (prefer full queue) before scheduling TX/RX start.
        bool prefilled_full = false;
        const auto prefill_deadline =
            std::chrono::steady_clock::now() + std::chrono::milliseconds(1200);
        SPSCBackoff prefill_backoff;
        while (_running.load(std::memory_order_relaxed)) {
            prefilled_full = _circular_buffer.full();
            if (prefilled_full || std::chrono::steady_clock::now() >= prefill_deadline) {
                break;
            }
            prefill_backoff.pause();
        }
        const size_t prefilled_frames = _circular_buffer.size();
        const size_t prefill_capacity = _circular_buffer.capacity();
        LOG_G_INFO_M(Mod) << "[Start] Modulation prefilled "
                  << prefilled_frames << "/" << prefill_capacity
                  << " frames.";
        if (!prefilled_full && prefilled_frames < prefill_capacity) {
            LOG_G_WARN_M(Mod) << "[Start] modulation prefill timeout before buffer became full, "
                         << "TX may underflow at startup.";
        }

        if (_tx_dev->supports(radio::Capability::TimedTx)) {
            constexpr double kStartLeadTimeSec = 1.0;
            const double now_s = _tx_dev->time_now().get_real_secs();
            const double scheduled_start_s = std::ceil(now_s + kStartLeadTimeSec);
            _start_time = radio::TimeSpec(scheduled_start_s);
            LOG_G_INFO_M(Mod) << std::fixed << std::setprecision(6)
                      << "[Start] Scheduled unified TX/RX start_time="
                      << scheduled_start_s << " s after prefill."
                      << std::defaultfloat;
        }

        _tx_async_exit_requested.store(false, std::memory_order_relaxed);
        _tx_underflow_restart_requested.store(false, std::memory_order_relaxed);
        _tx_time_error_restart_requested.store(false, std::memory_order_relaxed);
        _tx_time_error_count.store(0, std::memory_order_relaxed);
        _tx_thread = std::thread(&BSEngine::_tx_proc, this);
        if (_tx_stream) {
            _tx_async_thread = std::thread(&BSEngine::_tx_async_event_proc, this);
        }

        if (_aggregated_sensing_sender) {
            _aggregated_sensing_sender->start();
        }
        for (auto& ch : _sensing_channels) {
            ch->start(_start_time);
        }

        _bs_dl_ul_timing_diff.store(_cfg.uplink.bs_dl_ul_timing_diff, std::memory_order_relaxed);
        log_duplex_summary(_cfg, "BS");
        if (_duplex_layout.mode == DuplexMode::TDD && _duplex_layout.uplink_enabled) {
            LOG_G_INFO_M(Radio) << "[BS] TDD downlink blanking symbols ["
                         << _duplex_layout.ul_start << ","
                         << (_duplex_layout.ul_start + _duplex_layout.ul_count)
                         << ") for guard/uplink.";
        } else if (_duplex_layout.mode == DuplexMode::FDD && _duplex_layout.uplink_enabled) {
            LOG_G_INFO_M(Radio) << "[BS] FDD downlink remains active over the full frame.";
        }
        if (_uplink_rx) {
            _uplink_channel_sender.start();
            _uplink_pdf_sender.start();
            _uplink_constellation_sender.start();
            if (uplink_self_channel_debug_enabled(_cfg)) {
                _uplink_self_channel_sender.start();
                _uplink_self_pdf_sender.start();
            }
            _uplink_rx->start(_start_time);
        }
    }

    void stop() {
        if (!_running.exchange(false)) {
            _control_handler.stop();
            _offline_recorder.stop();
            return;
        }

        _control_handler.stop();

        if (_uplink_rx) {
            _uplink_rx->stop();
            _uplink_channel_sender.stop();
            _uplink_pdf_sender.stop();
            _uplink_constellation_sender.stop();
            _uplink_self_channel_sender.stop();
            _uplink_self_pdf_sender.stop();
        }
        _stop_phase3_worker();

        for (auto& ch : _sensing_channels) {
            ch->stop();
        }
        const int udp_sock = _udp_sock.load(std::memory_order_acquire);
        if (udp_sock >= 0) {
            shutdown(udp_sock, SHUT_RDWR);
        }

        if (_timed_sensing && _timed_ul) {
            LOG_G_INFO_M(Radio) << "[BS timed RX] sensing_windows=" << _timed_sensing->windows()
                << " ul_windows=" << _timed_ul->windows()
                << " empty_timeouts=" << _timed_sensing->empty_timeouts() + _timed_ul->empty_timeouts()
                << " error_fallbacks=" << _timed_sensing->errors() + _timed_ul->errors();
        }
        if (_mod_thread.joinable()) _mod_thread.join();
        if (_tx_thread.joinable()) _tx_thread.join();
        if (_udp_recv_thread.joinable()) _udp_recv_thread.join();
        if (_ldpc_encode_thread.joinable()) _ldpc_encode_thread.join();
        _tx_async_exit_requested.store(true, std::memory_order_relaxed);
        if (_tx_async_thread.joinable()) _tx_async_thread.join();

        {
            std::lock_guard<std::mutex> lock(_arq_feedback_mutex);
            _arq_pending_feedback.clear();
        }
        _raw_udp_buffer.clear();
        _dl_retry_payloads.clear();
        _data_packet_buffer.clear();
        _plan_packet_buffer.clear();
        _circular_buffer.clear();

        for (auto& ch : _sensing_channels) {
            ch->join();
        }
        if (_aggregated_sensing_sender) {
            _aggregated_sensing_sender->stop();
        }
        _offline_recorder.stop();
    }

private:
    Config _cfg;
    openisac::offline::RecorderManager _offline_recorder;
    radio::IDevicePtr _tx_dev;        // TX (downlink) radio device, any backend
    radio::IDevicePtr _uplink_rx_dev; // dedicated uplink RX device; null when sharing _tx_dev
    radio::ITxStreamPtr _tx_stream;
    std::unique_ptr<BBoxLiteBridge> _bbox_one;
    std::unique_ptr<UplinkRxEngine> _uplink_rx;  // non-null when duplex uplink enabled
    size_t _tx_chunk_samps = 0;

    // Random number generator
    std::mt19937 _gen;
    std::uniform_int_distribution<> _dist;
    
    // FFTW resources
    AlignedVector _fft_in;               // IFFT input
    AlignedVector _fft_out;              // IFFT output
    fftwf_plan _ifft_plan = nullptr;     // IFFT plan
    
    // Zadoff-Chu sequence
    AlignedVector _zc_seq;
    AlignedVector _cfo_training_seq;
    std::vector<AlignedVector> _midframe_pilot_seqs;
    AlignedVector _sensing_pilot_seq;
    int _sensing_pilot_zc_root = 0;
    std::uint64_t _pilot_frame_session = 0;
    std::uint64_t _pilot_frame_counter = 0;
    std::unique_ptr<IdleTxFallbackBuilder> _idle_builder, _phase3_idle_builder;
    std::shared_ptr<PreparedIdlePlan> _initial_idle_plan;
    std::unordered_map<std::uint64_t, std::shared_ptr<PreparedIdlePlan>> _prepared_idle_plans;
    std::mutex _prepared_idle_mutex;
    std::mutex _dl_retry_mutex;
    std::deque<std::shared_ptr<const DownlinkPayload>> _dl_retry_payloads;

    std::shared_ptr<PreparedIdlePlan> _prepared_plan(std::uint64_t plan_id) const {
        // Caller holds _prepared_idle_mutex while acquiring the frame reference.
        const auto it = _prepared_idle_plans.find(plan_id);
        return it == _prepared_idle_plans.end() ? nullptr : it->second;
    }

    void _trace_dl_payload(const char* name, const QueuedDownlinkPayload& packet,
                           std::optional<std::uint64_t> frame = std::nullopt) {
        if (!radio_is_sim(_cfg) || !_cfg.power_control.phase4.fast_dynamic_control || !_offline_recorder.enabled()) return;
        openisac::offline::RecorderEvent event;
        event.event = name;
        event.detail = "payload_crc=" + std::to_string(packet.payload->checksum) +
            ", wire_seq=" + std::to_string(packet.wire_sequence);
        if (frame) event.air_frame_seq = *frame;
        _offline_recorder.emit_event(std::move(event));
    }
    const DuplexFrameLayout _duplex_layout;
    std::shared_ptr<TimedBsRx> _timed_sensing, _timed_ul;
    const DataResourceGridLayout _data_resource_layout;
    SymbolVector _symbol_templates;
    std::vector<bool> _fixed_tdd_sensing_pilots;
    std::vector<int> _payload_subcarrier_indices_flat;
    std::vector<std::uint8_t> _offline_tx_resource_type;
    std::uint64_t _offline_tx_source_index = 0;

    // Pre-calculated symbol positions
    std::vector<size_t> _symbol_positions; 
    
    // Thread control
    std::atomic<bool> _running{false};
    std::thread _mod_thread;             // Modulation thread
    std::thread _tx_thread;              // TX thread
    std::thread _tx_async_thread;        // TX async event monitor
    std::atomic<bool> _tx_async_exit_requested{false};
    std::atomic<bool> _tx_underflow_restart_requested{false};
    std::atomic<bool> _tx_time_error_restart_requested{false};
    std::atomic<uint64_t> _tx_time_error_count{0};
    
    radio::TimeSpec _start_time{0.0};

    // Pre-generated data
    AlignedVector _pregen_symbols;
    // Payload encoding related
    std::thread _ldpc_encode_thread;
    
    // Control handler
    ControlCommandHandler _control_handler;
    std::atomic<int64_t> _align_target_channel{-1}; // -1 means all channels
    std::atomic<int32_t> _bs_dl_ul_timing_diff{0};  // DL/UL timing difference (samples)
    std::atomic<int64_t> _last_duti_ns{0};          // rate-limit guard for DUTI
    SharedSensingRuntime _shared_sensing_cfg;
    std::mutex _shared_sensing_cfg_mutex;
    const bool _measurement_enabled;
    std::atomic<uint32_t> _measurement_requested_epoch{0};
    std::atomic<int32_t> _measurement_tx_gain_x10{0};
    std::string _measurement_summary_path;
    
    // LDPC encoding and scrambling
    LDPCCodec _ldpc{make_ldpc_5041008_cfg()};
    std::unique_ptr<BitBlockInterleaver> _bit_interleaver;
    LDPCCodec::AlignedIntVector _interleaver_bits_scratch;
    LDPCCodec::AlignedByteVector _ldpc_input_bytes;
    LDPCCodec::AlignedIntVector _ldpc_encoded_bits_scratch;
    LDPCCodec::AlignedIntVector _ldpc_qpsk_scratch;
    Scrambler scrambler{201600, 0x5A};
    
    // MTI Filter

    
    // UDP socket
    std::atomic<int> _udp_sock{-1};
    struct sockaddr_in _udp_addr{};
    
    // Object pools for memory reuse (eliminates per-frame memory allocations)
    ObjectPool<AlignedVector> _frame_pool;      // Pool for TX frame buffers
    ObjectPool<SymbolVector> _symbols_pool;     // Pool for symbol vectors (frequency domain)
    ObjectPool<AlignedIntVector> _data_packet_pool; // Pool for data packet buffers
    // Ring buffers must be destroyed before the pools because queued items can
    // hold shared_ptr deleters that return objects back into these pools.
    SPSCRingBuffer<QueuedTxFrame> _circular_buffer;
    SPSCRingBuffer<EncodedPacket> _plan_packet_buffer{1};
    SPSCRingBuffer<EncodedPacket> _data_packet_buffer; // Encoded packet + optional recorder provenance
    struct RawUdpPacket {
        std::vector<uint8_t> bytes;
        int64_t ingest_ns{0};
    };
    SPSCRingBuffer<RawUdpPacket> _raw_udp_buffer{256}; // UDP recv -> LDPC encode intermediate buffer
    std::thread _udp_recv_thread; // UDP recv thread (separate from LDPC encode)
    struct LatencyAccumulator {
        std::atomic<int64_t> ldpc_total_ns{0};
        std::atomic<int64_t> mod_total_ns{0};
        std::atomic<int64_t> tx_wait_total_ns{0};
        std::atomic<int64_t> e2e_total_ns{0};
        std::atomic<int> count{0};
    };
    struct LatencySnapshot {
        int64_t ldpc_total_ns{0};
        int64_t mod_total_ns{0};
        int64_t tx_wait_total_ns{0};
        int64_t e2e_total_ns{0};
        int count{0};
    };
    using AlignedAlloc = AlignedAllocator<std::complex<float>, 64>;
    std::unique_ptr<ZmqByteSender> _uplink_channel_pub;
    std::unique_ptr<ZmqByteSender> _uplink_pdf_pub;
    std::unique_ptr<ZmqByteSender> _uplink_constellation_pub;
    std::unique_ptr<ZmqByteSender> _uplink_self_channel_pub;
    std::unique_ptr<ZmqByteSender> _uplink_self_pdf_pub;
    DataSender<std::complex<float>, AlignedAlloc> _uplink_channel_sender;
    DataSender<std::complex<float>, AlignedAlloc> _uplink_pdf_sender;
    DataSender<std::complex<float>, AlignedAlloc> _uplink_constellation_sender;
    DataSender<std::complex<float>, AlignedAlloc> _uplink_self_channel_sender;
    DataSender<std::complex<float>, AlignedAlloc> _uplink_self_pdf_sender;
    LatencyAccumulator _latency_accumulator;
    std::vector<std::unique_ptr<SensingChannel>> _sensing_channels;
    bool _sensing_startup_epochs_ready{false};
    std::shared_ptr<AggregatedSensingDataSender> _aggregated_sensing_sender;
    std::shared_ptr<std::atomic<uint64_t>> _shared_batch_reset_symbol =
        std::make_shared<std::atomic<uint64_t>>(0);
    std::atomic<uint64_t> _next_frame_start_symbol{0};
    std::atomic<uint64_t> _next_tx_frame_seq{0};
    SPSCRingBuffer<openisac::power_control::CsiTxReference> _csi_tx_records{128};
    std::map<std::uint64_t,openisac::power_control::CsiTxReference> _csi_tx_history; // UL decode owner
    std::atomic<std::uint64_t> _csi_actual_plan{0};
    std::shared_ptr<const FastDlProfileSelection> _latest_fast_profile;
    std::array<std::shared_ptr<PreparedIdlePlan>, 2> _fast_idle_plans;
    std::atomic<std::uint64_t> _csi_rejected_tx_plan{0};
    std::uint64_t _csi_last_rollback_plan = 0;
    double _csi_last_health_ms = 0.0; // encoder thread only
    std::uint64_t _csi_probe_token = static_cast<std::uint64_t>(openisac::power_control::csi_steady_ms()*1000);
    std::uint64_t _csi_last_probe_frame = 0, _csi_last_accepted_token = 0, _csi_feedback_sequence = 0;
    enum class OneShotState : int32_t {
        Idle, Collecting, Solving, Ready, Uploading, Acknowledged, Verified,
        Measuring, CollectionFailed, UploadFailed,
    };
    std::atomic<OneShotState> _one_shot_state{OneShotState::Idle};
    std::atomic<bool> _one_shot_udp_open{false};
    // The phase 3 input mutex also protects the one-shot collection and upload state.
    std::uint64_t _one_shot_collection_id = 0;
    double _one_shot_started_ms = 0.0;
    double _one_shot_deadline_ms = 0.0;
    double _one_shot_last_verification_ms = 0.0;
    std::uint64_t _one_shot_first_frame = 0;
    std::uint64_t _one_shot_communication_count = 0;
    std::uint64_t _one_shot_sensing_count = 0;
    std::uint64_t _one_shot_uplink_sequence = 0;
    int32_t _one_shot_tx_gain = 0;
    std::optional<openisac::power_control::AllocationPlan> _one_shot_plan;
    std::optional<openisac::power_control::Phase4RecorderStatus> _one_shot_ue_recorder;
    std::uint8_t _one_shot_plan_tag = 0;

    bool _one_shot() const {
        return _cfg.power_control.mode == PowerControlMode::OneShot;
    }

    std::string _csi_failure_summary(
        const openisac::power_control::Phase3CsiSnapshot* csi) const {
        if (!csi) return "csi_observations=0, csi_unavailable";
        std::ostringstream out;
        out << "csi_observations=" << csi->observation_count;
        if (csi->communication_source ==
            openisac::power_control::CommunicationCsiSource::DownlinkFeedback) {
            out << ", token=" << csi->feedback_token
                << ", latest_group_gain_min=" << csi->feedback_gain_min
                << ", latest_group_gain_mean=" << csi->feedback_gain_mean
                << ", latest_group_gain_max=" << csi->feedback_gain_max
                << ", latest_noise_power=" << csi->measurement_noise
                << ", tx_scale=" << csi->candidate_scale_floor
                << ", effective_snr_min=" << csi->minimum_gain
                << ", effective_snr_mean=" << csi->normalized_mean_gain
                << ", effective_snr_max=" << csi->maximum_gain;
        }
        out << ", csi_raw_min=" << csi->raw_minimum_gain
            << ", csi_raw_mean=" << csi->raw_mean_gain
            << ", csi_raw_max=" << csi->raw_maximum_gain;
        return out.str();
    }

    void _fail_one_shot_collection_locked(const char* reason) {
        const auto& comm = _phase3_latest_communication_csi;
        std::ostringstream detail;
        detail << "reason=" << reason << ", comm_count=" << _one_shot_communication_count
               << ", sensing_count=" << _one_shot_sensing_count
               << ", sensing_required=" << _cfg.power_control.phase3.use_monostatic_csi
               << ", required=" << _cfg.power_control.phase3.csi_min_observations
               << ", " << _csi_failure_summary(comm ? &*comm : nullptr);
        _one_shot_state.store(OneShotState::CollectionFailed);
        openisac::offline::RecorderEvent event;
        event.event = "one_shot_collection_failed";
        event.detail = detail.str();
        _offline_recorder.emit_event(std::move(event));
        LOG_G_WARN_M(Sensing) << "[OneShot] CSI collection failed: " << detail.str();
    }

    void _finish_one_shot_locked() {
        if (_one_shot_udp_open.exchange(false)) {
            _offline_recorder.finish_measurement();
            _one_shot_last_verification_ms = 0.0;
        }
    }

    void _update_one_shot_timeout_locked(double now) {
        const auto state = _one_shot_state.load();
        if (state == OneShotState::Measuring && now >= _one_shot_deadline_ms) {
            _finish_one_shot_locked();
        } else if (state == OneShotState::Collecting && now > _one_shot_deadline_ms) {
            _fail_one_shot_collection_locked("CSI collection timed out");
        } else if ((state == OneShotState::Uploading || state == OneShotState::Acknowledged) &&
                   now > _one_shot_deadline_ms) {
            _phase4_plan_controller->expire_candidate(_next_tx_frame_seq.load());
            _one_shot_state.store(OneShotState::UploadFailed);
        }
    }

    void _one_shot_request(int32_t action, const ControlCommandHandler::ControlPeer& peer) {
        using openisac::offline::CaptureRole;
        using openisac::power_control::csi_steady_ms;
        std::unique_lock<std::mutex> lock(_phase3_input_mutex);
        const auto now = csi_steady_ms();
        _update_one_shot_timeout_locked(now);
        const auto state = _one_shot_state.load();
        const auto gain = _measurement_tx_gain_x10.load();
        if (action == 1 && _running.load() && state != OneShotState::Measuring) {
            ++_one_shot_collection_id;
            _phase4_plan_controller->cancel_pending_candidate();
            _one_shot_plan.reset();
            _one_shot_ue_recorder.reset();
            _one_shot_plan_tag = 0;
            _one_shot_communication_count = 0;
            _one_shot_sensing_count = 0;
            _one_shot_started_ms = now;
            _one_shot_deadline_ms = now + 1000.0 * _cfg.power_control.one_shot_timeout_seconds;
            _one_shot_first_frame = _next_tx_frame_seq.load();
            _one_shot_tx_gain = gain;
            _phase3_latest_communication_csi.reset();
            _phase3_latest_monostatic_csi.reset();
            _phase3_pending_csi.reset();
            _phase3_pending_joint_csi.reset();
            _phase3_pending_monostatic_csi.reset();
            {
                std::lock_guard<std::mutex> candidate_lock(_phase3_candidate_mutex);
                _phase3_latest_candidate.reset();
            }
            if (_phase3_communication_csi_accumulator) _phase3_communication_csi_accumulator->reset();
            if (_phase3_monostatic_csi_accumulator) _phase3_monostatic_csi_accumulator->reset();
            _one_shot_state.store(OneShotState::Collecting);
        } else if (action == 2 && _one_shot_plan &&
                   (state == OneShotState::Ready || state == OneShotState::UploadFailed)) {
            const auto deadline = now + 1000.0 * _cfg.power_control.one_shot_upload_timeout_seconds;
            if (gain != _one_shot_tx_gain) {
                _one_shot_state.store(OneShotState::CollectionFailed);
            } else {
                const auto active = _phase4_plan_controller->active_plan();
                if (active && active->plan_id == _one_shot_plan->plan_id) {
                    _one_shot_deadline_ms = deadline;
                    _one_shot_last_verification_ms = 0.0;
                    _one_shot_state.store(OneShotState::Acknowledged);
                } else if (_phase4_plan_controller->stage_candidate(
                               *_one_shot_plan, std::numeric_limits<std::uint64_t>::max(), deadline)) {
                    _one_shot_deadline_ms = deadline;
                    _one_shot_state.store(OneShotState::Uploading);
                }
            }
        } else if ((action == 3 || action < 0) && state == OneShotState::Verified) {
            if (gain == _one_shot_tx_gain) {
                // OSPC 3 uses the default. Negative values specify a duration in ms.
                _one_shot_deadline_ms = now + (action < 0 ? -double(action) : 15000.0);
                _one_shot_state.store(OneShotState::Measuring);
                _one_shot_udp_open.store(true);
            } else {
                _one_shot_state.store(OneShotState::CollectionFailed);
            }
        } else if (action == 4) {
            _finish_one_shot_locked();
        }
        const auto current_state = _one_shot_state.load();
        const auto collection_id = _one_shot_collection_id;
        const auto comm_count = _one_shot_communication_count;
        const auto sensing_count = _one_shot_sensing_count;
        const auto plan_id = _one_shot_plan ? _one_shot_plan->plan_id : 0;
        const auto ue_recorder = _one_shot_ue_recorder;
        lock.unlock();

        const auto report = [&](const char* field, int32_t value) {
            _control_handler.send_control_status(peer, field, value);
        };
        const auto stats = _offline_recorder.stats();
        const auto target = _cfg.offline_recorder.max_frames;
        const auto recorder_count = [&](CaptureRole role) {
            return static_cast<int32_t>(std::min<std::uint64_t>(
                _offline_recorder.committed_count(role), std::numeric_limits<int32_t>::max()));
        };
        report("OSID", static_cast<int32_t>(collection_id));
        report("OSCM", static_cast<int32_t>(comm_count));
        report("OSSC", static_cast<int32_t>(sensing_count));
        report("OSPH", static_cast<int32_t>(plan_id >> 32));
        report("OSPL", static_cast<int32_t>(plan_id));
        report("OSTX", _offline_recorder.enabled() && _cfg.offline_recorder.captures_tx()
            ? recorder_count(CaptureRole::BsDownlinkTx) : -1);
        report("OSSE", _offline_recorder.enabled() && _cfg.offline_recorder.captures_sensing() && !_sensing_channels.empty()
            ? recorder_count(CaptureRole::BsMonostaticRx) : -1);
        report("OSMX", target <= std::numeric_limits<int32_t>::max() ? static_cast<int32_t>(target) : 0);
        report("OSRC", !_offline_recorder.enabled() ? -2
                      : stats.writer_failures || stats.frames_dropped_queue_full ? -1
                      : _offline_recorder.measurement_finished() && stats.frames_committed == stats.frames_selected ? 2
                      : _offline_recorder.armed() ? 1 : 0);
        using RecorderState = openisac::power_control::Phase4RecorderStatus::State;
        report("OSRX", ue_recorder ? static_cast<int32_t>(ue_recorder->committed_frames) : -1);
        report("OSUM", ue_recorder ? static_cast<int32_t>(ue_recorder->target_frames) : 0);
        report("OSUR", !ue_recorder ? -2 : ue_recorder->state == RecorderState::Failed ? -1
                       : ue_recorder->state == RecorderState::Stopped ? 2
                       : ue_recorder->state == RecorderState::Recording ? 1 : 0);
        report("OSST", static_cast<int32_t>(current_state));
    }

    bool _uses_downlink_feedback() const {
        return _cfg.uplink.enabled &&
            (power_control_optimizer_enabled(_cfg.power_control) || _cfg.power_control.fast_dl_profiles) &&
            _cfg.power_control.phase3.communication_csi.source ==
                openisac::power_control::CommunicationCsiSource::DownlinkFeedback;
    }
    double _feedback_scale_floor() const {
        double peak=1.0;
        const auto& allowed=_cfg.power_control.phase3.optimizer.allowed_constellations;
        for(const auto& c:openisac::power_control::constellation_catalog()) {
            if(!allowed.empty() && std::find(allowed.begin(),allowed.end(),c.id)==allowed.end()) continue;
            for(const auto& point:c.points) peak=std::max(peak,std::norm(point.symbol)*_cfg.power_control.phase3.optimizer.peak_power);
        }
        return 1.0/std::sqrt(peak);
    }
    void _csi_reason(const std::string& reason) {
        openisac::offline::RecorderEvent event;event.event="communication_csi_held";event.detail=reason;
        event.air_frame_seq=_next_tx_frame_seq.load(std::memory_order_relaxed);
        _offline_recorder.emit_event(std::move(event));
        LOG_G_WARN_M(Sensing) << "[CommunicationCSI] keep active plan: " << reason;
    }
    void _receive_downlink_feedback(const std::uint8_t* data,std::size_t size) {
        using namespace openisac::power_control;
        if (!_uses_downlink_feedback()) {_csi_reason("csi_unselected_source");return;}
        if (_one_shot() && _one_shot_state.load() != OneShotState::Collecting) return;
        try {
            CsiTxReference reference;
            while(_csi_tx_records.try_pop(reference)) _csi_tx_history[reference.probe.token]=reference;
            while(_csi_tx_history.size()>64) _csi_tx_history.erase(_csi_tx_history.begin());
            const auto f=decode_csi_feedback(data,size);
            if(f.probe.token<=_csi_last_accepted_token) throw std::runtime_error("csi_duplicate_or_out_of_order");
            const auto it=_csi_tx_history.find(f.probe.token);
            if(it==_csi_tx_history.end()) throw std::runtime_error("csi_unknown_or_unsent_probe");
            const bool measured_first = _one_shot() && !_cfg.power_control.fast_dl_profiles;
            const double now=csi_steady_ms();
            const double floor=measured_first ? it->second.reference_scale : _feedback_scale_floor();
            Phase3CsiSnapshot snapshot;
            auto feedback_config = _cfg.power_control.phase3.communication_csi;
            feedback_config.use_transmitted_profile = _cfg.power_control.fast_dl_profiles;
            snapshot.channel_power_gains=feedback_solver_gains(f,it->second,feedback_config,
                _next_tx_frame_seq.load(std::memory_order_relaxed),_csi_actual_plan.load(std::memory_order_acquire),
                _measurement_tx_gain_x10.load(std::memory_order_relaxed)/10.0,now,floor);
            snapshot.communication_source=CommunicationCsiSource::DownlinkFeedback;
            snapshot.source_air_frame=it->second.air_frame;snapshot.observation_count=1;
            snapshot.update_sequence=++_csi_feedback_sequence;snapshot.measured_plan_id=f.probe.plan_id;
            snapshot.measurement_frame=f.measurement_frame;snapshot.feedback_token=f.probe.token;
            snapshot.received_steady_ms=now;snapshot.measured_steady_ms=it->second.sent_steady_ms;
            snapshot.measurement_noise=f.noise_power;snapshot.measurement_rx_gain_db=f.rx_gain_db;
            snapshot.measurement_tx_gain_db=it->second.tx_gain_db;snapshot.candidate_scale_floor=floor;
            _csi_last_accepted_token=f.probe.token;
            openisac::offline::RecorderEvent event;event.event="communication_csi_feedback_received_bs";
            event.air_frame_seq=snapshot.source_air_frame;
            event.detail="token="+std::to_string(f.probe.token)+", measured_plan_id="+std::to_string(f.probe.plan_id)+
                ", measurement_frame="+std::to_string(f.measurement_frame)+", reference_scale="+std::to_string(it->second.reference_scale)+
                ", candidate_scale_floor="+std::to_string(floor)+", probe_to_feedback_ms="+std::to_string(now-it->second.sent_steady_ms)+
                ", ue_processing_ms="+std::to_string(f.ue_processing_ms)+", bytes="+std::to_string(size);
            const auto next_air_frame = _next_tx_frame_seq.load(std::memory_order_relaxed);
            event.detail += ", bs_next_air_frame=" + std::to_string(next_air_frame) +
                ", target_air_frame=" + std::to_string(snapshot.source_air_frame + 1);
            _offline_recorder.emit_event(std::move(event));
            if (_cfg.power_control.phase3.communication_csi.require_next_frame &&
                next_air_frame > snapshot.source_air_frame + 1) {
                _csi_reason("csi_next_frame_deadline_missed_at_receive token=" +
                    std::to_string(f.probe.token) + ", source_air_frame=" +
                    std::to_string(snapshot.source_air_frame) + ", next_air_frame=" +
                    std::to_string(next_air_frame));
                return;
            }
            if (_cfg.power_control.fast_dl_profiles) {
                double min_snr = std::numeric_limits<double>::infinity();
                for (size_t k = 0; k < snapshot.channel_power_gains.size(); ++k) {
                    if (ofdm_subcarrier_active(_cfg.ofdm, k))
                        min_snr = std::min(min_snr, snapshot.channel_power_gains[k]);
                }
                const double threshold = std::pow(10.0, _cfg.power_control.fast_profile_qam16_min_snr_db / 10.0);
                auto selected = std::make_shared<const FastDlProfileSelection>(FastDlProfileSelection{
                    static_cast<size_t>(min_snr >= threshold), snapshot.source_air_frame, f.probe.token});
                std::atomic_store(&_latest_fast_profile, std::move(selected));
                openisac::offline::RecorderEvent selected_event;
                selected_event.event = "fast_dl_profile_selected";
                selected_event.air_frame_seq = next_air_frame;
                selected_event.detail = "token=" + std::to_string(f.probe.token) +
                    ", source_air_frame=" + std::to_string(snapshot.source_air_frame);
                _offline_recorder.emit_event(std::move(selected_event));
                return;
            }
            bool queued=false;
            {
                std::lock_guard<std::mutex> lock(_phase3_input_mutex);
                if (_one_shot()) {
                    if (_one_shot_state.load() != OneShotState::Collecting ||
                        snapshot.measured_steady_ms < _one_shot_started_ms) return;
                    snapshot.unit_scale_snr = snapshot.channel_power_gains;
                    for (auto& snr : snapshot.unit_scale_snr) snr /= floor * floor;
                    if (_phase3_latest_communication_csi) {
                        const auto& previous = *_phase3_latest_communication_csi;
                        if (previous.measurement_rx_gain_db != snapshot.measurement_rx_gain_db ||
                            previous.measurement_tx_gain_db != snapshot.measurement_tx_gain_db) {
                            _fail_one_shot_collection_locked("RX or TX gain changed between probes");
                            return;
                        }
                        for (size_t k = 0; k < snapshot.channel_power_gains.size(); ++k) {
                            snapshot.channel_power_gains[k] = std::min(snapshot.channel_power_gains[k],
                                previous.channel_power_gains[k]);
                            snapshot.unit_scale_snr[k] = std::min(snapshot.unit_scale_snr[k],
                                previous.unit_scale_snr.at(k));
                        }
                    }
                    snapshot.observation_count = ++_one_shot_communication_count;
                }
                // Null-only feedback groups contain a sentinel, not a channel measurement.
                double minimum = std::numeric_limits<double>::infinity();
                double maximum = 0.0;
                double sum = 0.0;
                size_t active_count = 0;
                snapshot.feedback_gain_min = std::numeric_limits<double>::infinity();
                for (size_t k = 0; k < snapshot.channel_power_gains.size(); ++k) {
                    if (!ofdm_subcarrier_active(_cfg.ofdm, k)) continue;
                    const double h2 = f.group_power_gains.at(k / f.probe.group_size);
                    snapshot.feedback_gain_min = std::min(snapshot.feedback_gain_min, h2);
                    snapshot.feedback_gain_max = std::max(snapshot.feedback_gain_max, h2);
                    snapshot.feedback_gain_mean += h2;
                    const double gain = snapshot.channel_power_gains[k];
                    minimum = std::min(minimum, gain);
                    maximum = std::max(maximum, gain);
                    sum += gain;
                    ++active_count;
                }
                snapshot.minimum_gain = snapshot.raw_minimum_gain = minimum;
                snapshot.maximum_gain = snapshot.raw_maximum_gain = maximum;
                snapshot.raw_mean_gain = snapshot.normalized_mean_gain = sum / active_count;
                snapshot.feedback_gain_mean /= active_count;
                _phase3_latest_communication_csi = std::move(snapshot);
                queued = _queue_phase3_input_locked();
            }
            if(queued)_phase3_input_cv.notify_one();
        } catch(const std::exception& e) {_csi_reason(e.what());}
    }
    void _validate_communication_snapshot(const openisac::power_control::Phase3CsiSnapshot& csi) const {
        const auto& cfg=_cfg.power_control.phase3.communication_csi;
        if(csi.communication_source!=cfg.source) throw std::runtime_error("csi_unselected_source");
        const auto frame=_next_tx_frame_seq.load(std::memory_order_relaxed);
        const auto now=openisac::power_control::csi_steady_ms();
        if(frame<csi.source_air_frame || frame-csi.source_air_frame>cfg.max_age_frames ||
            csi.measured_steady_ms<=0 || now-csi.measured_steady_ms>cfg.max_age_ms)
            throw std::runtime_error("csi_expired_before_publish");
        if(csi.communication_source==openisac::power_control::CommunicationCsiSource::DownlinkFeedback &&
            (csi.measured_plan_id!=_csi_actual_plan.load(std::memory_order_acquire) ||
             csi.measurement_tx_gain_db!=_measurement_tx_gain_x10.load(std::memory_order_relaxed)/10.0))
            throw std::runtime_error("csi_power_reference_changed");
    }
    std::atomic<uint32_t> _ldpc_packet_seq{0};
    SeqlockedChannelEstimate _ertm_latest_ul_channel;
    uint64_t _ertm_last_injected_frame = std::numeric_limits<uint64_t>::max();
    std::atomic<uint32_t> _ertm_payload_seq{0};
    std::unique_ptr<openisac::power_control::Phase3CsiAccumulator>
        _phase3_communication_csi_accumulator;
    std::unique_ptr<openisac::power_control::Phase3CsiAccumulator>
        _phase3_monostatic_csi_accumulator;
    std::atomic<bool> _phase3_worker_running{false};
    std::thread _phase3_worker_thread;
    std::mutex _phase3_input_mutex;
    std::condition_variable _phase3_input_cv;
    std::optional<openisac::power_control::Phase3CsiSnapshot>
        _phase3_pending_csi;
    std::optional<openisac::power_control::Phase3JointCsiSnapshot>
        _phase3_pending_joint_csi;
    std::optional<openisac::power_control::Phase3CsiSnapshot>
        _phase3_pending_monostatic_csi;
    std::optional<openisac::power_control::Phase3CsiSnapshot>
        _phase3_latest_communication_csi;
    std::optional<openisac::power_control::Phase3CsiSnapshot>
        _phase3_latest_monostatic_csi;
    std::optional<std::uint64_t> _phase3_last_queued_communication_sequence;
    std::optional<std::uint64_t> _phase3_last_queued_monostatic_sequence;
    mutable std::mutex _phase3_candidate_mutex;
    std::optional<openisac::power_control::Phase3PlanCandidate>
        _phase3_latest_candidate;
    std::unique_ptr<openisac::power_control::Phase4BsPlanController>
        _phase4_plan_controller;

    // ARQ link-layer retransmission state
    bool _arq_enabled{false};
    ArqTxWindow _dl_arq_tx;     // DL TX window (BS->UE)
    ArqRxWindow _ul_arq_rx;     // UL RX window (UE->BS)
    std::mutex _arq_feedback_mutex;
    std::deque<std::vector<uint8_t>> _arq_pending_feedback; // feedback payloads to inject into DL TX
    std::atomic<uint16_t> _arq_feedback_seq{0}; // dedicated seq space for feedback frames
    std::atomic<uint64_t> _arq_profile_last_log_ms{0};
    std::atomic<uint64_t> _arq_dl_acks_received{0};
    std::atomic<uint64_t> _arq_dl_ack_released_total{0};
    std::atomic<uint64_t> _arq_dl_invalid_feedback{0};
    std::atomic<uint64_t> _arq_dl_ack_direction_mismatch{0};
    std::atomic<uint64_t> _arq_ul_intercept_payloads{0};
    std::atomic<uint64_t> _arq_ul_intercept_feedback_flags{0};
    std::atomic<uint64_t> _arq_ul_intercept_data_flags{0};
    std::atomic<uint64_t> _arq_ul_data_accepted{0};
    std::atomic<uint64_t> _arq_ul_data_duplicates{0};
    std::atomic<uint64_t> _arq_dl_packets_tracked{0};
    std::atomic<uint64_t> _arq_dl_track_failures{0};
    std::atomic<uint64_t> _arq_dl_retransmit_enqueued{0};
    std::atomic<uint64_t> _arq_dl_feedback_enqueued{0};
    std::atomic<uint64_t> _arq_dl_feedback_transmitted{0};
    std::atomic<uint64_t> _arq_dl_window_drops{0};
    std::atomic<uint64_t> _arq_dl_window_stalls{0};
    std::atomic<uint64_t> _arq_raw_udp_drops{0};
    std::atomic<uint64_t> _arq_encoded_queue_full_events{0};
    std::atomic<uint64_t> _arq_profile_frames{0};
    std::atomic<uint64_t> _arq_profile_payload_re_used{0};
    std::atomic<uint64_t> _arq_profile_packets_pulled{0};
    std::atomic<uint64_t> _arq_profile_last_tracked{0};
    std::atomic<uint64_t> _arq_profile_last_ack_released{0};
    std::atomic<uint64_t> _arq_profile_last_retx_enqueued{0};
    std::atomic<uint64_t> _arq_profile_last_raw_udp_drops{0};
    std::atomic<uint64_t> _arq_profile_last_encoded_full{0};
    std::atomic<uint64_t> _arq_profile_last_frames{0};
    std::atomic<uint64_t> _arq_profile_last_payload_re_used{0};
    std::atomic<uint64_t> _arq_profile_last_packets_pulled{0};
    std::atomic<uint16_t> _arq_dl_last_ack_base{0};
    std::atomic<uint64_t> _arq_dl_last_ack_bitmap{0};
    std::atomic<uint64_t> _arq_dl_last_ack_released{0};

    struct EncodePacketProfile {
        double header_encode_us{0.0};
        double payload_encode_us{0.0};
        double enqueue_us{0.0};
    };

    int64_t _estimate_arq_queue_delay_ms(size_t queued_packets_ahead,
                                         size_t packet_resource_elements) const {
        if (_data_resource_layout.payload_re_count == 0 ||
            _cfg.rf_sampling.sample_rate <= 0.0) {
            return 0;
        }
        const size_t packet_symbols = std::max<size_t>(
            packet_resource_elements, LdpcPacketFraming::kControlSymbols);
        const size_t packets_per_frame = std::max<size_t>(
            1, _data_resource_layout.payload_re_count / packet_symbols);
        const size_t frames_until_tx = (queued_packets_ahead / packets_per_frame) + 1;
        const double frame_ms =
            _cfg.samples_per_frame() / _cfg.rf_sampling.sample_rate * 1000.0;
        return static_cast<int64_t>(std::ceil(frame_ms * frames_until_tx));
    }

    size_t _packet_resource_elements(
        const EncodedPacket& packet,
        size_t first_resource) const
    {
        if (!packet.mixed_payload) {
            return packet.qpsk_indices.size();
        }
        if (packet.qpsk_indices.size() <
            LdpcPacketFraming::kControlSymbols) {
            throw std::runtime_error(
                "Power_Control_Phase1 packet is shorter than its control region");
        }
        const size_t payload_bits =
            packet.qpsk_indices.size() -
            LdpcPacketFraming::kControlSymbols;
        const size_t resource_count =
            _payload_subcarrier_indices_flat.size();
        if (first_resource > resource_count ||
            LdpcPacketFraming::kControlSymbols >
                resource_count - first_resource) {
            throw std::length_error(
                "Power_Control_Phase1 control region does not fit available resource elements");
        }
        const size_t payload_first =
            first_resource + LdpcPacketFraming::kControlSymbols;
        if (!packet.power_control_plan) {
            throw std::logic_error(
                "mixed packet has no Power_Control allocation plan");
        }
        return LdpcPacketFraming::kControlSymbols +
            openisac::power_control::payload_resource_elements_for_bits(
                *packet.power_control_plan,
                _payload_subcarrier_indices_flat,
                payload_first,
                payload_bits);
    }

    void _log_arq_profile_if_due(const char* reason, int64_t now_ms) {
        if (!_arq_enabled || !LOG_MOD_ON(Arq)) {
            return;
        }
        const uint64_t now = static_cast<uint64_t>(std::max<int64_t>(now_ms, 0));
        uint64_t last = _arq_profile_last_log_ms.load(std::memory_order_relaxed);
        if (last != 0 && now - last < 1000) {
            return;
        }
        if (!_arq_profile_last_log_ms.compare_exchange_strong(
                last, now, std::memory_order_relaxed, std::memory_order_relaxed)) {
            return;
        }

        size_t pending_feedback = 0;
        {
            std::lock_guard<std::mutex> lock(_arq_feedback_mutex);
            pending_feedback = _arq_pending_feedback.size();
        }

        std::vector<uint16_t> retransmit_due;
        _dl_arq_tx.get_retransmit(retransmit_due, now_ms, 64);
        const size_t outstanding = _dl_arq_tx.outstanding_count();
        const uint16_t window = _dl_arq_tx.window_size();
        const size_t raw_size = _raw_udp_buffer.size();
        const size_t raw_cap = _raw_udp_buffer.capacity();
        const size_t encoded_size = _data_packet_buffer.size();
        const size_t encoded_cap = _data_packet_buffer.capacity();
        const uint64_t tracked_total =
            _arq_dl_packets_tracked.load(std::memory_order_relaxed);
        const uint64_t ack_released_total =
            _arq_dl_ack_released_total.load(std::memory_order_relaxed);
        const uint64_t retx_total =
            _arq_dl_retransmit_enqueued.load(std::memory_order_relaxed);
        const uint64_t raw_udp_drops_total =
            _arq_raw_udp_drops.load(std::memory_order_relaxed);
        const uint64_t encoded_full_total =
            _arq_encoded_queue_full_events.load(std::memory_order_relaxed);
        const uint64_t frames_total =
            _arq_profile_frames.load(std::memory_order_relaxed);
        const uint64_t payload_re_used_total =
            _arq_profile_payload_re_used.load(std::memory_order_relaxed);
        const uint64_t packets_pulled_total =
            _arq_profile_packets_pulled.load(std::memory_order_relaxed);

        const uint64_t tracked_delta =
            tracked_total - _arq_profile_last_tracked.exchange(
                tracked_total, std::memory_order_relaxed);
        const uint64_t ack_released_delta =
            ack_released_total - _arq_profile_last_ack_released.exchange(
                ack_released_total, std::memory_order_relaxed);
        const uint64_t retx_delta =
            retx_total - _arq_profile_last_retx_enqueued.exchange(
                retx_total, std::memory_order_relaxed);
        const uint64_t raw_udp_drop_delta =
            raw_udp_drops_total - _arq_profile_last_raw_udp_drops.exchange(
                raw_udp_drops_total, std::memory_order_relaxed);
        const uint64_t encoded_full_delta =
            encoded_full_total - _arq_profile_last_encoded_full.exchange(
                encoded_full_total, std::memory_order_relaxed);
        const uint64_t frames_delta =
            frames_total - _arq_profile_last_frames.exchange(
                frames_total, std::memory_order_relaxed);
        const uint64_t payload_re_used_delta =
            payload_re_used_total - _arq_profile_last_payload_re_used.exchange(
                payload_re_used_total, std::memory_order_relaxed);
        const uint64_t packets_pulled_delta =
            packets_pulled_total - _arq_profile_last_packets_pulled.exchange(
                packets_pulled_total, std::memory_order_relaxed);
        const double frame_payload_fill_ratio =
            (frames_delta > 0 && _data_resource_layout.payload_re_count > 0)
                ? static_cast<double>(payload_re_used_delta) /
                      (static_cast<double>(frames_delta) *
                       static_cast<double>(_data_resource_layout.payload_re_count))
                : 0.0;
        const double packets_per_frame =
            frames_delta > 0
                ? static_cast<double>(packets_pulled_delta) /
                      static_cast<double>(frames_delta)
                : 0.0;

        std::ostringstream oss;
        oss << "[BS ARQ PROFILE] reason=" << reason
            << "\n  dl: outstanding=" << outstanding << "/" << window
            << " room=" << (_dl_arq_tx.has_room() ? "yes" : "no")
            << " retx_due=" << retransmit_due.size()
            << " tracked=" << tracked_total
            << " track_fail=" << _arq_dl_track_failures.load(std::memory_order_relaxed)
            << " retx_enqueued=" << retx_total
            << "\n  queues: raw_udp=" << raw_size << "/" << raw_cap
            << " encoded=" << encoded_size << "/" << encoded_cap
            << " pending_ul_ack_feedback=" << pending_feedback
            << " raw_udp_drops=" << raw_udp_drops_total
            << " encoded_full=" << encoded_full_total
            << "\n  frame: payload_fill=" << std::fixed << std::setprecision(3)
            << frame_payload_fill_ratio
            << " packets_per_frame=" << packets_per_frame << std::defaultfloat
            << "\n  dl_ack: rx=" << _arq_dl_acks_received.load(std::memory_order_relaxed)
            << " released_total=" << ack_released_total
            << " last_base=" << _arq_dl_last_ack_base.load(std::memory_order_relaxed)
            << " last_released=" << _arq_dl_last_ack_released.load(std::memory_order_relaxed)
            << " last_bitmap=0x" << std::hex
            << _arq_dl_last_ack_bitmap.load(std::memory_order_relaxed) << std::dec
            << " invalid=" << _arq_dl_invalid_feedback.load(std::memory_order_relaxed)
            << " direction_bad="
            << _arq_dl_ack_direction_mismatch.load(std::memory_order_relaxed)
            << "\n  ul_intercept: payloads="
            << _arq_ul_intercept_payloads.load(std::memory_order_relaxed)
            << " feedback_flags="
            << _arq_ul_intercept_feedback_flags.load(std::memory_order_relaxed)
            << " data_flags="
            << _arq_ul_intercept_data_flags.load(std::memory_order_relaxed)
            << "\n  ul_arq_rx: accepted="
            << _arq_ul_data_accepted.load(std::memory_order_relaxed)
            << " duplicates="
            << _arq_ul_data_duplicates.load(std::memory_order_relaxed)
            << " ack_base=" << _ul_arq_rx.ack_base()
            << " ack_bitmap=0x" << std::hex << _ul_arq_rx.ack_bitmap()
            << std::dec
            << " feedback_enqueued=" << _arq_dl_feedback_enqueued.load(std::memory_order_relaxed)
            << " feedback_tx="
            << _arq_dl_feedback_transmitted.load(std::memory_order_relaxed)
            << "\n  deltas: tracked=" << tracked_delta
            << " ack_released=" << ack_released_delta
            << " retx=" << retx_delta
            << " raw_udp_drop=" << raw_udp_drop_delta
            << " encoded_full=" << encoded_full_delta
            << "\n  stalls: window_drops="
            << _arq_dl_window_drops.load(std::memory_order_relaxed)
            << " window_stalls="
            << _arq_dl_window_stalls.load(std::memory_order_relaxed);
        LOG_G_INFO_M(Arq) << oss.str();
    }

    LatencySnapshot _take_latency_snapshot_and_reset() {
        LatencySnapshot snapshot;
        snapshot.count = _latency_accumulator.count.exchange(0, std::memory_order_acq_rel);
        snapshot.ldpc_total_ns = _latency_accumulator.ldpc_total_ns.exchange(0, std::memory_order_acq_rel);
        snapshot.mod_total_ns = _latency_accumulator.mod_total_ns.exchange(0, std::memory_order_acq_rel);
        snapshot.tx_wait_total_ns = _latency_accumulator.tx_wait_total_ns.exchange(0, std::memory_order_acq_rel);
        snapshot.e2e_total_ns = _latency_accumulator.e2e_total_ns.exchange(0, std::memory_order_acq_rel);
        return snapshot;
    }

    std::shared_ptr<SymbolVector> _acquire_symbol_frame() {
        auto* raw = new SymbolVector(_symbols_pool.acquire());
        return std::shared_ptr<SymbolVector>(raw, [this](SymbolVector* p) {
            _symbols_pool.release(std::move(*p));
            delete p;
        });
    }

    void _build_sensing_channels() {
        _sensing_startup_epochs_ready = false;
        _aggregated_sensing_sender.reset();
        if (radio_is_sim(_cfg) && !_cfg.simulation.enable_sensing_rx) {
            if (_cfg.power_control.phase3.use_monostatic_csi) {
                throw std::invalid_argument(
                    "optimizer_sensing_csi_source=monostatic requires simulation.enable_sensing_rx=true");
            }
            _sensing_channels.clear();
            LOG_G_INFO_M(Sensing) << "[Sensing] disabled in simulation (simulation.enable_sensing_rx=false).";
            return;
        }
        std::vector<uint32_t> aggregate_channel_ids;
        aggregate_channel_ids.reserve(_cfg.sensing.rx_channels.size());
        for (uint32_t i = 0; i < _cfg.sensing.rx_channels.size(); ++i) {
            const auto& ch_cfg = _cfg.sensing.rx_channels[i];
            if (!ch_cfg.enable_sensing_output || ch_cfg.enable_system_delay_estimation) {
                continue;
            }
            aggregate_channel_ids.push_back(i);
        }
        if (!aggregate_channel_ids.empty()) {
            _aggregated_sensing_sender = std::make_shared<AggregatedSensingDataSender>(
                _cfg.network_output.mono_sensing_ip,
                _cfg.network_output.mono_sensing_port,
                std::move(aggregate_channel_ids),
                true,
                8,
                _cfg.sensing.on_wire_format);
            LOG_G_INFO_M(SensingAggregate) << "[Sensing Aggregate] enabled for "
                         << _aggregated_sensing_sender->channel_count()
                         << " channels -> " << _cfg.network_output.mono_sensing_ip
                         << ':' << _cfg.network_output.mono_sensing_port;
        }

        _sensing_channels.clear();
        _sensing_channels.reserve(_cfg.sensing.rx_channels.size());
        bool optimizer_sink_attached = false;
        for (uint32_t i = 0; i < _cfg.sensing.rx_channels.size(); ++i) {
            auto channel = std::make_unique<SensingChannel>(
                _cfg,
                _cfg.sensing.rx_channels[i],
                SensingChannel::SensingRole::Monostatic,
                _cfg.network_output.mono_sensing_ip,
                _cfg.network_output.mono_sensing_port,
                i,
                _running,
                _aggregated_sensing_sender,
                _shared_batch_reset_symbol,
                [this]() {
                    const uint64_t frame_len = (_cfg.ofdm.num_symbols == 0) ? 1u : static_cast<uint64_t>(_cfg.ofdm.num_symbols);
                    constexpr uint64_t kResetLeadFrames = 4;
                    const uint64_t reset_symbol =
                        _next_frame_start_symbol.load(std::memory_order_relaxed) +
                        kResetLeadFrames * frame_len;
                    uint64_t current = _shared_batch_reset_symbol->load(std::memory_order_relaxed);
                    while (current < reset_symbol &&
                           !_shared_batch_reset_symbol->compare_exchange_weak(
                               current, reset_symbol, std::memory_order_relaxed)) {
                    }
                    LOG_G_WARN_M(SensingAggregate) << "[Sensing Aggregate] scheduled batch reset at symbol "
                                 << _shared_batch_reset_symbol->load(std::memory_order_relaxed);
                },
                [this](const std::string&, int) {
                    if (_aggregated_sensing_sender) {
                        if (_control_handler.send_heartbeat_to_last_peer()) {
                            return;
                        }
                        _control_handler.send_heartbeat();
                        return;
                    }
                    _control_handler.send_heartbeat();
                },
                [](size_t) {
                    return std::nullopt;
                },
                &_offline_recorder
            );
            channel->apply_shared_cfg(_shared_sensing_cfg);
            if (_cfg.power_control.phase3.use_monostatic_csi &&
                i == _cfg.power_control.phase3.monostatic_channel) {
                if (_cfg.sensing.rx_channels[i].enable_system_delay_estimation) {
                    throw std::invalid_argument(
                        "optimizer monostatic channel cannot be delay-estimation-only");
                }
                channel->set_channel_power_sink(
                    [this](std::vector<double>&& gains, std::uint64_t frame) {
                        _handle_latest_monostatic_power_gains(
                            std::move(gains), frame);
                    });
                optimizer_sink_attached = true;
            }
            _sensing_channels.push_back(std::move(channel));
        }
        if (_cfg.power_control.phase3.use_monostatic_csi &&
            !optimizer_sink_attached) {
            throw std::invalid_argument(
                "optimizer_monostatic_channel is not configured");
        }
    }

    void _init_uplink_debug_publishers() {
        _uplink_channel_pub = std::make_unique<ZmqByteSender>(
            _cfg.network_output.uplink_channel_ip, static_cast<uint16_t>(_cfg.network_output.uplink_channel_port));
        _uplink_pdf_pub = std::make_unique<ZmqByteSender>(
            _cfg.network_output.uplink_pdf_ip, static_cast<uint16_t>(_cfg.network_output.uplink_pdf_port));
        _uplink_constellation_pub = std::make_unique<ZmqByteSender>(
            _cfg.network_output.uplink_constellation_ip, static_cast<uint16_t>(_cfg.network_output.uplink_constellation_port));
        if (uplink_self_channel_debug_enabled(_cfg)) {
            _uplink_self_channel_pub = std::make_unique<ZmqByteSender>(
                _cfg.network_output.uplink_self_channel_ip, static_cast<uint16_t>(_cfg.network_output.uplink_self_channel_port));
            _uplink_self_pdf_pub = std::make_unique<ZmqByteSender>(
                _cfg.network_output.uplink_self_pdf_ip, static_cast<uint16_t>(_cfg.network_output.uplink_self_pdf_port));
        }
        LOG_G_INFO_M(UlRx) << "[UL-RX] debug ZMQ streams: channel="
                     << _cfg.network_output.uplink_channel_ip << ':' << _cfg.network_output.uplink_channel_port
                     << ", pdf=" << _cfg.network_output.uplink_pdf_ip << ':' << _cfg.network_output.uplink_pdf_port
                     << ", constellation=" << _cfg.network_output.uplink_constellation_ip << ':'
                     << _cfg.network_output.uplink_constellation_port;
        if (uplink_self_channel_debug_enabled(_cfg)) {
            LOG_G_INFO_M(UlRx) << "[UL-RX] self-channel debug streams: channel="
                         << _cfg.network_output.uplink_self_channel_ip << ':' << _cfg.network_output.uplink_self_channel_port
                         << ", pdf=" << _cfg.network_output.uplink_self_pdf_ip << ':'
                         << _cfg.network_output.uplink_self_pdf_port;
        }
    }

    void _attach_uplink_debug_sinks() {
        if (!_uplink_rx) return;
        const bool self_debug_enabled = uplink_self_channel_debug_enabled(_cfg);
        if (!_uplink_channel_pub || !_uplink_pdf_pub || !_uplink_constellation_pub ||
            (self_debug_enabled &&
             (!_uplink_self_channel_pub || !_uplink_self_pdf_pub))) {
            _init_uplink_debug_publishers();
        }
        auto channel_sink = [this](AlignedVector&& data) {
            _uplink_channel_sender.add_data(std::move(data));
        };
        auto pdf_sink = [this](AlignedVector&& data) {
            _uplink_pdf_sender.add_data(std::move(data));
        };
        auto constellation_sink = [this](AlignedVector&& data) {
            _uplink_constellation_sender.add_data(std::move(data));
        };
        if (self_debug_enabled) {
            _uplink_rx->set_debug_sinks(
                channel_sink,
                pdf_sink,
                constellation_sink,
                [this](AlignedVector&& data) {
                    _uplink_self_channel_sender.add_data(std::move(data));
                },
                [this](AlignedVector&& data) {
                    _uplink_self_pdf_sender.add_data(std::move(data));
                });
            return;
        }
        _uplink_rx->set_debug_sinks(channel_sink, pdf_sink, constellation_sink);
    }

    void _store_ertm_uplink_channel_freq(const AlignedVector& channel_freq) {
        if (!_cfg.uplink.ertm_to_enable || channel_freq.size() != _cfg.ofdm.fft_size) {
            return;
        }
        _ertm_latest_ul_channel.store(channel_freq);
    }

    void _handle_latest_uplink_channel_freq(
        const AlignedVector& channel_freq)
    {
        _store_ertm_uplink_channel_freq(channel_freq);
        if (!_phase3_communication_csi_accumulator) return;
        std::unique_lock<std::mutex> collection_lock(_phase3_input_mutex, std::defer_lock);
        if (_one_shot()) {
            if (_one_shot_state.load() != OneShotState::Collecting) return;
            collection_lock.lock();
            if (_one_shot_state.load() != OneShotState::Collecting) return;
        }
        if (_phase4_plan_controller &&
            _phase4_plan_controller->pending_plan().has_value()) {
            return;
        }
        try {
            auto snapshot =
                _phase3_communication_csi_accumulator->ingest_channel_estimate(
                    channel_freq.data(),
                    channel_freq.size(),
                    _next_tx_frame_seq.load(std::memory_order_relaxed));
            if (_one_shot())
                _one_shot_communication_count = _phase3_communication_csi_accumulator->observation_count();
            if (!snapshot.has_value()) return;
            if (_one_shot()) snapshot->update_sequence = ++_one_shot_uplink_sequence;
            snapshot->received_steady_ms=openisac::power_control::csi_steady_ms();
            snapshot->measured_steady_ms=snapshot->received_steady_ms;
            openisac::offline::RecorderEvent csi_event;
            csi_event.event="communication_csi_received_bs";
            csi_event.detail="source=uplink_reciprocity, csi_sequence="+std::to_string(snapshot->update_sequence);
            csi_event.air_frame_seq=snapshot->source_air_frame;
            _offline_recorder.emit_event(std::move(csi_event));
            bool queued = false;
            {
                if (!collection_lock.owns_lock()) collection_lock.lock();
                _phase3_latest_communication_csi = std::move(*snapshot);
                queued = _queue_phase3_input_locked();
            }
            if (queued) _phase3_input_cv.notify_one();
        } catch (const std::exception& error) {
            LOG_G_WARN_M(Sensing)
                << "[Power_Control_Phase3] communication CSI rejected: "
                << error.what();
        }
    }

    void _handle_latest_monostatic_power_gains(
        std::vector<double>&& power_gains,
        std::uint64_t source_air_frame)
    {
        if (!_phase3_monostatic_csi_accumulator) return;
        std::unique_lock<std::mutex> collection_lock(_phase3_input_mutex, std::defer_lock);
        if (_one_shot()) {
            if (_one_shot_state.load() != OneShotState::Collecting) return;
            collection_lock.lock();
            if (_one_shot_state.load() != OneShotState::Collecting ||
                source_air_frame < _one_shot_first_frame) return;
        }
        if (_phase4_plan_controller &&
            _phase4_plan_controller->pending_plan().has_value()) {
            return;
        }
        try {
            auto snapshot =
                _phase3_monostatic_csi_accumulator->ingest_power_gains(
                    power_gains.data(),
                    power_gains.size(),
                    source_air_frame);
            if (_one_shot())
                _one_shot_sensing_count = _phase3_monostatic_csi_accumulator->observation_count();
            if (!snapshot.has_value()) return;
            snapshot->received_steady_ms=openisac::power_control::csi_steady_ms();
            snapshot->measured_steady_ms=snapshot->received_steady_ms;
            bool queued = false;
            {
                if (!collection_lock.owns_lock()) collection_lock.lock();
                _phase3_latest_monostatic_csi = std::move(*snapshot);
                queued = _queue_phase3_input_locked();
            }
            if (queued) _phase3_input_cv.notify_one();
        } catch (const std::exception& error) {
            LOG_G_WARN_M(Sensing)
                << "[Power_Control_Phase3] monostatic CSI rejected: "
                << error.what();
        }
    }

    bool _queue_phase3_input_locked() {
        if (_one_shot()) {
            if (_one_shot_state.load() != OneShotState::Collecting) return false;
            if (_one_shot_tx_gain != _measurement_tx_gain_x10.load()) {
                _fail_one_shot_collection_locked("TX gain changed during collection");
                return false;
            }
            const auto minimum = _cfg.power_control.phase3.csi_min_observations;
            if (_one_shot_communication_count < minimum ||
                (_cfg.power_control.phase3.use_monostatic_csi && _one_shot_sensing_count < minimum)) return false;
        }
        if (openisac::power_control::uses_only_monostatic_csi(_cfg.power_control.phase3)) {
            if (!_phase3_latest_monostatic_csi.has_value()) return false;
            const auto monostatic_sequence =
                _phase3_latest_monostatic_csi->update_sequence;
            if (_phase3_last_queued_monostatic_sequence.has_value() &&
                *_phase3_last_queued_monostatic_sequence ==
                    monostatic_sequence) {
                return false;
            }
            _phase3_pending_monostatic_csi =
                *_phase3_latest_monostatic_csi;
            _phase3_last_queued_monostatic_sequence = monostatic_sequence;
            return true;
        }
        if (!_phase3_latest_communication_csi.has_value()) return false;
        const auto communication_sequence =
            _phase3_latest_communication_csi->update_sequence;
        if (_phase3_last_queued_communication_sequence.has_value() &&
            *_phase3_last_queued_communication_sequence ==
                communication_sequence) {
            return false;
        }
        if (!_cfg.power_control.phase3.use_monostatic_csi) {
            _phase3_pending_csi = *_phase3_latest_communication_csi;
            if (_one_shot()) _one_shot_state.store(OneShotState::Solving);
            _phase3_last_queued_communication_sequence =
                communication_sequence;
            return true;
        }
        if (!_phase3_latest_monostatic_csi.has_value()) return false;
        const auto communication_frame =
            _phase3_latest_communication_csi->source_air_frame;
        const auto monostatic_frame =
            _phase3_latest_monostatic_csi->source_air_frame;
        const auto age = communication_frame > monostatic_frame
            ? communication_frame - monostatic_frame
            : monostatic_frame - communication_frame;
        if (age > _cfg.power_control.phase3.joint_csi_max_age_frames) {
            return false;
        }
        _phase3_pending_joint_csi =
            openisac::power_control::Phase3JointCsiSnapshot{
                *_phase3_latest_communication_csi,
                *_phase3_latest_monostatic_csi};
        if (_one_shot()) _one_shot_state.store(OneShotState::Solving);
        _phase3_last_queued_communication_sequence = communication_sequence;
        return true;
    }

    void _start_phase3_worker() {
        if ((!_phase3_communication_csi_accumulator &&
             !_phase3_monostatic_csi_accumulator && !_uses_downlink_feedback()) ||
            _phase3_worker_running.exchange(true)) {
            return;
        }
        _phase3_worker_thread = std::thread(
            &BSEngine::_phase3_worker_proc, this);
    }

    void _stop_phase3_worker() {
        if (!_phase3_worker_running.exchange(false)) return;
        _phase3_input_cv.notify_all();
        if (_phase3_worker_thread.joinable()) {
            _phase3_worker_thread.join();
        }
        std::lock_guard<std::mutex> lock(_phase3_input_mutex);
        _phase3_pending_csi.reset();
        _phase3_pending_joint_csi.reset();
        _phase3_pending_monostatic_csi.reset();
    }

    void _phase3_worker_proc() {
        while (true) {
            std::uint64_t collection_id;
            std::optional<openisac::power_control::Phase3CsiSnapshot>
                snapshot;
            std::optional<openisac::power_control::Phase3JointCsiSnapshot>
                joint_snapshot;
            std::optional<openisac::power_control::Phase3CsiSnapshot>
                monostatic_snapshot;
            {
                std::unique_lock<std::mutex> lock(_phase3_input_mutex);
                _phase3_input_cv.wait(lock, [this]() {
                    return !_phase3_worker_running.load(
                               std::memory_order_relaxed) ||
                        _phase3_pending_csi.has_value() ||
                        _phase3_pending_joint_csi.has_value() ||
                        _phase3_pending_monostatic_csi.has_value();
                });
                if (!_phase3_worker_running.load(
                        std::memory_order_relaxed)) {
                    break;
                }
                collection_id = _one_shot_collection_id;
                if (_phase3_pending_joint_csi.has_value()) {
                    joint_snapshot =
                        std::move(*_phase3_pending_joint_csi);
                    _phase3_pending_joint_csi.reset();
                } else if (_phase3_pending_monostatic_csi.has_value()) {
                    monostatic_snapshot =
                        std::move(*_phase3_pending_monostatic_csi);
                    _phase3_pending_monostatic_csi.reset();
                } else {
                    snapshot = std::move(*_phase3_pending_csi);
                    _phase3_pending_csi.reset();
                }
            }
            if (!_one_shot() && _phase4_plan_controller &&
                _phase4_plan_controller->pending_plan().has_value()) {
                continue;
            }
            try {
                const auto solve_started=openisac::power_control::csi_steady_ms();
                if(joint_snapshot) _validate_communication_snapshot(joint_snapshot->communication);
                else if(snapshot) _validate_communication_snapshot(*snapshot);
                openisac::power_control::Phase3PlanCandidate candidate;
                auto& result = candidate.optimization;
                std::shared_ptr<PreparedIdlePlan> prepared_idle;
                bool next_frame_required = false;
                std::uint64_t valid_until_frame = 0;
                double solve_ms = 0;
                constexpr unsigned max_backoff_retries = 3;
                for (unsigned attempt = 0; ; ++attempt) {
                    const auto attempt_started = attempt == 0 ? solve_started :
                        openisac::power_control::csi_steady_ms();
                    if (monostatic_snapshot.has_value()) {
                        candidate = openisac::power_control::
                            generate_phase3_standalone_monostatic_plan_candidate(
                                *monostatic_snapshot,
                                _cfg.power_control.phase3);
                    } else if (joint_snapshot.has_value()) {
                        candidate = openisac::power_control::
                            generate_phase3_plan_candidate(
                                *joint_snapshot, _cfg.power_control.phase3);
                    } else {
                        candidate = openisac::power_control::
                            generate_phase3_plan_candidate(
                                *snapshot, _cfg.power_control.phase3);
                    }
                    solve_ms += openisac::power_control::csi_steady_ms() - attempt_started;
                    const auto& feedback_cfg = _cfg.power_control.phase3.communication_csi;
                    next_frame_required = feedback_cfg.require_next_frame &&
                        !candidate.standalone_monostatic &&
                        candidate.csi.communication_source ==
                            openisac::power_control::CommunicationCsiSource::DownlinkFeedback;
                    if (next_frame_required)
                        result.plan.activation_frame = candidate.csi.source_air_frame + 1;
                    valid_until_frame = (_one_shot() || candidate.standalone_monostatic)
                        ? std::numeric_limits<std::uint64_t>::max()
                        : candidate.csi.source_air_frame + (next_frame_required ? 1 : feedback_cfg.max_age_frames);
                    // Publish all expensive cache/IFFT work before this plan can be
                    // announced or activated. Only modulation consumes its PRNG.
                    prepared_idle = _phase3_idle_builder->prepare(
                        _symbol_templates, _payload_subcarrier_indices_flat,
                        result.plan, power_control_digital_backoff(result.plan, _cfg.power_control.phase3.allocation_subcarriers),
                        valid_until_frame,
                        (_one_shot() || candidate.standalone_monostatic) ? std::numeric_limits<double>::infinity() :
                            candidate.csi.measured_steady_ms + _cfg.power_control.phase3.communication_csi.max_age_ms,
                        candidate.standalone_monostatic ? std::numeric_limits<double>::quiet_NaN() :
                            _measurement_tx_gain_x10.load(std::memory_order_relaxed)/10.0);
                    if (!_one_shot() || candidate.standalone_monostatic ||
                        candidate.csi.communication_source !=
                            openisac::power_control::CommunicationCsiSource::DownlinkFeedback)
                        break;
                    const double scale = prepared_idle->fallback->reference_scale;
                    const bool passed = openisac::power_control::check_one_shot_backoff(
                        candidate, _cfg.power_control.phase3, scale);
                    LOG_G_INFO_M(Sensing) << "[OneShot BER] attempt=" << attempt + 1
                        << " tx_scale=" << scale << " passed=" << passed;
                    if (passed) break;
                    if (attempt >= max_backoff_retries) {
                        std::size_t failed = 0, worst = 0;
                        double deficit = 0;
                        for (std::size_t k = 0; k < result.ber_minimum_power.size(); ++k) {
                            const double gap = result.ber_minimum_power[k] - result.plan.power_linear[k];
                            if (gap <= 1e-8) continue;
                            ++failed;
                            if (gap > deficit) { deficit = gap; worst = k; }
                        }
                        std::ostringstream reason;
                        reason << "one_shot_ber_failed_after_backoff_retries, attempts=" << attempt + 1
                               << ", failed_bins=" << failed << ", worst_fft_bin=" << worst
                               << ", required_power=" << result.ber_minimum_power[worst]
                               << ", allocated_power=" << result.plan.power_linear[worst];
                        (joint_snapshot ? joint_snapshot->communication : *snapshot) = std::move(candidate.csi);
                        throw std::runtime_error(reason.str());
                    }
                    // Preserve the original unit-scale measurements across retries.
                    auto& input = joint_snapshot ? joint_snapshot->communication : *snapshot;
                    input = std::move(candidate.csi);
                    prepared_idle.reset();
                }
                const auto plan_id = result.plan.plan_id;
                const auto activation_frame = result.plan.activation_frame;
                const auto source_frame = candidate.sensing_csi.has_value()
                    ? std::max(
                        candidate.csi.source_air_frame,
                        candidate.sensing_csi->source_air_frame)
                    : candidate.csi.source_air_frame;
                const auto rate = result.achieved_average_rate;
                const auto maximum_power = result.maximum_power;
                openisac::power_control::apply_phase3_tx_reference_scale(candidate,
                    _cfg.power_control.phase3, prepared_idle->fallback->reference_scale);
                if(!candidate.standalone_monostatic) {
                    if (next_frame_required &&
                        _next_tx_frame_seq.load(std::memory_order_relaxed) > valid_until_frame) {
                        throw std::runtime_error("csi_next_frame_deadline_missed_at_plan_ready");
                    }
                    if (!_one_shot()) _validate_communication_snapshot(candidate.csi);
                    if(!_one_shot() && candidate.csi.communication_source==openisac::power_control::CommunicationCsiSource::DownlinkFeedback &&
                        prepared_idle->fallback->reference_scale+1e-7<candidate.csi.candidate_scale_floor)
                        throw std::runtime_error("csi_candidate_tx_scale_below_bound");
                }
                std::unique_lock<std::mutex> collection_lock(_phase3_input_mutex, std::defer_lock);
                if (_one_shot()) {
                    collection_lock.lock();
                    if (collection_id != _one_shot_collection_id) continue;
                    if (_one_shot_tx_gain != _measurement_tx_gain_x10.load()) {
                        throw std::runtime_error("TX gain changed during one-shot solve");
                    }
                }
                bool staged = false;
                {
                    std::lock_guard<std::mutex> lock(_prepared_idle_mutex);
                    staged = !_one_shot() && _phase4_plan_controller &&
                    (_cfg.power_control.phase3.standalone_monostatic
                        ? _phase4_plan_controller->stage_local_candidate(
                            result.plan)
                        : _phase4_plan_controller->stage_candidate(
                            result.plan,
                            valid_until_frame,
                            candidate.standalone_monostatic ? std::numeric_limits<double>::infinity() :
                                candidate.csi.measured_steady_ms + _cfg.power_control.phase3.communication_csi.max_age_ms));
                    if (staged || _one_shot()) {
                        _prepared_idle_plans[plan_id] = std::move(prepared_idle);
                        const auto retained = _phase4_plan_controller->retained_plan_ids();
                        for (auto it = _prepared_idle_plans.begin(); it != _prepared_idle_plans.end();) {
                            if (it->first == plan_id || std::find(retained.begin(), retained.end(), it->first) != retained.end())
                                ++it;
                            else
                                it = _prepared_idle_plans.erase(it);
                        }
                    }
                }
                if (staged) {
                    openisac::offline::RecorderEvent staged_event;
                    staged_event.event = _cfg.power_control.phase3.standalone_monostatic
                        ? "power_control_plan_staged_local"
                        : "power_control_plan_staged";
                    staged_event.detail =
                        "plan_id=" + std::to_string(plan_id) +
                        ", activation_frame=" +
                        std::to_string(activation_frame);
                    staged_event.air_frame_seq = source_frame;
                    _offline_recorder.emit_event(std::move(staged_event));
                    LOG_G_INFO_M(Sensing)
                        << (_cfg.power_control.phase3.standalone_monostatic
                                ? "[Power_Control_Phase4] locally staged plan_id="
                                : "[Power_Control_Phase4] staged plan_id=")
                        << plan_id;
                }
                std::ostringstream detail;
                detail << "plan_id=" << plan_id
                       << ", status=" << candidate.status
                       << ", source_air_frame=" << source_frame
                       << ", activation_frame=" << activation_frame
                       << ", csi_raw_min="
                       << candidate.csi.raw_minimum_gain
                       << ", csi_raw_mean="
                       << candidate.csi.raw_mean_gain
                       << ", csi_raw_max="
                       << candidate.csi.raw_maximum_gain
                       << ", sensing_csi_source="
                       << (candidate.standalone_monostatic
                               ? "monostatic_standalone"
                               : candidate.sensing_csi.has_value()
                               ? "monostatic"
                               : "analytic");
                if (candidate.standalone_monostatic) {
                    detail
                        << ", communication_ber_constraints=disabled"
                        << ", constellation_rate_constraint="
                        << result.plan.minimum_average_rate;
                }
                if (candidate.sensing_csi.has_value()) {
                    const auto sensing_frame =
                        candidate.sensing_csi->source_air_frame;
                    const auto csi_age = candidate.csi.source_air_frame >
                            sensing_frame
                        ? candidate.csi.source_air_frame - sensing_frame
                        : sensing_frame - candidate.csi.source_air_frame;
                    detail << ", monostatic_source_air_frame="
                           << sensing_frame
                           << (candidate.standalone_monostatic
                                   ? ""
                                   : ", joint_csi_age_frames=" +
                                       std::to_string(csi_age))
                           << ", sensing_csi_raw_mean="
                           << candidate.sensing_csi->raw_mean_gain
                           << ", channel_weighted_sensing_metric="
                           << candidate.channel_weighted_sensing_metric;
                }
                detail << ", communication_csi_source=" << (candidate.standalone_monostatic ? "none" :
                    openisac::power_control::to_string(candidate.csi.communication_source))
                       << ", token=" << candidate.csi.feedback_token << ", csi_sequence=" << candidate.csi.update_sequence
                       << ", solve_ms=" << solve_ms;
                detail
                       << ", average_rate=" << rate
                       << ", maximum_power=" << maximum_power
                       << ", "
                       << power_control_allocation_summary(result.plan,
                              _one_shot() ? _cfg.power_control.phase3.allocation_subcarriers :
                                            std::vector<std::size_t>{});
                if (_cfg.power_control.phase3.optimizer.paper_mf)
                    detail << ", objective_model=" << candidate.objective_model
                           << ", payload_bins=" << _cfg.power_control.phase3.allocation_subcarriers.size()
                           << ", mf_eq51_cost=" << result.objective
                           << ", mf_eq35_sinr_linear=" << result.sensing_metric;
                openisac::offline::RecorderEvent event;
                event.event = "power_control_candidate_generated";
                event.detail = detail.str();
                event.air_frame_seq = source_frame;
                _offline_recorder.emit_event(std::move(event));
                LOG_G_INFO_M(Sensing)
                    << "[Power_Control_Phase3] " << detail.str();
                if (_one_shot()) {
                    _one_shot_plan = result.plan;
                    _one_shot_plan_tag = openisac::power_control::allocation_plan_tag(result.plan);
                    {
                        std::lock_guard<std::mutex> candidate_lock(_phase3_candidate_mutex);
                        _phase3_latest_candidate = std::move(candidate);
                    }
                    _one_shot_state.store(OneShotState::Ready);
                } else {
                    std::lock_guard<std::mutex> lock(_phase3_candidate_mutex);
                    _phase3_latest_candidate = std::move(candidate);
                }
            } catch (const std::exception& error) {
                if (_one_shot()) {
                    std::lock_guard<std::mutex> lock(_phase3_input_mutex);
                    if (collection_id != _one_shot_collection_id) continue;
                    _one_shot_state.store(OneShotState::CollectionFailed);
                }
                openisac::offline::RecorderEvent event;
                event.event = "power_control_candidate_failed";
                const auto& failed_csi = joint_snapshot ? joint_snapshot->communication :
                    monostatic_snapshot ? *monostatic_snapshot : *snapshot;
                const auto summary = _csi_failure_summary(&failed_csi);
                event.detail = std::string(error.what()) + ", " + summary;
                event.air_frame_seq = monostatic_snapshot.has_value()
                    ? monostatic_snapshot->source_air_frame
                    : joint_snapshot.has_value()
                    ? std::max(
                        joint_snapshot->communication.source_air_frame,
                        joint_snapshot->monostatic.source_air_frame)
                    : snapshot->source_air_frame;
                _offline_recorder.emit_event(std::move(event));
                LOG_G_WARN_M(Sensing)
                    << "[Power_Control_Phase3] optimizer failed: "
                    << error.what();
                LOG_G_WARN_M(Sensing) << "[Power_Control_Phase3] " << summary;
            }
        }
    }

    bool _try_inject_ertm_payload() {
        if (!_cfg.uplink.ertm_to_enable || !_uplink_rx || !_cfg.uplink.enabled) {
            return false;
        }
        const uint64_t current_frame = _next_tx_frame_seq.load(std::memory_order_relaxed);
        const uint64_t interval =
            std::max<uint64_t>(1, static_cast<uint64_t>(_cfg.uplink.ertm_report_interval_frames));
        if (_ertm_last_injected_frame != std::numeric_limits<uint64_t>::max() &&
            current_frame < _ertm_last_injected_frame + interval) {
            return false;
        }

        AlignedVector channel_freq;
        if (!_ertm_latest_ul_channel.load(channel_freq)) {
            return false;
        }

        const uint32_t seq = _ertm_payload_seq.fetch_add(1, std::memory_order_relaxed);
        const int32_t duti = _bs_dl_ul_timing_diff.load(std::memory_order_relaxed);
        std::vector<uint8_t> payload;
        std::string pack_error;
        if (!ErtmTimingPayload::pack(
                seq,
                static_cast<uint32_t>(_cfg.ofdm.fft_size),
                _cfg.rf_sampling.sample_rate,
                duti,
                channel_freq,
                payload,
                &pack_error)) {
            LOG_G_WARN_M(Ertm) << "[eRTM] failed to pack TO payload; dropping measurement: "
                         << pack_error;
            _ertm_last_injected_frame = current_frame;
            return false;
        }

        const size_t payload_blocks = LdpcPacketFraming::payload_blocks_for_len(payload.size());
        const size_t packet_qpsk_symbols = LdpcPacketFraming::packet_qpsk_symbols(payload_blocks);
        if (packet_qpsk_symbols > _data_resource_layout.payload_re_count) {
            LOG_G_WARN_M(Ertm) << "[eRTM] TO payload does not fit in one downlink frame; dropping measurement"
                         << ": payload_bytes=" << payload.size()
                         << ", qpsk_syms=" << packet_qpsk_symbols
                         << ", frame_capacity=" << _data_resource_layout.payload_re_count;
            _ertm_last_injected_frame = current_frame;
            return false;
        }

        EncodePacketProfile profile;
        const bool enqueued = _encode_and_enqueue_payload(
            payload.data(), payload.size(), 0, false, profile, false, false,
            LdpcPacketFraming::kFlagErtmTiming);
        if (enqueued) {
            _ertm_last_injected_frame = current_frame;
            if (LOG_MOD_ON(Ertm) && (seq == 0 || (seq % 64u) == 0u)) {
                LOG_G_INFO_M(Ertm) << "[eRTM] injected TO payload seq=" << seq
                             << ", duti_samples=" << duti
                             << ", fft_size=" << _cfg.ofdm.fft_size
                             << ", payload_bytes=" << payload.size();
            }
        }
        return enqueued;
    }

    void _schedule_shared_sensing_update(std::function<void(SharedSensingRuntime&)> updater) {
        auto same_runtime_values = [](const SharedSensingRuntime& lhs, const SharedSensingRuntime& rhs) {
            return lhs.sensing_symbol_stride == rhs.sensing_symbol_stride &&
                   lhs.enable_mti == rhs.enable_mti &&
                   lhs.skip_sensing_fft == rhs.skip_sensing_fft &&
                   lhs.cfar_enabled == rhs.cfar_enabled &&
                   lhs.cfar_train_doppler == rhs.cfar_train_doppler &&
                   lhs.cfar_train_range == rhs.cfar_train_range &&
                   lhs.cfar_guard_doppler == rhs.cfar_guard_doppler &&
                   lhs.cfar_guard_range == rhs.cfar_guard_range &&
                   lhs.cfar_alpha_db == rhs.cfar_alpha_db &&
                   lhs.cfar_min_range_bin == rhs.cfar_min_range_bin &&
                   lhs.cfar_dc_exclusion_bins == rhs.cfar_dc_exclusion_bins &&
                   lhs.cfar_min_power_db == rhs.cfar_min_power_db &&
                   lhs.cfar_os_rank_percent == rhs.cfar_os_rank_percent &&
                   lhs.cfar_os_suppress_doppler == rhs.cfar_os_suppress_doppler &&
                   lhs.cfar_os_suppress_range == rhs.cfar_os_suppress_range &&
                   lhs.micro_doppler_enabled == rhs.micro_doppler_enabled &&
                   lhs.micro_doppler_range_bin == rhs.micro_doppler_range_bin;
        };
        SharedSensingRuntime snapshot;
        uint64_t next_symbol = 0;
        bool duplicate = false;
        {
            std::lock_guard<std::mutex> lock(_shared_sensing_cfg_mutex);
            SharedSensingRuntime updated = _shared_sensing_cfg;
            updater(updated);
            if (same_runtime_values(updated, _shared_sensing_cfg)) {
                snapshot = _shared_sensing_cfg;
                duplicate = true;
            } else {
                _shared_sensing_cfg = updated;
                _shared_sensing_cfg.generation++;
                next_symbol = _next_frame_start_symbol.load(std::memory_order_relaxed);
                if (_cfg.ofdm.num_symbols == 0) {
                    _shared_sensing_cfg.apply_symbol_index = next_symbol;
                } else {
                    const uint64_t frame_len = static_cast<uint64_t>(_cfg.ofdm.num_symbols);
                    const uint64_t boundary = ((next_symbol + frame_len - 1) / frame_len) * frame_len;
                    _shared_sensing_cfg.apply_symbol_index = boundary;
                }
                snapshot = _shared_sensing_cfg;
            }
        }
        if (duplicate) {
            return;
        }
        for (auto& ch : _sensing_channels) {
            ch->apply_shared_cfg(snapshot);
        }
    }

    void _set_alignment_for_channel(uint32_t ch_id, int32_t value) {
        if (ch_id >= _sensing_channels.size()) {
            LOG_G_WARN_M(Sensing) << "Invalid sensing channel id for ALGN: " << ch_id;
            return;
        }
        if (_timed_sensing && value != _cfg.sensing.rx_channels.front().alignment)
            _timed_sensing->use_continuous();
        _sensing_channels[ch_id]->set_alignment(value);
    }

    void _set_target_alignment_for_channel(uint32_t ch_id, int32_t value) {
        if (ch_id >= _sensing_channels.size()) {
            LOG_G_WARN_M(Sensing) << "Invalid sensing channel id for target ALGN: " << ch_id;
            return;
        }
        _sensing_channels[ch_id]->set_target_alignment(value);
    }

    void _set_rx_gain_for_channel(uint32_t ch_id, double gain_db) {
        if (ch_id >= _sensing_channels.size()) {
            LOG_G_WARN_M(Sensing) << "Invalid sensing channel id for RXGN: " << ch_id;
            return;
        }
        _sensing_channels[ch_id]->set_rx_gain(gain_db, nullptr);
    }

    SharedSensingRuntime _viewer_params_snapshot() {
        std::lock_guard<std::mutex> lock(_shared_sensing_cfg_mutex);
        return _shared_sensing_cfg;
    }

    SensingViewerParamsPacket _make_viewer_params_packet() {
        const SharedSensingRuntime snapshot = _viewer_params_snapshot();
        const bool aggregated_stream = static_cast<bool>(_aggregated_sensing_sender);
        const uint32_t stream_channel_count = aggregated_stream
            ? _aggregated_sensing_sender->channel_count()
            : 1u;
        const uint32_t stream_channel_mask = aggregated_stream
            ? _aggregated_sensing_sender->channel_mask()
            : 0x1u;
        // In sim mode supply the physical antenna spacing so the viewer can auto-set AoA.
        const double antenna_spacing_m = radio_is_sim(_cfg)
            ? (_cfg.simulation.array_spacing_m > 0.0
                   ? _cfg.simulation.array_spacing_m
                   : (_cfg.simulation.array_spacing_lambda * 3e8 /
                      (_cfg.downlink.center_freq > 0.0 ? _cfg.downlink.center_freq : 1.0)))
            : 0.0;
        const SensingViewerParamsPacket packet = make_sensing_viewer_params_packet(
            _cfg,
            snapshot.skip_sensing_fft,
            snapshot.enable_mti,
            snapshot.cfar_os_rank_percent,
            snapshot.cfar_os_suppress_doppler,
            snapshot.cfar_os_suppress_range,
            false,
            stream_channel_count,
            stream_channel_mask,
            aggregated_stream,
            antenna_spacing_m);
        return packet;
    }

    void _send_viewer_params() {
        const SensingViewerParamsPacket packet = _make_viewer_params_packet();
        _control_handler.send_sensing_viewer_params(
            _cfg.network_output.mono_sensing_ip,
            _cfg.network_output.mono_sensing_port,
            packet);
    }

    void _send_viewer_params(const ControlCommandHandler::ControlPeer& peer) {
        const SensingViewerParamsPacket packet = _make_viewer_params_packet();
        _control_handler.send_sensing_viewer_params(peer, packet);
    }

    void _register_commands() {
        if (_one_shot()) {
            _control_handler.register_request("OSPC", [this](
                    int32_t action, const ControlCommandHandler::ControlPeer& peer) {
                _one_shot_request(action, peer);
            });
        }
        const bool compact_mask_mode = sensing_output_mode_is_compact_mask(_cfg);
        const bool compact_mask_fft_controls_supported =
            compact_mask_runtime_fft_controls_supported(_cfg);
        const std::string compact_mask_reason =
            compact_mask_runtime_fft_controls_reason(_cfg);
        const bool backend_processing_mode =
            backend_sensing_processing_supported(_cfg);

        _control_handler.register_command("ALCH", [this](int32_t value) {
            if (value < 0) {
                _align_target_channel.store(-1);
                LOG_G_INFO_M(Sensing) << "ALCH set to ALL channels";
                return;
            }
            _align_target_channel.store(static_cast<int64_t>(value));
            LOG_G_INFO_M(Sensing) << "ALCH set to channel " << value;
        });

        // DL/UL boundary timing difference (samples) for the BS.
        // uplink RX window, relative to the TX frame anchor. Runtime-adjustable.
        _control_handler.register_command("DUTI", [this](int32_t value) {
            // Rate-limit so rapid repeated commands don't thrash the framing.
            const int64_t now = std::chrono::duration_cast<std::chrono::nanoseconds>(
                std::chrono::steady_clock::now().time_since_epoch()).count();
            if (now - _last_duti_ns.load(std::memory_order_relaxed) < 50'000'000) {
                LOG_G_WARN_M(UlRx) << "DUTI rate-limited (<50ms since last); ignored " << value;
                return;
            }
            _last_duti_ns.store(now, std::memory_order_relaxed);
            if (_timed_ul && value != _cfg.uplink.bs_dl_ul_timing_diff)
                _timed_ul->use_continuous();
            _bs_dl_ul_timing_diff.store(value, std::memory_order_relaxed);
            if (_uplink_rx) {
                _uplink_rx->dl_ul_timing_diff().store(value, std::memory_order_relaxed);
            }
            LOG_G_INFO_M(UlRx) << "DUTI (DL/UL timing difference) set to "
                         << value << " samples";
        });
        _control_handler.register_request("DUTI", [this](
            int32_t, const ControlCommandHandler::ControlPeer& peer) {
            _control_handler.send_control_status(
                peer, "DUTI", _bs_dl_ul_timing_diff.load(std::memory_order_relaxed));
        });

        _control_handler.register_command("ALGN", [this](int32_t value) {
            const int64_t max_adjust = static_cast<int64_t>(_cfg.samples_per_frame());
            const int64_t target = _align_target_channel.load();
            if (target < 0) {
                for (uint32_t i = 0; i < _sensing_channels.size(); ++i) {
                    const int64_t next_target = std::clamp<int64_t>(
                        static_cast<int64_t>(_sensing_channels[i]->target_alignment()) +
                            static_cast<int64_t>(value),
                        -max_adjust,
                        max_adjust);
                    _set_target_alignment_for_channel(i, static_cast<int32_t>(next_target));
                }
                return;
            }
            if (static_cast<uint32_t>(target) >= _sensing_channels.size()) {
                LOG_G_WARN_M(Sensing) << "Invalid sensing channel id for target ALGN delta: " << target;
                return;
            }
            const int64_t next_target = std::clamp<int64_t>(
                static_cast<int64_t>(_sensing_channels[static_cast<uint32_t>(target)]->target_alignment()) +
                    static_cast<int64_t>(value),
                -max_adjust,
                max_adjust);
            _set_target_alignment_for_channel(
                static_cast<uint32_t>(target),
                static_cast<int32_t>(next_target));
        });

        _control_handler.register_command("SKIP", [this, compact_mask_mode, compact_mask_fft_controls_supported, compact_mask_reason, backend_processing_mode](int32_t value) {
            if (backend_processing_mode) {
                LOG_G_INFO_M(Sensing) << "Ignoring SKIP command in backend sensing processing mode";
                return;
            }
            if (compact_mask_mode && !compact_mask_fft_controls_supported) {
                LOG_G_INFO_M(Sensing) << "Ignoring SKIP command in compact_mask sensing mode: "
                             << (compact_mask_reason.empty() ? "mask is not local-DD compatible" : compact_mask_reason);
                return;
            }
            const bool new_skip = (value != 0);
            _schedule_shared_sensing_update([new_skip](SharedSensingRuntime& cfg) {
                cfg.skip_sensing_fft = new_skip;
            });
            LOG_G_INFO_M(Sensing) << "Received SKIP command: " << (new_skip ? 1 : 0);
        });

        _control_handler.register_command("STRD", [this, compact_mask_mode](int32_t value) {
            if (compact_mask_mode) {
                LOG_G_INFO_M(Sensing) << "Ignoring STRD command in compact_mask sensing mode: stride is defined by sensing_mask_blocks";
                return;
            }
            size_t stride = value <= 0 ? 1 : static_cast<size_t>(value);
            const std::string stride_error = dense_sensing_stride_cfo_training_error(
                _cfg,
                stride,
                "Runtime STRD command");
            if (!stride_error.empty()) {
                LOG_G_WARN_M(Sensing) << "Ignoring STRD command: " << stride_error;
                return;
            }
            _schedule_shared_sensing_update([stride](SharedSensingRuntime& cfg) {
                cfg.sensing_symbol_stride = stride;
            });
            LOG_G_INFO_M(Sensing) << "Received STRD command: " << stride;
        });

        _control_handler.register_command("MTI ", [this, compact_mask_mode, compact_mask_fft_controls_supported, compact_mask_reason](int32_t value) {
            if (compact_mask_mode && !compact_mask_fft_controls_supported) {
                LOG_G_INFO_M(Sensing) << "Ignoring MTI command in compact_mask sensing mode: "
                             << (compact_mask_reason.empty() ? "mask is not local-DD compatible" : compact_mask_reason);
                return;
            }
            const bool new_mti = (value != 0);
            _schedule_shared_sensing_update([new_mti](SharedSensingRuntime& cfg) {
                cfg.enable_mti = new_mti;
            });
            LOG_G_INFO_M(Sensing) << "Received MTI command: " << (new_mti ? "Enable" : "Disable");
        });

        _control_handler.register_command("CFEN", [this](int32_t value) {
            const bool enabled = (value != 0);
            _schedule_shared_sensing_update([enabled](SharedSensingRuntime& cfg) {
                cfg.cfar_enabled = enabled;
            });
            LOG_G_INFO_M(Sensing) << "Received CFEN command: " << (enabled ? 1 : 0);
        });

        _control_handler.register_command("CFTD", [this](int32_t value) {
            _schedule_shared_sensing_update([value](SharedSensingRuntime& cfg) {
                cfg.cfar_train_doppler = std::max(0, value);
            });
        });

        _control_handler.register_command("CFTR", [this](int32_t value) {
            _schedule_shared_sensing_update([value](SharedSensingRuntime& cfg) {
                cfg.cfar_train_range = std::max(0, value);
            });
        });

        _control_handler.register_command("CFGD", [this](int32_t value) {
            _schedule_shared_sensing_update([value](SharedSensingRuntime& cfg) {
                cfg.cfar_guard_doppler = std::max(0, value);
            });
        });

        _control_handler.register_command("CFGR", [this](int32_t value) {
            _schedule_shared_sensing_update([value](SharedSensingRuntime& cfg) {
                cfg.cfar_guard_range = std::max(0, value);
            });
        });

        _control_handler.register_command("CFAL", [this](int32_t value) {
            _schedule_shared_sensing_update([value](SharedSensingRuntime& cfg) {
                cfg.cfar_alpha_db = static_cast<float>(value) / 100.0f;
            });
        });

        _control_handler.register_command("CFMR", [this](int32_t value) {
            _schedule_shared_sensing_update([value](SharedSensingRuntime& cfg) {
                cfg.cfar_min_range_bin = std::max(0, value);
            });
        });

        _control_handler.register_command("CFDC", [this](int32_t value) {
            _schedule_shared_sensing_update([value](SharedSensingRuntime& cfg) {
                cfg.cfar_dc_exclusion_bins = std::max(0, value);
            });
        });

        _control_handler.register_command("CFMP", [this](int32_t value) {
            _schedule_shared_sensing_update([value](SharedSensingRuntime& cfg) {
                cfg.cfar_min_power_db = static_cast<float>(value) / 100.0f;
            });
        });
        _control_handler.register_command("CFRK", [this](int32_t value) {
            _schedule_shared_sensing_update([value](SharedSensingRuntime& cfg) {
                cfg.cfar_os_rank_percent =
                    static_cast<float>(std::clamp(value, 0, 10000)) / 100.0f;
            });
        });
        _control_handler.register_command("CFSD", [this](int32_t value) {
            _schedule_shared_sensing_update([value](SharedSensingRuntime& cfg) {
                cfg.cfar_os_suppress_doppler = std::max(0, value);
            });
        });
        _control_handler.register_command("CFSR", [this](int32_t value) {
            _schedule_shared_sensing_update([value](SharedSensingRuntime& cfg) {
                cfg.cfar_os_suppress_range = std::max(0, value);
            });
        });

        _control_handler.register_command("MDEN", [this](int32_t value) {
            const bool enabled = (value != 0);
            _schedule_shared_sensing_update([enabled](SharedSensingRuntime& cfg) {
                cfg.micro_doppler_enabled = enabled;
            });
        });

        _control_handler.register_command("MDRB", [this](int32_t value) {
            _schedule_shared_sensing_update([value](SharedSensingRuntime& cfg) {
                cfg.micro_doppler_range_bin = std::max(0, value);
            });
        });

        _control_handler.register_command("TXGN", [this](int32_t value) {
            if (_one_shot() && _one_shot_state.load() == OneShotState::Measuring) {
                LOG_G_WARN_M(Config) << "[OneShot] TX gain is locked during the recording session";
                return;
            }
            if (!_tx_dev || !_tx_dev->supports(radio::Capability::HardwareGain)) {
                LOG_G_WARN_M(Radio) << "TXGN ignored: hardware gain not supported on this backend";
                return;
            }
            const double requested_gain = static_cast<double>(value) / 10.0;
            const radio::GainRange gain_range = _tx_dev->get_tx_gain_range(_cfg.downlink.tx_channel);
            const double clamped_gain = std::clamp(requested_gain, gain_range.start, gain_range.stop);
            _cfg.downlink.tx_gain = clamped_gain;
            _tx_dev->set_tx_gain(clamped_gain, _cfg.downlink.tx_channel);
            _measurement_tx_gain_x10.store(
                static_cast<int32_t>(std::llround(clamped_gain * 10.0)),
                std::memory_order_relaxed);
            LOG_G_INFO_M(Config) << "Received TXGN command: " << requested_gain
                         << " dB (applied " << clamped_gain << " dB)";
        });

        _control_handler.register_command("MRST", [this](int32_t value) {
            if (!_measurement_enabled) {
                LOG_G_WARN_M(Config) << "MRST ignored: measurement mode disabled";
                return;
            }
            if (value <= 0) {
                LOG_G_WARN_M(Config) << "MRST ignored: invalid epoch id " << value;
                return;
            }
            _measurement_requested_epoch.store(
                static_cast<uint32_t>(value), std::memory_order_release);
            LOG_G_INFO_M(Sensing) << "Received MRST command: epoch=" << value;
        });

        _control_handler.register_command("RXGN", [this](int32_t value) {
            if (_sensing_channels.empty()) {
                LOG_G_WARN_M(Sensing) << "RXGN ignored: no sensing RX channels configured";
                return;
            }

            const double requested_gain = static_cast<double>(value) / 10.0;
            const int64_t target = _align_target_channel.load();

            auto apply_one = [&](uint32_t ch_id) {
                if (ch_id >= _sensing_channels.size()) {
                    LOG_G_WARN_M(Sensing) << "Invalid target channel for RXGN: " << ch_id;
                    return;
                }
                _set_rx_gain_for_channel(ch_id, requested_gain);
            };

            if (target < 0) {
                for (uint32_t i = 0; i < _sensing_channels.size(); ++i) {
                    apply_one(i);
                }
                return;
            }

            apply_one(static_cast<uint32_t>(target));
        });

        _control_handler.register_command("CALB", [this](int32_t value) {
            if (_sensing_channels.empty()) {
                LOG_G_WARN_M(Sensing) << "CALB ignored: no sensing RX channels configured";
                return;
            }

            const size_t target_symbols = value <= 0 ? 0u : static_cast<size_t>(value);
            const int64_t target = _align_target_channel.load();

            auto request_one = [&](uint32_t ch_id) {
                if (ch_id >= _sensing_channels.size()) {
                    LOG_G_WARN_M(Sensing) << "Invalid target channel for CALB: " << ch_id;
                    return;
                }
                _sensing_channels[ch_id]->request_system_response_calibration(target_symbols);
            };

            if (target < 0) {
                for (uint32_t i = 0; i < _sensing_channels.size(); ++i) {
                    request_one(i);
                }
                return;
            }

            request_one(static_cast<uint32_t>(target));
        });

        _control_handler.register_request("PARM", [this](int32_t, const ControlCommandHandler::ControlPeer& peer) {
            _send_viewer_params(peer);
        });
    }

    radio::IDevicePtr _make_device(const std::string& device_args,
                                   const std::string& clock_source,
                                   const std::string& time_source) {
        radio::DeviceConfig dcfg;
        dcfg.backend = _cfg.radio.radio_backend;
        dcfg.device_args = device_args;
        dcfg.clock_source = clock_source;
        dcfg.time_source = time_source;
        dcfg.sim_session = _cfg.simulation.session;
        dcfg.sim_tick_rate = _cfg.rf_sampling.sample_rate;
        dcfg.sim_center_freq = _cfg.downlink.center_freq;
        return radio::make_device(dcfg);
    }

    // Backend-independent radio init. The real radio tunes/gains a USRP and runs
    // PPS sync; the simulator attaches TX + sensing RX streams to the hub's
    // shared-memory rings. Branches collapse onto IDevice capability queries.
    void _init_radio() {
        const bool is_sim = radio_is_sim(_cfg);
        const std::string tx_device_args = _cfg.downlink.tx_device_args.empty() ? _cfg.usrp_device.device_args : _cfg.downlink.tx_device_args;
        const std::string tx_clock_source = _cfg.downlink.tx_clock_source.empty() ? _cfg.clock_time.clock_source : _cfg.downlink.tx_clock_source;
        const std::string tx_time_source = _cfg.downlink.tx_time_source.empty() ?
            (_cfg.clock_time.time_source.empty() ? tx_clock_source : _cfg.clock_time.time_source) :
            _cfg.downlink.tx_time_source;

        _tx_dev = _make_device(tx_device_args, tx_clock_source, tx_time_source);
        _tx_dev->set_tx_rate(_cfg.rf_sampling.sample_rate);

        if (!is_sim) {
            const size_t usrp_tx_channels = _tx_dev->get_tx_num_channels();
            if (_cfg.downlink.tx_channel >= usrp_tx_channels) {
                throw std::runtime_error(
                    "Configured TX channel out of range: " +
                    std::to_string(_cfg.downlink.tx_channel) +
                    " (USRP supports " + std::to_string(usrp_tx_channels) + " TX channels)");
            }
        }

        // N310 bandwidth changes can reinitialize the RFIC. Tune afterwards.
        _tx_dev->set_tx_bandwidth(_cfg.rf_sampling.bandwidth, _cfg.downlink.tx_channel);
        if (!_cfg.downlink.tx_antenna.empty()) {
            _tx_dev->set_tx_antenna(_cfg.downlink.tx_antenna, _cfg.downlink.tx_channel);
        }
        const radio::TuneRequest tune_req(_cfg.downlink.center_freq);
        const radio::TuneResult tx_tune = _tx_dev->set_tx_freq(tune_req, _cfg.downlink.tx_channel);
        LOG_G_INFO_M(Radio) << "Actual TX RF Freq: " << format_freq_hz(tx_tune.actual_rf_freq)
                     << " Hz, DSP: " << format_freq_hz(tx_tune.actual_dsp_freq)
                     << " Hz";
        _tx_dev->set_tx_gain(_cfg.downlink.tx_gain, _cfg.downlink.tx_channel);

        radio::StreamArgs tx_stream_args("fc32", _cfg.downlink.wire_format_tx);
        tx_stream_args.args["block_id"] = "radio";
        tx_stream_args.args["sim_suffix"] = "tx";
        tx_stream_args.channels = {_cfg.downlink.tx_channel};
        _tx_stream = _tx_dev->get_tx_stream(tx_stream_args);
        _tx_chunk_samps = is_sim ? _cfg.samples_per_frame() : _tx_stream->max_num_samps();
        if (_tx_chunk_samps == 0) {
            _tx_chunk_samps = _cfg.samples_per_frame();
            LOG_G_WARN_M(Config) << "TX streamer reported max_num_samps=0, falling back to frame-sized chunks: "
                         << _tx_chunk_samps;
        } else if (!is_sim) {
            LOG_G_INFO_M(Radio) << "TX streamer chunk size: " << _tx_chunk_samps << " samples";
        }
        if (is_sim) {
            LOG_G_INFO_M(Sensing) << "TX radio backend: SIMULATION (session='" << _cfg.simulation.session
                         << "', no USRP). Sensing channels: " << _sensing_channels.size();
        }

        SensingChannel::initialize_rx_and_sync(
            _cfg, _tx_dev, tx_device_args, _sensing_channels);

        if (uplink_enabled(_cfg)) {
            _init_uplink_rx(tx_device_args, tx_clock_source, tx_time_source);
        }
    }

    void _init_uplink_rx(const std::string& tx_device_args,
                         const std::string& tx_clock_source,
                         const std::string& tx_time_source) {
        const bool is_sim = radio_is_sim(_cfg);
        radio::IDevicePtr ul_rx_dev;
        bool shared_tx_device = true;
        if (is_sim) {
            ul_rx_dev = _tx_dev;
        } else {
            // Resolve the uplink RX device. Empty overrides reuse the shared TX
            // device (and its clock/time sources); a non-empty uplink.rx_device_args
            // selects a dedicated USRP, mirroring the sensing RX device scheme.
            const std::string ul_rx_device_args = _cfg.uplink.rx_device_args.empty()
                ? tx_device_args : _cfg.uplink.rx_device_args;
            const std::string ul_rx_clock = _cfg.uplink.rx_clock_source.empty()
                ? tx_clock_source : _cfg.uplink.rx_clock_source;
            const std::string ul_rx_time = _cfg.uplink.rx_time_source.empty()
                ? tx_time_source : _cfg.uplink.rx_time_source;
            if (ul_rx_device_args == tx_device_args) {
                if (ul_rx_clock != tx_clock_source || ul_rx_time != tx_time_source) {
                    throw std::runtime_error(
                        "Uplink RX clock/time source conflicts with the shared TX device. "
                        "Set uplink.rx_device_args to select a separate uplink RX USRP.");
                }
                ul_rx_dev = _tx_dev;
            } else {
                _uplink_rx_dev = _make_device(ul_rx_device_args, ul_rx_clock, ul_rx_time);
                ul_rx_dev = _uplink_rx_dev;
                shared_tx_device = false;
            }
        }

        // The BS IF can differ from the UE IF when the external boxes perform
        // frequency conversion. An unset override keeps the legacy duplex tune.
        const double ul_freq = bs_uplink_rx_center_freq(_cfg);
        if (!std::isfinite(ul_freq) || ul_freq <= 0.0) {
            throw std::runtime_error("Invalid BS uplink RX center frequency");
        }
        const size_t ul_rx_ch = _cfg.uplink.rx_channel;
        radio::StreamArgs ul_rx_args("fc32", _cfg.uplink.rx_wire_format);
        ul_rx_args.args["sim_suffix"] = "rx.ul";
        ul_rx_args.channels = {ul_rx_ch};
        radio::IRxStreamPtr uplink_stream;
        if (_cfg.sensing.shared_tdd_rx) {
            if (_sensing_channels.size() != 1 || !shared_tx_device ||
                _cfg.downlink.tx_channel != ul_rx_ch || _cfg.downlink.tx_antenna != "TX/RX" ||
                _cfg.uplink.rx_antenna != "TX/RX" || _cfg.rf_sampling.rx_agc_enable) {
                throw std::invalid_argument("shared_tdd_rx requires one shared TX/RX channel with fixed gain");
            }
            auto& sensing = *_sensing_channels.front();
            const auto& channel = sensing.channel_cfg();
            if (channel.usrp_channel != ul_rx_ch || channel.rx_antenna != "RX2" ||
                channel.rx_gain != _cfg.uplink.rx_gain ||
                bs_sensing_rx_center_freq(_cfg, channel) != ul_freq ||
                _cfg.downlink.center_freq != ul_freq ||
                (!_cfg.sensing.rx_device_args.empty() && _cfg.sensing.rx_device_args != tx_device_args) ||
                (!channel.device_args.empty() && channel.device_args != tx_device_args)) {
                throw std::invalid_argument("shared_tdd_rx requires matching device, channel, frequency and gain on RX2 and TX/RX");
            }
            auto tap = std::make_shared<SharedTddRx::Uplink>(_cfg.rf_sampling.sample_rate);
            auto sim_feed = is_sim ? ul_rx_dev->get_rx_stream(ul_rx_args) : nullptr;
            sensing.set_rx_stream(std::make_shared<SharedTddRx::Sensing>(
                _cfg, ul_rx_dev, sensing.rx_stream(), tap, std::move(sim_feed)));
            uplink_stream = std::move(tap);
            LOG_G_INFO_M(Radio) << "[BS] Shared TDD RX channel " << ul_rx_ch
                << " @ " << ul_freq << " Hz: RX2 sensing, TX/RX uplink";
        } else {
            if (!is_sim) {
                const size_t usrp_rx_channels = ul_rx_dev->get_rx_num_channels();
                if (ul_rx_ch >= usrp_rx_channels) {
                    throw std::runtime_error(
                        "Configured uplink_rx_channel out of range: " +
                        std::to_string(ul_rx_ch) +
                        " (USRP supports " + std::to_string(usrp_rx_channels) + " RX channels)");
                }
            }
            ul_rx_dev->set_rx_rate(_cfg.rf_sampling.sample_rate);
            ul_rx_dev->set_rx_bandwidth(_cfg.rf_sampling.bandwidth, ul_rx_ch);
            if (!_cfg.uplink.rx_antenna.empty()) {
                ul_rx_dev->set_rx_antenna(_cfg.uplink.rx_antenna, ul_rx_ch);
            }
            const radio::TuneResult ul_tune = ul_rx_dev->set_rx_freq(
                radio::TuneRequest(ul_freq), ul_rx_ch);
            LOG_G_INFO_M(Radio) << "Uplink RX channel " << ul_rx_ch
                                << " center=" << ul_freq
                                << " Hz, actual RF=" << ul_tune.actual_rf_freq << " Hz";
            ul_rx_dev->set_rx_gain(_cfg.uplink.rx_gain, ul_rx_ch);
            uplink_stream = ul_rx_dev->get_rx_stream(ul_rx_args);
        }
        if (_cfg.sensing.bs_timed_tdd_rx) {
            const auto& d = _duplex_layout;
            const auto& channels = _cfg.sensing.rx_channels;
            const size_t sym = _cfg.ofdm.fft_size + _cfg.ofdm.cp_length;
            const size_t margin = 4 * sym;
            const double fs = _cfg.rf_sampling.sample_rate;
            const size_t period = _cfg.samples_per_frame();
            const auto& recorder = _cfg.offline_recorder;
            if (shared_tx_device && !_cfg.sensing.shared_tdd_rx &&
                d.mode == DuplexMode::TDD && d.ul_start && d.ul_count > d.ul_guard &&
                d.ul_guard > 8 && d.dl_guard > 4 && d.ul_start + d.ul_count + d.dl_guard == _cfg.ofdm.num_symbols &&
                _cfg.sensing.leading_dl_only_tdd && channels.size() == 1 && _sensing_channels.size() == 1 &&
                !channels.front().enable_system_delay_estimation && channels.front().usrp_channel != ul_rx_ch &&
                std::abs(int64_t(channels.front().alignment)) < int64_t(margin) &&
                std::abs(int64_t(_cfg.uplink.bs_dl_ul_timing_diff)) < int64_t(margin) &&
                channels.front().alignment >= 0 &&
                (!recorder.enable || (!recorder.wants_raw_iq() && !recorder.wants_grid())) &&
                ul_rx_dev->get_rx_rate(ul_rx_ch) == fs && _sensing_channels.front()->rx_rate() == fs) {
                auto& ch = *_sensing_channels.front();
                _timed_sensing = std::make_shared<TimedBsRx>(ch.rx_stream(), fs, period, 0,
                    d.ul_start * sym + margin);
                _timed_ul = std::make_shared<TimedBsRx>(uplink_stream, fs, period,
                    d.ul_sample_offset(_cfg) - margin, (d.ul_start + d.ul_count) * sym + margin);
                ch.set_rx_stream(_timed_sensing);
                uplink_stream = _timed_ul;
                LOG_G_INFO_M(Radio) << "BS timed TDD RX configured for dedicated sensing and UL streams";
            } else {
                LOG_G_WARN_M(Radio) << "BS timed TDD RX unavailable for this configuration; retaining continuous RX";
            }
        }
        _uplink_rx = std::make_unique<UplinkRxEngine>(_cfg);
        _uplink_rx->set_offline_recorder(&_offline_recorder);
        _uplink_rx->set_rx_stream(std::move(uplink_stream));
        _uplink_rx->configure_rx_timing(
            ul_rx_dev->get_rx_rate(ul_rx_ch),
            ul_rx_dev->master_clock_rate());
        _uplink_rx->dl_ul_timing_diff().store(_cfg.uplink.bs_dl_ul_timing_diff,
                                              std::memory_order_relaxed);
        _uplink_rx->set_bs_frame_provider([this]() {
            const uint64_t s = _next_frame_start_symbol.load(std::memory_order_relaxed);
            return _cfg.ofdm.num_symbols ? (s / _cfg.ofdm.num_symbols) : s;
        });
        _attach_uplink_debug_sinks();
        if (_cfg.uplink.ertm_to_enable ||
            power_control_optimizer_enabled(_cfg.power_control)) {
            if (_cfg.uplink.ertm_to_enable) {
                _ertm_latest_ul_channel.resize(_cfg.ofdm.fft_size);
            }
            _uplink_rx->set_latest_channel_estimate_sink([this](AlignedVector&& data) {
                _handle_latest_uplink_channel_freq(data);
            });
        }
        if (!_cfg.sensing.shared_tdd_rx && ul_rx_dev->supports(radio::Capability::HardwareGain)) {
            const radio::GainRange gr = ul_rx_dev->get_rx_gain_range(ul_rx_ch);
            _uplink_rx->configure_agc(
                _cfg.uplink.rx_gain, gr.start, gr.stop,
                [ul_rx_dev, ul_rx_ch](double g) { ul_rx_dev->set_rx_gain(g, ul_rx_ch); });
            if (_cfg.rf_sampling.rx_agc_enable && LOG_MOD_ON(Agc)) {
                LOG_G_INFO_M(UlRx) << "[UL-RX] RX AGC enabled. initial_gain_db=" << _cfg.uplink.rx_gain
                             << ", gain_range=[" << gr.start << ", " << gr.stop << "]"
                             << ", low_threshold_db=" << _cfg.rf_sampling.rx_agc_low_threshold_db
                             << ", high_threshold_db=" << _cfg.rf_sampling.rx_agc_high_threshold_db
                             << ", max_step_db=" << _cfg.rf_sampling.rx_agc_max_step_db
                             << ", update_frames=" << _cfg.rf_sampling.rx_agc_update_frames;
            }
        } else if (_cfg.rf_sampling.rx_agc_enable) {
            LOG_G_WARN_M(UlRx) << "[UL-RX] RX AGC requested but this radio backend has no hardware gain control; "
                         << "using fixed uplink RX gain " << _cfg.uplink.rx_gain << " dB";
        }
        LOG_G_INFO_M(UlRx) << "[UL-RX] uplink receive enabled on RX ch " << ul_rx_ch
                     << " @ " << format_freq_hz(ul_freq) << " Hz on "
                     << (is_sim ? "simulation" : (shared_tx_device ? "shared TX device" : "dedicated device")) << ", "
                     << _uplink_rx->uplink_config().ofdm.num_symbols << " UL symbols/frame, "
                     << "zc_root=" << _uplink_rx->uplink_config().ofdm.zc_root;
    }

    size_t _send_frame_chunked(
        const std::complex<float>* data,
        size_t total_samps,
        radio::TxMetadata md,
        openisac::offline::StreamCaptureMetadata* stream_trace = nullptr)
    {
        if (stream_trace != nullptr) {
            stream_trace->state = "TX_STREAM";
            stream_trace->requested_sample_count = total_samps;
            stream_trace->transferred_sample_count = 0;
            stream_trace->call_count = 0;
            stream_trace->complete = false;
            stream_trace->chunks.clear();
        }
        if (total_samps == 0) {
            return 0;
        }

        // In simulation the hub paces TX via shared-memory backpressure: when a
        // consumer (e.g. the UE on the comm ring) is not yet attached or is
        // catching up, send() returns short. That is a clean pause, NOT a radio
        // underflow — treat it as such and keep retrying so the air-frame sequence
        // stays locked to the samples actually placed on the air (otherwise the
        // monostatic sensing RX/TX seq pairing drifts apart).
        const bool is_sim = radio_is_sim(_cfg);

        const size_t chunk_samps = _tx_chunk_samps ? _tx_chunk_samps : total_samps;
        size_t total_sent = 0;
        while (total_sent < total_samps) {
            const size_t samps_this_call = std::min(chunk_samps, total_samps - total_sent);
            const size_t destination_offset = total_sent;
            const size_t sent = _tx_stream->send(data + total_sent, samps_this_call, md, 2.0);
            if (stream_trace != nullptr) {
                openisac::offline::StreamChunkMetadata chunk;
                chunk.destination_sample_offset = destination_offset;
                chunk.requested_sample_count = samps_this_call;
                chunk.transferred_sample_count = sent;
                chunk.radio_time_ns = md.has_time_spec
                    ? time_spec_to_ns(md.time_spec) : -1;
                chunk.host_time_ns =
                    openisac::offline::recorder_host_time_ns();
                chunk.error_code = sent == samps_this_call
                    ? "NONE" : (sent == 0 ? "ZERO_SEND" : "SHORT_SEND");
                chunk.has_time_spec = md.has_time_spec;
                chunk.start_of_burst = md.start_of_burst;
                chunk.end_of_burst = md.end_of_burst;
                stream_trace->chunks.push_back(std::move(chunk));
                stream_trace->call_count = stream_trace->chunks.size();
                stream_trace->transferred_sample_count += sent;
            }
            total_sent += sent;

            if (sent != 0) {
                md.start_of_burst = false;
                md.has_time_spec = false;
            }

            if (sent == 0) {
                if (is_sim && _running.load(std::memory_order_relaxed) &&
                    _tx_dev->running()) {
                    // Hub is alive but paused (backpressure); wait for it to drain.
                    continue;
                }
                break;
            }
        }

        if (stream_trace != nullptr) {
            stream_trace->complete = total_sent == total_samps;
        }

        return total_sent;
    }

    void _tx_async_event_proc() {
        async_logger::LoggerThreadModeGuard log_mode_guard(async_logger::LoggerThreadMode::NonRealtime);

        while (!_tx_async_exit_requested.load(std::memory_order_relaxed)) {
            if (!_tx_stream) {
                std::this_thread::sleep_for(std::chrono::milliseconds(100));
                continue;
            }

            radio::AsyncMetadata async_md;
            bool got_event = false;
            try {
                got_event = _tx_stream->recv_async_msg(async_md, 0.1);
            } catch (const std::exception& e) {
                if (!_tx_async_exit_requested.load(std::memory_order_relaxed)) {
                    LOG_G_WARN_M(Mod) << "[TX Async] recv_async_msg failed: " << e.what();
                }
                continue;
            }

            if (!got_event) {
                continue;
            }

            if (_offline_recorder.enabled()) {
                openisac::offline::RecorderEvent event;
                event.event = "tx_async_event";
                event.detail = std::string("code=") +
                    tx_async_event_code_to_string(async_md.event_code) +
                    ", channel=" + std::to_string(async_md.channel) +
                    ", radio_time_ns=" +
                    (async_md.has_time_spec
                        ? std::to_string(time_spec_to_ns(async_md.time_spec))
                        : std::string("null"));
                event.host_time_ns =
                    openisac::offline::recorder_host_time_ns();
                _offline_recorder.emit_event(std::move(event));
            }

            auto log_event = [&](auto&& log_line) {
                log_line << "[TX Async] " << tx_async_event_code_to_string(async_md.event_code)
                         << " (channel=" << async_md.channel;
                if (async_md.has_time_spec) {
                    log_line << ", event_time=" << std::fixed << std::setprecision(6)
                             << async_md.time_spec.get_real_secs() << " s" << std::defaultfloat;
                }
                log_line << ")";
            };

            switch (async_md.event_code) {
            case radio::AsyncEvent::BurstAck:
                log_event(LOG_G_INFO_M(Mod));
                break;
            case radio::AsyncEvent::Underflow:
            case radio::AsyncEvent::UnderflowInPacket:
                _tx_underflow_restart_requested.store(true, std::memory_order_relaxed);
                log_event(LOG_G_WARN_M(Mod));
                break;
            case radio::AsyncEvent::SeqError:
            case radio::AsyncEvent::SeqErrorInBurst:
            case radio::AsyncEvent::TimeError:
                if (async_md.event_code == radio::AsyncEvent::TimeError) {
                    _tx_time_error_restart_requested.store(true, std::memory_order_relaxed);
                    _tx_time_error_count.fetch_add(1, std::memory_order_relaxed);
                }
                log_event(LOG_G_ERROR_M(Mod));
                break;
            default:
                log_event(LOG_G_INFO_M(Mod));
                break;
            }
        }
    }

    void _init_fftw() {
        _ifft_plan = fftwf_plan_dft_1d(
            static_cast<int>(_cfg.ofdm.fft_size),
            reinterpret_cast<fftwf_complex*>(_fft_in.data()),
            reinterpret_cast<fftwf_complex*>(_fft_out.data()),
            FFTW_BACKWARD,
            FFTW_MEASURE
        );
    }

    // Prepare ZC sequence using ZadoffChuGenerator
    void _prepare_zc_sequence() {
        _zc_seq = generate_zc_freq(_cfg, _cfg.ofdm.zc_root);
        _sensing_pilot_zc_root =
            select_known_sensing_pilot_zc_root(_cfg.ofdm.fft_size, _cfg.ofdm.zc_root);
        _sensing_pilot_seq = generate_zc_freq(_cfg, _sensing_pilot_zc_root);
        if (cfo_training_sequence_enabled(_cfg)) {
            _cfo_training_seq = mask_ofdm_spectrum(generate_cfo_training_freq(
                _cfg.ofdm.fft_size,
                _cfg.ofdm.cfo_training_period_samples), _cfg);
        } else {
            _cfo_training_seq.clear();
        }
        _midframe_pilot_seqs.clear();
        _midframe_pilot_seqs.reserve(_data_resource_layout.midframe_pilot_symbols.size());
        for (const int sym : _data_resource_layout.midframe_pilot_symbols) {
            _midframe_pilot_seqs.push_back(generate_dl_pilot_symbol(
                _cfg, static_cast<size_t>(sym), _zc_seq));
        }
    }

    static std::complex<float> _qpsk_symbol_from_int(int sym) {
        const int idx = (sym & 3) * 2;
        return std::complex<float>(
            QPSKModulator::QPSK_TABLE_FLAT[idx],
            QPSKModulator::QPSK_TABLE_FLAT[idx + 1]
        );
    }

    void _build_symbol_templates() {
        if (_cfg.ofdm.pilot_frame_id_enabled && _pilot_frame_session == 0) {
            std::random_device random;
            _pilot_frame_session = (static_cast<std::uint64_t>(random()) << 32) ^ random();
            if (_pilot_frame_session == 0) _pilot_frame_session = 1;
        }
        _symbol_templates.resize(_cfg.ofdm.num_symbols);
        _fixed_tdd_sensing_pilots.assign(_cfg.ofdm.num_symbols, false);
        for (size_t sym = 0; sym < _cfg.ofdm.num_symbols; ++sym) {
            _symbol_templates[sym].resize(_cfg.ofdm.fft_size);
        }

        _payload_subcarrier_indices_flat.clear();
        _payload_subcarrier_indices_flat.reserve(_data_resource_layout.payload_re_count);

        size_t pregen_offset = 0;
        for (size_t sym = 0; sym < _cfg.ofdm.num_symbols; ++sym) {
            auto& template_symbol = _symbol_templates[sym];
            // Reserved sync symbols always keep the dedicated sync ZC sequence.
            if (is_zc_sync_symbol(_cfg, sym)) {
                std::memcpy(template_symbol.data(), _zc_seq.data(),
                            _cfg.ofdm.fft_size * sizeof(std::complex<float>));
                continue;
            }
            if (is_cfo_training_symbol(_cfg, sym)) {
                std::memcpy(template_symbol.data(), _cfo_training_seq.data(),
                            _cfg.ofdm.fft_size * sizeof(std::complex<float>));
                continue;
            }
            const int midframe_pilot_rank =
                (sym < _data_resource_layout.midframe_pilot_symbol_to_rank.size())
                    ? _data_resource_layout.midframe_pilot_symbol_to_rank[sym]
                    : -1;
            if (midframe_pilot_rank >= 0) {
                const auto& pilot_seq =
                    _midframe_pilot_seqs[static_cast<size_t>(midframe_pilot_rank)];
                std::memcpy(template_symbol.data(), pilot_seq.data(),
                            _cfg.ofdm.fft_size * sizeof(std::complex<float>));
                continue;
            }

            const int data_symbol_idx_int =
                (sym < _data_resource_layout.actual_symbol_to_data_symbol.size())
                    ? _data_resource_layout.actual_symbol_to_data_symbol[sym]
                    : -1;
            if (data_symbol_idx_int < 0) {
                if (_cfg.sensing.continuous_tx_during_tdd &&
                    _duplex_layout.mode == DuplexMode::TDD &&
                    !_duplex_layout.is_downlink(sym)) {
                    std::copy(_sensing_pilot_seq.begin(), _sensing_pilot_seq.end(),
                              template_symbol.begin());
                    _fixed_tdd_sensing_pilots[sym] = !_cfg.ofdm.pilot_frame_id_enabled ||
                        sym != openisac::pilot_identity::marker_symbol;
                }
                continue;
            }
            const size_t data_symbol_idx = static_cast<size_t>(data_symbol_idx_int);
            const size_t non_pilot_base = _data_resource_layout.non_pilot_offsets[data_symbol_idx];
            for (size_t di = 0; di < _data_resource_layout.num_non_pilot_subcarriers; ++di) {
                const size_t k = static_cast<size_t>(_data_resource_layout.non_pilot_subcarrier_indices[di]);
                const size_t flat_idx = non_pilot_base + di;
                template_symbol[k] = _data_resource_layout.sensing_pilot_mask[flat_idx] != 0
                    ? _sensing_pilot_seq[k]
                    : _pregen_symbols[pregen_offset + di];
                const int payload_rank = _data_resource_layout.payload_rank[non_pilot_base + di];
                if (payload_rank >= 0) {
                    _payload_subcarrier_indices_flat.push_back(static_cast<int>(k));
                }
            }
            // Pilots are written after sensing-pilot RE so pilots keep highest priority
            // within non-sync symbols.
            for (size_t idx = 0; idx < _cfg.ofdm.pilot_positions.size(); ++idx) {
                const size_t k = _cfg.ofdm.pilot_positions[idx];
                if (k < _cfg.ofdm.fft_size) {
                    template_symbol[k] = _zc_seq[k];
                }
            }
            pregen_offset += _data_resource_layout.num_non_pilot_subcarriers;
        }

        if (pregen_offset != _data_resource_layout.non_pilot_re_count ||
            _payload_subcarrier_indices_flat.size() != _data_resource_layout.payload_re_count) {
            throw std::runtime_error("Failed to build symbol templates for data_resource_layout.");
        }

        if (_offline_recorder.enabled() &&
            _offline_recorder.config().captures_tx() &&
            _offline_recorder.config().wants_grid()) {
            _offline_tx_resource_type.assign(
                _cfg.ofdm.num_symbols * _cfg.ofdm.fft_size,
                static_cast<std::uint8_t>(0));
            for (size_t sym = 0; sym < _cfg.ofdm.num_symbols; ++sym) {
                std::uint8_t full_symbol_type = 0;
                if (_duplex_layout.is_guard(sym)) {
                    full_symbol_type = 8;
                } else if (_duplex_layout.is_uplink(sym)) {
                    full_symbol_type = 9;
                } else if (is_main_sync_symbol(_cfg, sym)) {
                    full_symbol_type = 3;
                } else if (is_sec_sync_symbol(_cfg, sym)) {
                    full_symbol_type = 4;
                } else if (is_cfo_training_symbol(_cfg, sym)) {
                    full_symbol_type = 5;
                } else if (
                    sym < _data_resource_layout.midframe_pilot_symbol_mask.size() &&
                    _data_resource_layout.midframe_pilot_symbol_mask[sym] != 0) {
                    full_symbol_type = 6;
                }
                auto* resource =
                    _offline_tx_resource_type.data() + sym * _cfg.ofdm.fft_size;
                if (full_symbol_type != 0) {
                    std::fill_n(resource, _cfg.ofdm.fft_size, full_symbol_type);
                    for (size_t k = 0; k < _cfg.ofdm.fft_size; ++k)
                        if (!ofdm_subcarrier_active(_cfg.ofdm, k)) resource[k] = 0;
                    continue;
                }

                const int data_symbol =
                    _data_resource_layout.actual_symbol_to_data_symbol[sym];
                if (data_symbol < 0) continue;
                const size_t base =
                    _data_resource_layout.non_pilot_offsets[
                        static_cast<size_t>(data_symbol)];
                for (size_t k = 0; k < _cfg.ofdm.fft_size; ++k) {
                    if (_data_resource_layout.pilot_mask[k] != 0) {
                        resource[k] = 2;
                        continue;
                    }
                    const int non_pilot =
                        _data_resource_layout.subcarrier_to_non_pilot_index[k];
                    if (non_pilot < 0) continue;
                    const size_t flat = base + static_cast<size_t>(non_pilot);
                    if (_data_resource_layout.sensing_pilot_mask[flat] != 0) {
                        resource[k] = 7;
                    } else if (_data_resource_layout.payload_mask[flat] != 0) {
                        resource[k] = 1;
                    }
                }
            }
        }
    }

    std::unique_ptr<EncodedPacketGroundTruth> _make_packet_ground_truth(
        const std::uint8_t* payload_data,
        size_t payload_len,
        const AlignedIntVector& qpsk_indices,
        std::uint16_t packet_sequence,
        std::uint8_t flags,
        const LDPCCodec::AlignedIntVector* exact_coded_bits = nullptr,
        bool mixed_payload = false) const
    {
        if (!_offline_recorder.enabled() ||
            !_offline_recorder.config().captures_tx()) {
            return nullptr;
        }
        auto truth = std::make_unique<EncodedPacketGroundTruth>();
        truth->packet_sequence = packet_sequence;
        truth->flags = flags;
        // FirstPayload triggering needs packet identity even when bit dumps are
        // disabled. Keep this small record without allocating payload/bit arrays.
        if (!_offline_recorder.config().wants_bits()) {
            return truth;
        }
        if (payload_len != 0 && payload_data != nullptr) {
            truth->payload.assign(payload_data, payload_data + payload_len);
        }

        const size_t payload_blocks =
            LdpcPacketFraming::payload_blocks_for_len(payload_len);
        const size_t padded_bytes =
            payload_blocks * LdpcPacketFraming::kLdpcInfoBytesPerBlock;
        truth->information_bits.reserve(padded_bytes * 8U);
        for (size_t byte_index = 0; byte_index < padded_bytes; ++byte_index) {
            const std::uint8_t byte =
                byte_index < payload_len ? payload_data[byte_index] : 0;
            for (int bit = 7; bit >= 0; --bit) {
                truth->information_bits.push_back(
                    static_cast<std::uint8_t>((byte >> bit) & 1U));
            }
        }

        if (exact_coded_bits != nullptr) {
            truth->coded_bits.reserve(exact_coded_bits->size());
            for (const int bit : *exact_coded_bits) {
                truth->coded_bits.push_back(static_cast<std::uint8_t>(bit & 1));
            }
        } else if (mixed_payload &&
                   qpsk_indices.size() >=
                       LdpcPacketFraming::kControlSymbols) {
            truth->coded_bits.reserve(
                qpsk_indices.size() -
                LdpcPacketFraming::kControlSymbols);
            for (size_t i = LdpcPacketFraming::kControlSymbols;
                 i < qpsk_indices.size();
                 ++i) {
                truth->coded_bits.push_back(
                    static_cast<std::uint8_t>(qpsk_indices[i] & 1));
            }
        } else if (
            qpsk_indices.size() >= LdpcPacketFraming::kControlSymbols) {
            const size_t payload_qpsk =
                qpsk_indices.size() - LdpcPacketFraming::kControlSymbols;
            truth->coded_bits.reserve(payload_qpsk * 2U);
            for (size_t i = LdpcPacketFraming::kControlSymbols;
                 i < qpsk_indices.size();
                 ++i) {
                const int index = qpsk_indices[i] & 3;
                truth->coded_bits.push_back(
                    static_cast<std::uint8_t>((index >> 1) & 1));
                truth->coded_bits.push_back(
                    static_cast<std::uint8_t>(index & 1));
            }
        }
        return truth;
    }

    std::unique_ptr<openisac::offline::CaptureRecord> _make_tx_capture(
        const AlignedVector& samples,
        const AlignedIntVector& qpsk_indices,
        const std::vector<EncodedPacketGroundTruth>& packet_truth,
        const std::optional<openisac::power_control::AllocationPlan>&
            frame_power_control_plan) const
    {
        if (!_offline_recorder.enabled() ||
            !_offline_recorder.config().captures_tx()) {
            return nullptr;
        }
        auto capture = std::make_unique<openisac::offline::CaptureRecord>();
        capture->role = openisac::offline::CaptureRole::BsDownlinkTx;
        if (_cfg.power_control.experiment_tx_rms > 0.0 && !samples.empty()) {
            double energy=0.0, peak=0.0;
            for (const auto sample : samples) {
                const double power=std::norm(std::complex<double>(sample));
                energy+=power; peak=std::max(peak,power);
            }
            capture->tx_mean_sample_power=energy/samples.size();
            capture->tx_peak_sample_power=peak;
        }
        capture->ofdm.fft_size = _cfg.ofdm.fft_size;
        capture->ofdm.cp_length = _cfg.ofdm.cp_length;
        capture->ofdm.num_symbols = _cfg.ofdm.num_symbols;
        capture->ofdm.sync_pos = _cfg.ofdm.sync_pos;
        capture->ofdm.sample_rate_hz = _cfg.rf_sampling.sample_rate;
        capture->ofdm.bandwidth_hz = _cfg.rf_sampling.bandwidth;
        capture->rf.center_frequency_hz = _cfg.downlink.center_freq;
        capture->rf.tx_gain_db = _cfg.downlink.tx_gain;
        capture->rf.clock_source = _cfg.downlink.tx_clock_source.empty()
            ? _cfg.clock_time.clock_source
            : _cfg.downlink.tx_clock_source;
        capture->rf.time_source = _cfg.downlink.tx_time_source.empty()
            ? _cfg.clock_time.time_source
            : _cfg.downlink.tx_time_source;
        capture->rf.duplex_mode =
            duplex_mode_to_string(_cfg.uplink.duplex.mode);
        capture->digital_scale = static_cast<float>(
            1.0 / std::sqrt(static_cast<double>(_cfg.ofdm.fft_size)) /
            4.0 / power_control_digital_backoff(frame_power_control_plan, _cfg.power_control.phase3.allocation_subcarriers));
        if (frame_power_control_plan.has_value()) {
            capture->power_control_plan = *frame_power_control_plan;
        }
        if (power_control_optimizer_enabled(_cfg.power_control)) {
            std::lock_guard<std::mutex> lock(_phase3_candidate_mutex);
            if (_phase3_latest_candidate.has_value()) {
                const auto& candidate = *_phase3_latest_candidate;
                openisac::offline::PowerControlCandidateMetadata metadata;
                metadata.plan = candidate.optimization.plan;
                metadata.source = _cfg.power_control.phase3.monostatic_only
                    ? "bs_monostatic_csi_downlink_announcement"
                    : candidate.standalone_monostatic
                    ? "bs_monostatic_csi_standalone"
                    : candidate.sensing_csi.has_value()
                    ? "bs_uplink_communication_plus_monostatic_csi"
                    : "bs_uplink_reciprocal_csi";
                metadata.source_air_frame = candidate.csi.source_air_frame;
                metadata.csi_observations = candidate.csi.observation_count;
                metadata.csi_raw_mean_gain = candidate.csi.raw_mean_gain;
                metadata.csi_raw_minimum_gain =
                    candidate.csi.raw_minimum_gain;
                metadata.csi_raw_maximum_gain =
                    candidate.csi.raw_maximum_gain;
                metadata.csi_normalized_mean_gain =
                    candidate.csi.normalized_mean_gain;
                if (!candidate.standalone_monostatic) {
                    metadata.communication_power_gains =
                        candidate.csi.channel_power_gains;
                }
                metadata.matched_filter_metric =
                    candidate.matched_filter_metric;
                metadata.communication_ber_enforced = candidate.optimization.communication_ber_enforced;
                metadata.communication_csi_source = candidate.standalone_monostatic ? "none" :
                    openisac::power_control::to_string(candidate.csi.communication_source);
                if (!candidate.standalone_monostatic && candidate.csi.communication_source ==
                    openisac::power_control::CommunicationCsiSource::DownlinkFeedback)
                    metadata.source = candidate.sensing_csi ? "ue_downlink_feedback_plus_monostatic_csi" : "ue_downlink_feedback";
                metadata.communication_measurement_frame = candidate.csi.measurement_frame;
                metadata.communication_measured_plan_id = candidate.csi.measured_plan_id;
                metadata.communication_feedback_token = candidate.csi.feedback_token;
                metadata.communication_measurement_noise = candidate.csi.measurement_noise;
                metadata.communication_rx_gain_db = candidate.csi.measurement_rx_gain_db;
                metadata.communication_tx_gain_db = candidate.csi.measurement_tx_gain_db;
                metadata.communication_candidate_scale_floor = candidate.csi.candidate_scale_floor;
                metadata.objective_model = candidate.objective_model;
                metadata.allocated_subcarrier_count = _cfg.power_control.phase3.allocation_subcarriers.empty()
                    ? _cfg.ofdm.fft_size : _cfg.power_control.phase3.allocation_subcarriers.size();
                metadata.coherent_variance_factor = _cfg.power_control.phase3.optimizer.coherent_variance_factor;
                metadata.sensing_noise = _cfg.power_control.phase3.optimizer.sensing_noise;
                metadata.metric_tx_reference_scale = candidate.metric_tx_reference_scale;
                metadata.reciprocal_filter_metric =
                    candidate.reciprocal_filter_metric;
                if (candidate.sensing_csi.has_value()) {
                    const auto& sensing = *candidate.sensing_csi;
                    metadata.monostatic_source_air_frame =
                        sensing.source_air_frame;
                    metadata.monostatic_csi_observations =
                        sensing.observation_count;
                    metadata.monostatic_csi_raw_mean_gain =
                        sensing.raw_mean_gain;
                    metadata.monostatic_csi_raw_minimum_gain =
                        sensing.raw_minimum_gain;
                    metadata.monostatic_csi_raw_maximum_gain =
                        sensing.raw_maximum_gain;
                    metadata.monostatic_csi_normalized_mean_gain =
                        sensing.normalized_mean_gain;
                    metadata.monostatic_power_gains =
                        sensing.channel_power_gains;
                    if (!candidate.standalone_monostatic) {
                        metadata.joint_csi_age_frames =
                            candidate.csi.source_air_frame >
                                    sensing.source_air_frame
                                ? candidate.csi.source_air_frame -
                                    sensing.source_air_frame
                                : sensing.source_air_frame -
                                    candidate.csi.source_air_frame;
                    }
                    metadata.channel_weighted_sensing_metric =
                        candidate.channel_weighted_sensing_metric;
                }
                metadata.status = candidate.status;
                capture->power_control_candidate = std::move(metadata);
            }
        }

        const auto& recorder_config = _offline_recorder.config();
        if (recorder_config.wants_grid()) {
            capture->artifacts.tx_resource_type = _offline_tx_resource_type;
        }
        if (recorder_config.wants_bits()) {
            capture->artifacts.tx_qpsk_indices.reserve(qpsk_indices.size());
            for (const int index : qpsk_indices) {
                capture->artifacts.tx_qpsk_indices.push_back(
                    static_cast<std::uint8_t>(index & 3));
            }
            for (const auto& truth : packet_truth) {
                openisac::offline::TxPacketGroundTruth packet;
                packet.packet_sequence = truth.packet_sequence;
                packet.flags = truth.flags;
                packet.payload_offset = capture->artifacts.tx_payload.size();
                packet.payload_size = truth.payload.size();
                packet.information_bit_offset =
                    capture->artifacts.tx_information_bits.size();
                packet.information_bit_count = truth.information_bits.size();
                packet.coded_bit_offset = capture->artifacts.tx_coded_bits.size();
                packet.coded_bit_count = truth.coded_bits.size();
                packet.qpsk_offset = 0;
                for (const auto& previous : capture->artifacts.tx_packets) {
                    packet.qpsk_offset += previous.qpsk_count;
                }
                packet.qpsk_count = frame_power_control_plan.has_value()
                    ? 0
                    : LdpcPacketFraming::kControlSymbols +
                        truth.coded_bits.size() / 2U;
                capture->artifacts.tx_payload.insert(
                    capture->artifacts.tx_payload.end(),
                    truth.payload.begin(),
                    truth.payload.end());
                capture->artifacts.tx_information_bits.insert(
                    capture->artifacts.tx_information_bits.end(),
                    truth.information_bits.begin(),
                    truth.information_bits.end());
                capture->artifacts.tx_coded_bits.insert(
                    capture->artifacts.tx_coded_bits.end(),
                    truth.coded_bits.begin(),
                    truth.coded_bits.end());
                capture->artifacts.tx_packets.push_back(packet);
            }
        }
        return capture;
    }

    void _precalc_positions() {
        _symbol_positions.reserve(_cfg.ofdm.num_symbols);
        for (size_t i = 0; i < _cfg.ofdm.num_symbols; ++i) {
            _symbol_positions.push_back(i * (_cfg.ofdm.fft_size + _cfg.ofdm.cp_length));
        }
    }

    // Use QPSKModulator from OFDMCore.hpp for QPSK modulation
    QPSKModulator _qpsk_modulator;

    void _append_measurement_epoch_row(uint32_t epoch_id, double tx_gain_db, uint32_t packets_sent) {
        if (_measurement_summary_path.empty()) {
            return;
        }
        const std::vector<std::string> header{
            "run_id",
            "epoch_id",
            "tx_gain_db",
            "packets_sent",
            "payload_bytes",
            "prbs_seed",
        };
        const std::vector<std::string> row{
            _cfg.measurement.measurement_run_id,
            std::to_string(epoch_id),
            std::to_string(tx_gain_db),
            std::to_string(packets_sent),
            std::to_string(_cfg.measurement.measurement_payload_bytes),
            std::to_string(_cfg.measurement.measurement_prbs_seed),
        };
        if (!append_csv_row(_measurement_summary_path, header, row)) {
            LOG_G_WARN_M(Config) << "Failed to append measurement epoch row to "
                         << _measurement_summary_path;
        }
    }

    bool _encode_and_enqueue_payload(
        const uint8_t* payload_data,
        size_t payload_len,
        int64_t pkt_ingest_ns,
        bool do_latency_profile,
        EncodePacketProfile& profile,
        bool track_arq = true,
        bool is_feedback = false,
        uint8_t packet_flags = LdpcPacketFraming::kFlags,
        std::shared_ptr<const DownlinkPayload> downlink_payload = {},
        bool retry_payload = false
    ) {
        using ProfileClock = std::chrono::high_resolution_clock;
        auto prof_step_start = ProfileClock::now();
        auto prof_step_end = prof_step_start;

        const size_t K_bits_local = _ldpc.get_K();
        const size_t bytes_per_ldpc_block = (K_bits_local + 7) / 8;
        if (bytes_per_ldpc_block != LdpcPacketFraming::kLdpcInfoBytesPerBlock ||
            _ldpc.get_N() != LdpcPacketFraming::kLdpcCodeBitsPerBlock) {
            throw std::runtime_error("CPU LDPC codec dimensions do not match unified framing.");
        }
        if (!LdpcPacketFraming::payload_len_fits(payload_len)) {
            static std::atomic<uint64_t> dropped_oversize_count{0};
            const uint64_t dropped = dropped_oversize_count.fetch_add(1, std::memory_order_relaxed) + 1;
            if (dropped <= 20 || (dropped % 100) == 0) {
                LOG_G_WARN_M(Mod) << "Dropping UDP payload because mini-header supports at most "
                             << LdpcPacketFraming::max_payload_bytes()
                             << " bytes per packet: payload_bytes=" << payload_len
                             << ", dropped_packets=" << dropped;
            }
            return true;
        }

        const size_t payload_blocks = LdpcPacketFraming::payload_blocks_for_len(payload_len);
        const size_t padded_len = payload_blocks * bytes_per_ldpc_block;
        std::optional<openisac::power_control::AllocationPlan>
            selected_plan;
        std::shared_ptr<PreparedIdlePlan> selected_prepared_plan;
        const bool is_phase4_control =
            LdpcPacketFraming::is_power_control_update_flags(
                packet_flags);
        const bool fast_profile_data = _cfg.power_control.fast_dl_profiles && !is_phase4_control;
        if (!is_phase4_control) {
            if (fast_profile_data) {
                selected_plan = _cfg.power_control.dl_profiles[0]; // Size against the robust profile.
            } else if (power_control_fixed_mode_enabled(_cfg.power_control)) {
                selected_plan = _cfg.power_control.static_plan;
            } else if (_phase4_plan_controller) {
                std::lock_guard<std::mutex> lock(_prepared_idle_mutex);
                const auto rejected = _csi_rejected_tx_plan.load(std::memory_order_acquire);
                if (rejected) _phase4_plan_controller->reject_untransmitted_plan(rejected);
                const auto before =
                    _phase4_plan_controller->active_plan();
                selected_plan = _phase4_plan_controller->tx_plan(
                    _next_tx_frame_seq.load(
                        std::memory_order_relaxed));
                if (selected_plan) selected_prepared_plan = _prepared_plan(selected_plan->plan_id);
                if (retry_payload && selected_plan) {
                    const auto validity = selected_prepared_plan ? selected_prepared_plan->fallback : nullptr;
                    if (!validity || _next_tx_frame_seq.load(std::memory_order_relaxed) > validity->csi_valid_until_frame ||
                        openisac::power_control::csi_steady_ms() > validity->csi_valid_until_ms ||
                        validity->csi_tx_gain_db != _measurement_tx_gain_x10.load(std::memory_order_relaxed) / 10.0) {
                        selected_plan.reset(); // Legacy QPSK is always known to the UE.
                        selected_prepared_plan.reset();
                    }
                }
                // Joint BS+UE keeps its established encoder-side activation
                // event. Standalone activation is emitted by _tx_proc for the
                // first frame that actually carries the plan.
                if (!openisac::power_control::uses_only_monostatic_csi(_cfg.power_control.phase3) &&
                    selected_plan.has_value() &&
                    (!before.has_value() ||
                     before->plan_id != selected_plan->plan_id)) {
                    openisac::offline::RecorderEvent event;
                    event.event = "power_control_plan_activated_bs";
                    event.detail =
                        "plan_id=" +
                        std::to_string(selected_plan->plan_id) +
                        ", plan_tag=" + std::to_string(
                            openisac::power_control::allocation_plan_tag(
                                *selected_plan));
                    event.air_frame_seq =
                        _next_tx_frame_seq.load(
                            std::memory_order_relaxed);
                    _offline_recorder.emit_event(std::move(event));
                }
            }
        }
        const bool mixed_payload = selected_plan.has_value();
        size_t packet_resource_elements =
            LdpcPacketFraming::packet_qpsk_symbols(payload_blocks);
        if (mixed_payload) {
            const size_t required_bits =
                payload_blocks *
                LdpcPacketFraming::kLdpcCodeBitsPerBlock;
            const size_t available_bits =
                _data_resource_layout.payload_re_count >=
                    LdpcPacketFraming::kControlSymbols
                ? openisac::power_control::payload_capacity_bits(
                    *selected_plan,
                    _payload_subcarrier_indices_flat,
                    LdpcPacketFraming::kControlSymbols)
                : 0;
            packet_resource_elements =
                _data_resource_layout.payload_re_count + 1U;
            if (required_bits <= available_bits) {
                packet_resource_elements =
                    LdpcPacketFraming::kControlSymbols +
                    openisac::power_control::
                        payload_resource_elements_for_bits(
                            *selected_plan,
                            _payload_subcarrier_indices_flat,
                            LdpcPacketFraming::kControlSymbols,
                            required_bits);
            }
        }
        if (packet_resource_elements >
            _data_resource_layout.payload_re_count) {
            static std::atomic<uint64_t> dropped_capacity_count{0};
            const uint64_t dropped = dropped_capacity_count.fetch_add(1, std::memory_order_relaxed) + 1;
            if (dropped <= 20 || (dropped % 100) == 0) {
                LOG_G_WARN_M(Mod) << "Dropping UDP payload because one unified LDPC packet exceeds payload RE capacity: "
                             << "payload_bytes=" << payload_len
                             << ", payload_re=" << packet_resource_elements
                             << ", frame_capacity=" << _data_resource_layout.payload_re_count
                             << ", dropped_packets=" << dropped;
            }
            return true;
        }

        AlignedIntVector packet = _data_packet_pool.acquire();
        packet.clear();
        packet.resize(LdpcPacketFraming::kControlSymbols);
        const uint16_t frame_seq = is_feedback
            ? static_cast<uint16_t>(_arq_feedback_seq.fetch_add(1, std::memory_order_relaxed) & 0xFFFFu)
            : static_cast<uint16_t>(_ldpc_packet_seq.fetch_add(1, std::memory_order_relaxed) & 0xFFFFu);
        uint8_t header_flags = static_cast<uint8_t>(
            is_feedback ? LdpcPacketFraming::kFlagArqFeedback : packet_flags);
        if (mixed_payload) {
            header_flags = static_cast<uint8_t>(
                header_flags |
                LdpcPacketFraming::kFlagPowerControl);
        }
        const LdpcMiniHeader mini_header{
            mixed_payload
                ? LdpcPacketFraming::kPowerControlVersion
                : LdpcPacketFraming::kVersion,
            header_flags,
            static_cast<uint16_t>(payload_len),
            LdpcPacketFraming::payload_blocks_field_for_len(payload_len),
            frame_seq,
            mixed_payload
                ? openisac::power_control::allocation_plan_tag(
                    *selected_plan)
                : static_cast<std::uint8_t>(0),
        };
        LdpcPacketFraming::write_control_qpsk(mini_header, packet.data());
        prof_step_end = ProfileClock::now();
        profile.header_encode_us =
            std::chrono::duration<double, std::micro>(prof_step_end - prof_step_start).count();

        _ldpc_input_bytes.resize(padded_len);
        if (padded_len > 0) {
            std::fill(_ldpc_input_bytes.begin(), _ldpc_input_bytes.end(), 0x00);
        }
        if (payload_len > 0 && payload_data != nullptr) {
            std::memcpy(_ldpc_input_bytes.data(), payload_data, payload_len);
        }

        prof_step_start = ProfileClock::now();
        _ldpc_encoded_bits_scratch.clear();
        _ldpc_qpsk_scratch.clear();
        if (payload_blocks > 0) {
            _ldpc.encode_frame(_ldpc_input_bytes, _ldpc_encoded_bits_scratch);
            scrambler.scramble(_ldpc_encoded_bits_scratch);
            _bit_interleaver->interleave_inplace(
                _ldpc_encoded_bits_scratch,
                _interleaver_bits_scratch);
            if (!mixed_payload) {
                LDPCCodec::pack_bits_qpsk(
                    _ldpc_encoded_bits_scratch,
                    _ldpc_qpsk_scratch);
            }
        }
        prof_step_end = ProfileClock::now();
        profile.payload_encode_us =
            std::chrono::duration<double, std::micro>(prof_step_end - prof_step_start).count();

        const size_t expected_packet_units =
            LdpcPacketFraming::kControlSymbols +
            (mixed_payload
                ? _ldpc_encoded_bits_scratch.size()
                : _ldpc_qpsk_scratch.size());
        packet.reserve(expected_packet_units);
        if (mixed_payload) {
            packet.insert(
                packet.end(),
                _ldpc_encoded_bits_scratch.begin(),
                _ldpc_encoded_bits_scratch.end());
        } else {
            packet.insert(
                packet.end(),
                _ldpc_qpsk_scratch.begin(),
                _ldpc_qpsk_scratch.end());
        }
        if (packet.size() != expected_packet_units) {
            _data_packet_pool.release(std::move(packet));
            throw std::runtime_error("Unified LDPC packet symbol count mismatch.");
        }

        const bool should_track_arq = _arq_enabled && track_arq && !is_feedback;
        const uint16_t arq_seq = mini_header.seq;
        AlignedIntVector arq_copy;
        if (should_track_arq) {
            arq_copy = packet; // copy before moving into the encoded queue
        }
        EncodedPacket queued_packet;
        queued_packet.prepared_plan = std::move(selected_prepared_plan);
        if (downlink_payload) queued_packet.downlink_payload = QueuedDownlinkPayload{downlink_payload, mini_header.seq};
        if (fast_profile_data)
            queued_packet.fast_profile_header = mini_header;
        if (is_phase4_control && openisac::power_control::is_csi_probe(payload_data,payload_len))
            queued_packet.csi_probe=openisac::power_control::decode_csi_probe(payload_data,payload_len);
        else if (is_phase4_control && _cfg.power_control.phase4.announcement_only) {
            const auto message = openisac::power_control::parse_phase4_message(
                payload_data, payload_len, _cfg.ofdm.fft_size, _cfg.power_control.phase4.fast_dynamic_control);
            queued_packet.announced_plan_id = message.plan_id;
        }
        queued_packet.ground_truth = _make_packet_ground_truth(
            payload_data,
            payload_len,
            packet,
            mini_header.seq,
            mini_header.flags,
            &_ldpc_encoded_bits_scratch);
        queued_packet.qpsk_indices = std::move(packet);
        queued_packet.mixed_payload = mixed_payload;
        if (selected_plan.has_value()) {
            queued_packet.power_control_plan =
                std::make_shared<const openisac::power_control::AllocationPlan>(
                    std::move(*selected_plan));
        }

        prof_step_start = ProfileClock::now();
        bool enqueued = false;
        bool counted_full_wait = false;
        size_t queued_packets_ahead = 0;
        if (do_latency_profile && pkt_ingest_ns != 0) {
            queued_packet.ingest_time_ns = pkt_ingest_ns;
            queued_packet.encoded_time_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
                std::chrono::high_resolution_clock::now().time_since_epoch()).count();
        }
        auto& packet_queue = _cfg.power_control.phase4.fast_dynamic_control && queued_packet.announced_plan_id
            ? _plan_packet_buffer : _data_packet_buffer;
        SPSCBackoff enqueue_backoff;
        while (_running.load(std::memory_order_relaxed)) {
            queued_packets_ahead = packet_queue.size();
            if (packet_queue.try_push(std::move(queued_packet))) {
                enqueued = true;
                break;
            }
            if (_arq_enabled) {
                if (!counted_full_wait) {
                    _arq_encoded_queue_full_events.fetch_add(1, std::memory_order_relaxed);
                    counted_full_wait = true;
                }
                _log_arq_profile_if_due("encoded_queue_full", arq_now_ms());
            }
            enqueue_backoff.pause();
        }
        if (!enqueued) {
            _data_packet_pool.release(std::move(queued_packet.qpsk_indices));
            return false;
        }
        if (downlink_payload)
            _trace_dl_payload(retry_payload ? "dl_payload_reencoded_bs" : "dl_payload_enqueued_bs",
                              {downlink_payload, mini_header.seq});
        // ARQ: only track packets after they are accepted by the encoded queue.
        // The timeout starts at the estimated air time, not at LDPC encode time;
        // otherwise a deep encoded queue triggers retransmission before first TX.
        if (should_track_arq) {
            const int64_t now = arq_now_ms();
            const int64_t tx_due_ms =
                now + _estimate_arq_queue_delay_ms(
                    queued_packets_ahead,
                    packet_resource_elements);
            if (_dl_arq_tx.try_insert_encoded(arq_seq, payload_data, payload_len,
                                              std::move(arq_copy), tx_due_ms)) {
                _arq_dl_packets_tracked.fetch_add(1, std::memory_order_relaxed);
            } else {
                const uint64_t failures =
                    _arq_dl_track_failures.fetch_add(1, std::memory_order_relaxed) + 1;
                if (failures <= 20 || (failures % 100) == 0) {
                    LOG_G_WARN_M(ArqDl) << "[BS ARQ DL] failed to track transmitted packet"
                                 << ": seq=" << arq_seq
                                 << ", failures=" << failures
                                 << "; packet cannot be retransmitted";
                }
                _log_arq_profile_if_due("track_failed", now);
            }
        }
        prof_step_end = ProfileClock::now();
        profile.enqueue_us =
            std::chrono::duration<double, std::micro>(prof_step_end - prof_step_start).count();
        return true;
    }

    // ARQ: handle a decoded uplink payload. Returns true if consumed (feedback).
    // Called from UplinkRxEngine's decode thread via the intercept callback.
    // Feedback frames are identified by the mini-header flag, not payload sniffing.
    bool _handle_arq_uplink_payload(const uint8_t* data, size_t len, uint16_t seq, uint8_t flags) {
        _arq_ul_intercept_payloads.fetch_add(1, std::memory_order_relaxed);
        if (openisac::framing::is_plan_verification(flags)) {
            if (_one_shot()) {
                try {
                    const auto message = openisac::power_control::parse_phase4_message(
                        data, len, _cfg.ofdm.fft_size);
                    std::lock_guard<std::mutex> lock(_phase3_input_mutex);
                    const auto state = _one_shot_state.load();
                    if ((state == OneShotState::Acknowledged || state == OneShotState::Measuring ||
                         state == OneShotState::Verified) && _one_shot_plan &&
                        (message.type == openisac::power_control::Phase4MessageType::PlanAcknowledgement ||
                         message.recorder_status) &&
                        message.plan_id == _one_shot_plan->plan_id &&
                        message.activation_frame == _one_shot_plan->activation_frame &&
                        message.plan_tag == _one_shot_plan_tag &&
                        _csi_actual_plan.load() == message.plan_id) {
                        _one_shot_ue_recorder = message.recorder_status;
                        if (state == OneShotState::Acknowledged) {
                            _one_shot_state.store(OneShotState::Verified);
                            openisac::offline::RecorderEvent event;
                            event.event = "one_shot_plan_verified_by_ue";
                            event.detail = "plan_id=" + std::to_string(message.plan_id);
                            _offline_recorder.emit_event(std::move(event));
                        }
                    }
                } catch (const std::exception& error) {
                    LOG_G_WARN_M(Sensing) << "[OneShot] Invalid UE verification: " << error.what();
                }
            }
            return true;
        }
        if (LdpcPacketFraming::is_power_control_update_flags(flags)) {
            if (openisac::power_control::is_csi_feedback(data,len)) {
                _receive_downlink_feedback(data,len);return true;
            }
            if (!_phase4_plan_controller) return true;
            try {
                const auto message =
                    openisac::power_control::parse_phase4_message(
                        data, len, _cfg.ofdm.fft_size);
                const bool accepted =
                    _phase4_plan_controller->accept_acknowledgement(
                        message);
                if (_one_shot() && accepted) {
                    std::lock_guard<std::mutex> lock(_phase3_input_mutex);
                    if (_one_shot_state.load() == OneShotState::Uploading &&
                        _one_shot_plan && _one_shot_plan->plan_id == message.plan_id) {
                        _one_shot_last_verification_ms = 0.0;
                        _one_shot_state.store(OneShotState::Acknowledged);
                    }
                }
                openisac::offline::RecorderEvent event;
                event.event = accepted
                    ? "power_control_plan_acknowledged"
                    : "power_control_plan_ack_rejected";
                event.detail =
                    "plan_id=" + std::to_string(message.plan_id) +
                    ", plan_tag=" +
                    std::to_string(message.plan_tag);
                event.air_frame_seq =
                    _next_tx_frame_seq.load(std::memory_order_relaxed);
                _offline_recorder.emit_event(std::move(event));
                LOG_G_INFO_M(Sensing)
                    << "[Power_Control_Phase4] UE ACK "
                    << (accepted ? "accepted" : "rejected")
                    << " for plan_id=" << message.plan_id;
            } catch (const std::exception& error) {
                LOG_G_WARN_M(Sensing)
                    << "[Power_Control_Phase4] invalid UE ACK: "
                    << error.what();
            }
            return true;
        }
        if (LdpcPacketFraming::is_arq_feedback_flags(flags)) {
            _arq_ul_intercept_feedback_flags.fetch_add(1, std::memory_order_relaxed);
            // This is an ARQ ACK from the UE for our DL packets. Feedback frames
            // carry their own seq space and are never tracked in the UL RX window.
            ArqFeedback ack;
            if (ArqFeedback::try_unpack(data, len, ack)) {
                const int64_t now = arq_now_ms();
                size_t released = 0;
                if (ack.direction != 0) {
                    const uint64_t dropped =
                        _arq_dl_ack_direction_mismatch.fetch_add(
                            1, std::memory_order_relaxed) + 1;
                    if (dropped <= 20 || (dropped % 100) == 0) {
                        LOG_G_WARN_M(ArqDl) << "[BS ARQ DL] ACK direction mismatch; dropping feedback"
                                     << ": direction=" << static_cast<int>(ack.direction)
                                     << ", expected=0, dropped=" << dropped;
                    }
                    _log_arq_profile_if_due("dl_ack_direction_bad", now);
                } else {
                    released = _dl_arq_tx.process_ack(ack, now);
                }
                _arq_dl_acks_received.fetch_add(1, std::memory_order_relaxed);
                _arq_dl_ack_released_total.fetch_add(released, std::memory_order_relaxed);
                _arq_dl_last_ack_base.store(ack.ack_base, std::memory_order_relaxed);
                _arq_dl_last_ack_bitmap.store(ack.ack_bitmap, std::memory_order_relaxed);
                _arq_dl_last_ack_released.store(released, std::memory_order_relaxed);
                _log_arq_profile_if_due("dl_ack", now);
            } else {
                const uint64_t dropped =
                    _arq_dl_invalid_feedback.fetch_add(1, std::memory_order_relaxed) + 1;
                if (dropped <= 20 || (dropped % 100) == 0) {
                    LOG_G_WARN_M(ArqDl) << "[BS ARQ DL] invalid ACK feedback; dropping packet"
                                 << ": payload_bytes=" << len
                                 << ", dropped=" << dropped;
                }
                _log_arq_profile_if_due("invalid_feedback", arq_now_ms());
            }
            return true; // consumed; do not forward to UDP
        }
        _arq_ul_intercept_data_flags.fetch_add(1, std::memory_order_relaxed);
        if (_cfg.uplink_arq.arq_enabled) {
            const uint64_t skip_before = _ul_arq_rx.skip_count();
            const uint64_t outside_before = _ul_arq_rx.outside_window_drop_count();
            const uint64_t reorder_before = _ul_arq_rx.reorder_drop_count();
            const uint64_t skip_buffer_before = _ul_arq_rx.skip_buffer_drop_count();
            const bool accepted = _ul_arq_rx.process_received(seq, data, len);
            if (_ul_arq_rx.skip_count() != skip_before) {
                LOG_G_WARN_M(ArqUl) << "[BS ARQ UL] advanced receive window past missing packets"
                             << ": seq=" << seq
                             << ", skip_count=" << _ul_arq_rx.skip_count();
            }
            if (_ul_arq_rx.outside_window_drop_count() != outside_before) {
                LOG_G_WARN_M(ArqUl) << "[BS ARQ UL] packet remained outside receive window; dropping"
                             << ": seq=" << seq
                             << ", dropped=" << _ul_arq_rx.outside_window_drop_count();
            }
            if (_ul_arq_rx.reorder_drop_count() != reorder_before ||
                _ul_arq_rx.skip_buffer_drop_count() != skip_buffer_before) {
                LOG_G_WARN_M(ArqUl) << "[BS ARQ UL] ordered-delivery buffer discarded packets"
                             << ": capacity_drops=" << _ul_arq_rx.reorder_drop_count()
                             << ", window_skip_drops=" << _ul_arq_rx.skip_buffer_drop_count();
            }
            if (accepted) {
                _arq_ul_data_accepted.fetch_add(1, std::memory_order_relaxed);
            } else {
                _arq_ul_data_duplicates.fetch_add(1, std::memory_order_relaxed);
            }
            const int64_t now = arq_now_ms();
            if (_ul_arq_rx.should_send_ack(now)) {
                ArqFeedback ack = _ul_arq_rx.generate_ack();
                std::vector<uint8_t> fb_payload;
                ack.pack(fb_payload);
                {
                    std::lock_guard<std::mutex> lock(_arq_feedback_mutex);
                    _arq_pending_feedback.push_back(std::move(fb_payload));
                }
                _arq_dl_feedback_enqueued.fetch_add(1, std::memory_order_relaxed);
                _ul_arq_rx.mark_ack_sent(now);
                _log_arq_profile_if_due("ul_ack_feedback_enqueued", now);
            }
            if (!accepted) {
                return true; // duplicate, suppress
            }
        }
        return false; // not consumed; let normal UDP output proceed
    }

    /**
     * @brief LDPC Encoding Thread.
     * 
     * Consumes already-received payload packets from the UDP receive thread.
     * 1. Constructs a protocol header.
     * 2. Performs LDPC encoding on the header and payload.
     * 3. Scrambles and interleaves the encoded bits.
     * 4. Maps interleaved bits to QPSK symbols.
     * 5. Pushes ready-to-modulate packets to the data buffer.
     */
    void _ldpc_encode_proc() {
        async_logger::LoggerThreadModeGuard log_mode_guard(async_logger::LoggerThreadMode::NonRealtime);
        radio::set_thread_priority(0.2f, true);
        bind_current_thread_from_downlink_hint(_cfg, 2);
        prefault_thread_stack();
        const bool do_latency_profile =
            LOG_MOD_ON(ModProfiling);

        static double prof_header_encode_total = 0.0;
        static double prof_payload_encode_total = 0.0;
        static double prof_enqueue_total = 0.0;
        static int prof_packet_count = 0;
        constexpr int PROF_REPORT_INTERVAL = 100;

        auto accumulate_profile = [&](const EncodePacketProfile& profile) {
            prof_header_encode_total += profile.header_encode_us;
            prof_payload_encode_total += profile.payload_encode_us;
            prof_enqueue_total += profile.enqueue_us;
            ++prof_packet_count;
            if (prof_packet_count >= PROF_REPORT_INTERVAL &&
                LOG_MOD_ON(ModLdpcProfiling)) {
                const double total =
                    prof_header_encode_total + prof_payload_encode_total + prof_enqueue_total;
                std::ostringstream oss;
                oss << "\n========== _ldpc_encode_proc Profiling (avg per packet, us) ==========\n"
                    << "Header Encode:        " << prof_header_encode_total / prof_packet_count << " us\n"
                    << "Payload Encode:       " << prof_payload_encode_total / prof_packet_count << " us\n"
                    << "Enqueue:              " << prof_enqueue_total / prof_packet_count << " us\n"
                    << "TOTAL:                " << total / prof_packet_count << " us\n"
                    << "======================================================================\n";
                LOG_G_INFO_M(ModLdpcProfiling) << oss.str();
                prof_header_encode_total = 0.0;
                prof_payload_encode_total = 0.0;
                prof_enqueue_total = 0.0;
                prof_packet_count = 0;
            }
        };

        if (_measurement_enabled) {
            std::vector<uint8_t> payload;
            payload.reserve(_cfg.measurement.measurement_payload_bytes);
            uint32_t active_epoch_id = 0;
            uint32_t seq_in_epoch = 0;
            uint32_t packets_sent_in_epoch = 0;

            while (_running.load(std::memory_order_relaxed)) {
                const uint32_t requested_epoch = _measurement_requested_epoch.exchange(
                    0, std::memory_order_acq_rel);
                if (requested_epoch > 0) {
                    if (active_epoch_id > 0 && packets_sent_in_epoch < _cfg.measurement.measurement_packets_per_point) {
                        LOG_G_WARN_M(Config) << "Interrupting measurement epoch " << active_epoch_id
                                     << " after " << packets_sent_in_epoch << " packets.";
                    }
                    active_epoch_id = requested_epoch;
                    seq_in_epoch = 0;
                    packets_sent_in_epoch = 0;
                }

                if (active_epoch_id == 0) {
                    std::this_thread::sleep_for(std::chrono::milliseconds(1));
                    continue;
                }

                MeasurementPayloadMetadata meta;
                meta.epoch_id = active_epoch_id;
                meta.seq_in_epoch = seq_in_epoch;
                meta.packets_per_point = _cfg.measurement.measurement_packets_per_point;
                meta.payload_bytes = static_cast<uint32_t>(_cfg.measurement.measurement_payload_bytes);
                meta.prbs_seed = _cfg.measurement.measurement_prbs_seed;
                meta.tx_gain_x10 = _measurement_tx_gain_x10.load(std::memory_order_relaxed);
                if (!build_measurement_payload(payload, meta)) {
                    LOG_G_ERROR_M(Config) << "Failed to build measurement payload.";
                    break;
                }

                const int64_t pkt_ingest_ns = do_latency_profile
                    ? std::chrono::duration_cast<std::chrono::nanoseconds>(
                        std::chrono::high_resolution_clock::now().time_since_epoch()).count()
                    : 0;
                EncodePacketProfile profile;
                if (!_encode_and_enqueue_payload(
                        payload.data(), payload.size(), pkt_ingest_ns, do_latency_profile, profile)) {
                    break;
                }
                accumulate_profile(profile);

                if (active_epoch_id > 0) {
                    ++seq_in_epoch;
                    ++packets_sent_in_epoch;
                    if (packets_sent_in_epoch >= _cfg.measurement.measurement_packets_per_point) {
                        const double tx_gain_db =
                            static_cast<double>(_measurement_tx_gain_x10.load(std::memory_order_relaxed)) / 10.0;
                        _append_measurement_epoch_row(active_epoch_id, tx_gain_db, packets_sent_in_epoch);
                        active_epoch_id = 0;
                        seq_in_epoch = 0;
                        packets_sent_in_epoch = 0;
                    }
                }
            }

            if (active_epoch_id > 0 && packets_sent_in_epoch > 0) {
                const double tx_gain_db =
                    static_cast<double>(_measurement_tx_gain_x10.load(std::memory_order_relaxed)) / 10.0;
                _append_measurement_epoch_row(active_epoch_id, tx_gain_db, packets_sent_in_epoch);
            }
            return;
        }

        _udp_encode_proc(do_latency_profile, accumulate_profile);
    }

    void _udp_recv_proc() {
        bind_current_thread_from_downlink_hint(_cfg, 3);
        const int sock = socket(AF_INET, SOCK_DGRAM, 0);
        if (sock < 0) {
            LOG_G_ERROR_M(Mod) << "UDP socket create failed";
            return;
        }
        _udp_sock.store(sock, std::memory_order_release);

        auto close_sock = [&]() {
            int expected = sock;
            if (_udp_sock.compare_exchange_strong(expected, -1, std::memory_order_acq_rel)) {
                close(sock);
            }
        };

        int enable = 1;
        setsockopt(sock, SOL_SOCKET, SO_REUSEADDR, &enable, sizeof(enable));
        constexpr int rcvbuf_size = 4 * 1024 * 1024;
        setsockopt(sock, SOL_SOCKET, SO_RCVBUF, &rcvbuf_size, sizeof(rcvbuf_size));
        memset(&_udp_addr, 0, sizeof(_udp_addr));
        _udp_addr.sin_family = AF_INET;
        _udp_addr.sin_port = htons(static_cast<uint16_t>(_cfg.network_output.udp_input_port));
        if (_cfg.network_output.udp_input_ip == "0.0.0.0") {
            _udp_addr.sin_addr.s_addr = INADDR_ANY;
        } else if (inet_pton(AF_INET, _cfg.network_output.udp_input_ip.c_str(), &_udp_addr.sin_addr) != 1) {
            LOG_G_ERROR_M(Config) << "Invalid BS UDP bind IP: " << _cfg.network_output.udp_input_ip;
            close_sock();
            return;
        }
        if (bind(sock, (sockaddr*)&_udp_addr, sizeof(_udp_addr)) < 0) {
            LOG_G_ERROR_M(Mod) << "UDP bind failed";
            close_sock();
            return;
        }
        fcntl(sock, F_SETFL, O_NONBLOCK);
        const bool overflow_reporting = enable_udp_rx_overflow_reporting(sock);
        if (!overflow_reporting) {
            LOG_G_WARN_M(Mod) << "BS UDP input could not enable kernel overflow reporting; "
                         << "socket-buffer drops may be unobservable";
        }

        // A legal UDP datagram can carry up to 65,507 bytes. Keep a full-size
        // buffer so oversized application payloads are rejected explicitly by
        // the framing checks below instead of being silently truncated by recv().
        std::vector<uint8_t> udp_buf(65536);
        uint64_t dropped_payload_warn_count = 0;
        uint32_t last_kernel_drop_count = 0;
        while (_running.load(std::memory_order_relaxed)) {
            const UdpDatagramReceiveResult received =
                receive_udp_datagram(sock, udp_buf.data(), udp_buf.size());
            if (received.bytes < 0) {
                if (errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR) {
                    LOG_G_WARN_M(Mod) << "BS UDP input receive failed: " << std::strerror(errno);
                }
                std::this_thread::sleep_for(std::chrono::milliseconds(1));
                continue;
            }
            if (received.has_kernel_drop_count) {
                const uint32_t dropped = received.kernel_drop_count - last_kernel_drop_count;
                last_kernel_drop_count = received.kernel_drop_count;
                if (dropped > 0) {
                    LOG_G_WARN_M(Mod) << "BS UDP socket receive buffer overflow; kernel dropped "
                                 << dropped << " datagrams"
                                 << ": cumulative=" << received.kernel_drop_count;
                }
            }
            if (received.truncated) {
                LOG_G_WARN_M(Mod) << "BS UDP input datagram exceeded receive buffer; dropping truncated packet"
                             << ": copied_bytes=" << received.bytes
                             << ", buffer_bytes=" << udp_buf.size();
                continue;
            }
            const ssize_t recv_len = received.bytes;
            if (recv_len == 0) {
                LOG_RT_WARN_HZ_M(Mod, 1)
                    << "BS UDP input received an empty datagram; dropping packet";
                continue;
            }
            if (_data_resource_layout.payload_re_count == 0) {
                ++dropped_payload_warn_count;
                if (dropped_payload_warn_count <= 20 || (dropped_payload_warn_count % 100) == 0) {
                    LOG_G_WARN_M(Mod) << "Dropping UDP payload because data_resource_blocks select 0 payload RE per frame. "
                                 << "dropped_packets=" << dropped_payload_warn_count;
                }
                continue;
            }
            if (_one_shot() && !_one_shot_udp_open.load()) continue;
            RawUdpPacket* pkt = _raw_udp_buffer.producer_slot();
            if (pkt == nullptr) {
                static std::atomic<uint64_t> drop_count{0};
                const uint64_t dc = drop_count.fetch_add(1, std::memory_order_relaxed) + 1;
                if (_arq_enabled) {
                    _arq_raw_udp_drops.fetch_add(1, std::memory_order_relaxed);
                    _log_arq_profile_if_due("raw_udp_full", arq_now_ms());
                }
                if (dc <= 20 || (dc % 100) == 0) {
                    LOG_G_WARN_M(Mod) << "UDP recv intermediate buffer full, dropping packet: dropped=" << dc;
                }
                continue;
            }
            pkt->bytes.resize(static_cast<size_t>(recv_len));
            std::memcpy(pkt->bytes.data(), udp_buf.data(), static_cast<size_t>(recv_len));
            pkt->ingest_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
                std::chrono::high_resolution_clock::now().time_since_epoch()).count();
            _raw_udp_buffer.producer_commit();
        }
        close_sock();
    }

    template <typename AccumulateProfile>
    void _udp_encode_proc(bool do_latency_profile, AccumulateProfile& accumulate_profile) {
        std::vector<uint16_t> retransmit_seqs;
        while (_running.load(std::memory_order_relaxed)) {
            const auto one_shot_state = _one_shot_state.load(std::memory_order_relaxed);
            if (_one_shot() && (one_shot_state == OneShotState::Acknowledged ||
                                one_shot_state == OneShotState::Measuring)) {
                std::vector<std::uint8_t> verification;
                {
                    std::lock_guard<std::mutex> lock(_phase3_input_mutex);
                    const auto now = openisac::power_control::csi_steady_ms();
                    _update_one_shot_timeout_locked(now);
                    const auto state = _one_shot_state.load();
                    const bool stopping = state == OneShotState::Measuring && !_one_shot_udp_open.load();
                    const bool ue_recording = state == OneShotState::Measuring &&
                        _one_shot_ue_recorder &&
                        (stopping || _one_shot_ue_recorder->state != openisac::power_control::Phase4RecorderStatus::State::Failed) &&
                        _one_shot_ue_recorder->state != openisac::power_control::Phase4RecorderStatus::State::Stopped;
                    if ((state == OneShotState::Acknowledged || ue_recording) && _one_shot_plan &&
                        _next_tx_frame_seq.load() >= _one_shot_plan->activation_frame &&
                        now - _one_shot_last_verification_ms >= 500.0) {
                        _one_shot_last_verification_ms = now;
                        const auto make_request = stopping
                            ? openisac::power_control::make_phase4_stop_recording
                            : openisac::power_control::make_phase4_plan_acknowledgement;
                        verification = make_request(_one_shot_plan->plan_id,
                            _one_shot_plan->activation_frame, _one_shot_plan_tag);
                    }
                }
                if (!verification.empty()) {
                    EncodePacketProfile profile;
                    if (!_encode_and_enqueue_payload(verification.data(), verification.size(),
                            0, false, profile, false, false, openisac::framing::kPlanVerification)) break;
                }
            }
            if (_phase4_plan_controller) {
                const double health_now = openisac::power_control::csi_steady_ms();
                if (!_one_shot() && _cfg.uplink.enabled && health_now - _csi_last_health_ms >= 1000.0) {
                    _csi_last_health_ms = health_now;
                    std::string reason;
                    {
                        std::unique_lock<std::mutex> lock(_phase3_input_mutex, std::try_to_lock);
                        if (lock.owns_lock()) {
                            if (!_phase3_latest_communication_csi) reason = "selected_communication_csi_missing";
                            else {
                                try { _validate_communication_snapshot(*_phase3_latest_communication_csi); }
                                catch (const std::exception& e) { reason = e.what(); }
                            }
                        }
                    }
                    if (!reason.empty()) _csi_reason(reason);
                }
                const auto rejected = _csi_rejected_tx_plan.load(std::memory_order_acquire);
                if (rejected && rejected != _csi_last_rollback_plan) {
                    _phase4_plan_controller->reject_untransmitted_plan(rejected);
                    _csi_last_rollback_plan = rejected;
                    _csi_reason("csi_expired_or_gain_changed_at_tx plan_id=" + std::to_string(rejected));
                }
                if (_phase4_plan_controller->expire_candidate(_next_tx_frame_seq.load(std::memory_order_relaxed)))
                    _csi_reason("csi_expired_before_activation");
                const auto announcement =
                    _phase4_plan_controller->announcement_if_due(
                        _next_tx_frame_seq.load(
                            std::memory_order_relaxed));
                if (announcement.has_value()) {
                    EncodePacketProfile profile;
                    if (!_encode_and_enqueue_payload(
                            announcement->data(),
                            announcement->size(),
                            0,
                            false,
                            profile,
                            false,
                            false,
                            LdpcPacketFraming::
                                kFlagPowerControlUpdate)) {
                        break;
                    }
                    openisac::offline::RecorderEvent event;
                    event.event = "power_control_plan_announced";
                    event.detail =
                        "payload_bytes=" +
                        std::to_string(announcement->size()) +
                        ", attempt=" + std::to_string(
                            _phase4_plan_controller->
                                announcement_count());
                    event.air_frame_seq =
                        _next_tx_frame_seq.load(
                            std::memory_order_relaxed);
                    _offline_recorder.emit_event(std::move(event));
                }
            }
            if (_uses_downlink_feedback() &&
                (!_one_shot() || _one_shot_state.load() == OneShotState::Collecting) &&
                (_cfg.power_control.fast_dl_profiles ||
                 (_phase4_plan_controller && !_phase4_plan_controller->pending_plan()))) {
                const auto frame=_next_tx_frame_seq.load(std::memory_order_relaxed);
                if(frame>=_csi_last_probe_frame+_cfg.power_control.phase3.communication_csi.interval_frames) {
                    _csi_last_probe_frame=frame;
                    openisac::power_control::CsiProbe probe{++_csi_probe_token,_csi_actual_plan.load(std::memory_order_acquire),
                        communication_csi_waveform_id(_cfg),static_cast<std::uint32_t>(_cfg.ofdm.fft_size),
                        _cfg.power_control.phase3.communication_csi.group_size};
                    auto bytes=openisac::power_control::encode_csi_probe(probe);EncodePacketProfile profile;
                    if(!_encode_and_enqueue_payload(bytes.data(),bytes.size(),0,false,profile,false,false,LdpcPacketFraming::kFlagPowerControlUpdate)) break;
                    _csi_reason("awaiting_downlink_feedback token="+std::to_string(probe.token));
                }
            }
            // ARQ: inject pending feedback packets with highest priority
            if (_arq_enabled || _cfg.uplink_arq.arq_enabled) {
                std::deque<std::vector<uint8_t>> pending_fb;
                {
                    std::lock_guard<std::mutex> lock(_arq_feedback_mutex);
                    pending_fb.swap(_arq_pending_feedback);
                }
                for (auto& fb : pending_fb) {
                    EncodePacketProfile profile;
                    if (_encode_and_enqueue_payload(
                            fb.data(), fb.size(), 0, false, profile, false, true)) {
                        _arq_dl_feedback_transmitted.fetch_add(1, std::memory_order_relaxed);
                    }
                }
            }

            if (_arq_enabled) {
                // ARQ: handle DL retransmissions (priority over new data)
                const int64_t now = arq_now_ms();
                const size_t abandoned = _dl_arq_tx.drop_abandoned(now);
                if (abandoned > 0) {
                    LOG_G_WARN_M(ArqDl) << "[BS ARQ DL] max retries exceeded; dropping "
                                 << abandoned << " unacknowledged packets";
                }
                _dl_arq_tx.get_retransmit(retransmit_seqs, now);
                for (uint16_t seq : retransmit_seqs) {
                    const size_t encoded_cap = _data_packet_buffer.capacity();
                    const size_t encoded_size = _data_packet_buffer.size();
                    const size_t retx_high_water =
                        std::max<size_t>(1, (encoded_cap * 3) / 4);
                    if (encoded_cap > 0 && encoded_size >= retx_high_water) {
                        _log_arq_profile_if_due("retx_deferred_queue_high", now);
                        break;
                    }

                    ArqTxEntry entry;
                    if (!_dl_arq_tx.get_entry_copy(seq, entry)) {
                        continue;
                    }
                    if (!entry.encoded_qpsk.empty()) {
                        // Cheap retransmit: push pre-encoded QPSK directly
                        AlignedIntVector retrans = _data_packet_pool.acquire();
                        retrans.assign(entry.encoded_qpsk.begin(), entry.encoded_qpsk.end());
                        EncodedPacket queued_retransmission{};
                        queued_retransmission.mixed_payload =
                            power_control_fixed_mode_enabled(
                                _cfg.power_control);
                        queued_retransmission.ground_truth = _make_packet_ground_truth(
                            entry.raw_payload.data(),
                            entry.raw_payload.size(),
                            retrans,
                            seq,
                            LdpcPacketFraming::kFlags,
                            nullptr,
                            power_control_fixed_mode_enabled(
                                _cfg.power_control));
                        queued_retransmission.qpsk_indices = std::move(retrans);
                        const size_t queued_packets_ahead = _data_packet_buffer.size();
                        if (!_data_packet_buffer.try_push(
                                std::move(queued_retransmission))) {
                            _data_packet_pool.release(
                                std::move(queued_retransmission.qpsk_indices));
                            _arq_encoded_queue_full_events.fetch_add(1, std::memory_order_relaxed);
                            _log_arq_profile_if_due("retx_encoded_queue_full", arq_now_ms());
                            break;
                        }
                        const int64_t estimated_tx_ms =
                            now + _estimate_arq_queue_delay_ms(
                                queued_packets_ahead, entry.encoded_qpsk.size());
                        _arq_dl_retransmit_enqueued.fetch_add(1, std::memory_order_relaxed);
                        _dl_arq_tx.mark_transmitted(seq, estimated_tx_ms);
                    } else {
                        const size_t encoded_cap = _data_packet_buffer.capacity();
                        const size_t encoded_size = _data_packet_buffer.size();
                        const size_t retx_high_water =
                            std::max<size_t>(1, (encoded_cap * 3) / 4);
                        if (encoded_cap > 0 && encoded_size >= retx_high_water) {
                            _log_arq_profile_if_due("retx_deferred_queue_high", now);
                            break;
                        }
                        EncodePacketProfile profile;
                        const bool enqueued = _encode_and_enqueue_payload(
                            entry.raw_payload.data(), entry.raw_payload.size(),
                            0, false, profile, false);
                        if (!enqueued) {
                            break;
                        }
                        const size_t payload_blocks =
                            LdpcPacketFraming::payload_blocks_for_len(entry.raw_payload.size());
                        const size_t packet_qpsk_symbols =
                            LdpcPacketFraming::packet_qpsk_symbols(payload_blocks);
                        const int64_t estimated_tx_ms =
                            now + _estimate_arq_queue_delay_ms(encoded_size, packet_qpsk_symbols);
                        _arq_dl_retransmit_enqueued.fetch_add(1, std::memory_order_relaxed);
                        _dl_arq_tx.mark_transmitted(seq, estimated_tx_ms);
                    }
                }
                _log_arq_profile_if_due("periodic", arq_now_ms());
            }

            const bool injected_ertm_payload = _try_inject_ertm_payload();

            std::shared_ptr<const DownlinkPayload> retry;
            {
                std::lock_guard<std::mutex> lock(_dl_retry_mutex);
                if (!_dl_retry_payloads.empty()) {
                    retry = std::move(_dl_retry_payloads.front());
                    _dl_retry_payloads.pop_front();
                }
            }
            if (retry) {
                EncodePacketProfile profile;
                if (!_encode_and_enqueue_payload(retry->bytes.data(), retry->bytes.size(), retry->ingest_ns,
                        do_latency_profile, profile, false, false, LdpcPacketFraming::kFlags, retry, true)) break;
                accumulate_profile(profile);
                continue;
            }
            RawUdpPacket* pkt = nullptr;
            // Multiplex internal payload sources and UDP without blocking on the
            // UDP queue. eRTM reports must keep flowing even when no user data is
            // arriving on the downlink UDP input.
            if (!_arq_enabled || !_dl_arq_tx.has_retransmit_pending(arq_now_ms())) {
                pkt = _raw_udp_buffer.consumer_slot();
            }
            if (!_running.load(std::memory_order_relaxed)) break;
            if (injected_ertm_payload && pkt == nullptr) {
                continue;
            }
            if (pkt == nullptr) {
                std::this_thread::sleep_for(std::chrono::microseconds(200));
                continue;
            }
            // ARQ: check window room before encoding new data
            if (_arq_enabled && !_dl_arq_tx.has_room()) {
                const uint64_t drops =
                    _arq_dl_window_drops.fetch_add(1, std::memory_order_relaxed) + 1;
                if (drops <= 20 || (drops % 100) == 0) {
                    LOG_G_WARN_M(ArqDl) << "[BS ARQ DL] TX window full, dropping new packet: dropped="
                                 << drops;
                }
                _log_arq_profile_if_due("window_full_drop", arq_now_ms());
                _raw_udp_buffer.consumer_pop();
                continue;
            }
            EncodePacketProfile profile;
            std::shared_ptr<const DownlinkPayload> payload;
            if (_phase4_plan_controller && !_arq_enabled) {
                payload = std::make_shared<const DownlinkPayload>(DownlinkPayload{pkt->bytes, pkt->ingest_ns,
                    openisac::pilot_identity::crc32(pkt->bytes.data(), pkt->bytes.size())});
            }
            if (!_encode_and_enqueue_payload(
                    pkt->bytes.data(), pkt->bytes.size(),
                    pkt->ingest_ns, do_latency_profile, profile, true, false, LdpcPacketFraming::kFlags, payload)) {
                _raw_udp_buffer.consumer_pop();
                break;
            }
            _raw_udp_buffer.consumer_pop();
            accumulate_profile(profile);
        }
    }
    /**
     * @brief Modulation Thread.
     * 
     * Continuous loop that:
     * 1. Fetches data packets from the data buffer.
     * 2. Maps bits to QPSK symbols.
     * 3. Inserts pilots and ZC sequences (Sync).
     * 4. Performs IFFT to generate time-domain OFDM symbols.
     * 5. Adds Cyclic Prefix (CP).
     * 6. Pushes generated frames to the circular buffer for transmission.
     */
    void _modulation_proc() {
        async_logger::LoggerThreadModeGuard log_mode_guard(async_logger::LoggerThreadMode::Realtime);
        radio::set_thread_priority(0.6f, true);
        bind_current_thread_to_core(downlink_core_from_hint(_cfg, 1), "bs_modulation");
        prefault_thread_stack();
        const bool do_latency_profile =
            LOG_MOD_ON(ModProfiling);
        // Frame processing time statistics
        using Clock = std::chrono::steady_clock;
        Clock::time_point frame_start, frame_end;
        double total_processing_time = 0.0;
        int frame_count = 0;
        const double frame_budget_ms = _cfg.samples_per_frame() /
            _cfg.rf_sampling.sample_rate * 1000.0;
        const int REPORT_INTERVAL = std::max(1, static_cast<int>(
            std::ceil(1000.0 / std::max(frame_budget_ms, 0.001))));
        std::vector<double> frame_times(static_cast<size_t>(REPORT_INTERVAL));
        std::uint64_t generated_frames = 0, budget_overruns = 0;
        double worst_processing_ms = 0.0;

        // ============== Profiling variables ==============
        using ProfileClock = std::chrono::high_resolution_clock;
        double prof_data_fetch_total = 0.0;
        double prof_symbol_gen_total = 0.0;
        double prof_ifft_total = 0.0;
        double prof_cp_write_total = 0.0;
        double prof_tdd_blanking_total = 0.0;
        double prof_full_frame_total = 0.0;
        int prof_frame_count = 0;
        const int PROF_REPORT_INTERVAL = REPORT_INTERVAL;
        static uint64_t oversize_head_warn_count = 0;
        
        auto prof_step_start = ProfileClock::now();
        auto prof_step_end = prof_step_start;
        // =================================================

        const float base_scale =
            1.0f / std::sqrt(_cfg.ofdm.fft_size) / 4.0f;
        const size_t max_data_syms_per_frame = _data_resource_layout.payload_re_count;
        const size_t measurement_packet_limit_per_frame =
            (_measurement_enabled && _cfg.measurement.measurement_max_packets_per_frame > 0)
                ? _cfg.measurement.measurement_max_packets_per_frame
                : std::numeric_limits<size_t>::max();
        AlignedVector modulated_data_pool;
        modulated_data_pool.reserve(max_data_syms_per_frame);
        AlignedIntVector data_pool;
        data_pool.reserve(max_data_syms_per_frame);
        std::vector<EncodedPacketGroundTruth> packet_truth;
        std::vector<std::uint64_t> announced_plan_ids;
        std::vector<openisac::power_control::CsiProbe> csi_probes;
        packet_truth.reserve(16);
        std::optional<openisac::power_control::AllocationPlan>
            frame_power_control_plan;
        auto prepared_idle = _initial_idle_plan;
        LOG_RT_INFO_M(ModProfiling) << "Idle symbol method: scaled_cache (fixed)";
        AlignedVector idle_data_pool(max_data_syms_per_frame);
        auto idle_plan = prepared_idle->fallback->plan;
        double idle_plan_backoff = prepared_idle->backoff;
        std::uint8_t idle_plan_tag = prepared_idle->fallback->plan_tag;
        SPSCBackoff profile_queue_backoff;
#ifdef OPENISAC_TIMING_FAULT_INJECTION
        const char* stall_env = std::getenv("OPENISAC_TEST_MOD_STALL_US");
        const auto stall_us = radio_is_sim(_cfg) && stall_env ? std::stoul(stall_env) : 0UL;
        std::uint64_t test_frame_count = 0;
#endif

        while (_running.load()) {
            if ((_cfg.power_control.fast_dl_profiles || _cfg.power_control.phase4.fast_dynamic_control) &&
                _circular_buffer.full()) {
                profile_queue_backoff.pause();
                continue;
            }
            profile_queue_backoff.reset();
            frame_start = Clock::now(); // Record frame start time
#ifdef OPENISAC_TIMING_FAULT_INJECTION
            // Three faults, then an observation tail with continued UDP traffic.
            // Do not inject a final fault after the test sender has stopped.
            if (stall_us && ++test_frame_count <= 3 * 2048 && test_frame_count % 2048 == 0) {
                LOG_RT_WARN_M(ModProfiling) << "TEST modulation stall: " << stall_us << " us";
                std::this_thread::sleep_for(std::chrono::microseconds(stall_us));
            }
#endif

            // Acquire pre-allocated objects from pools (zero heap allocations)
            AlignedVector current_frame = _frame_pool.acquire();
            auto current_symbols = _acquire_symbol_frame();
            SymbolVector& current_symbols_ref = *current_symbols;

            // Pool of real data symbols available for this frame
            prof_step_start = ProfileClock::now();
            data_pool.clear();
            modulated_data_pool.clear();
            packet_truth.clear();
            announced_plan_ids.clear();
            csi_probes.clear();
            frame_power_control_plan.reset();
            std::shared_ptr<PreparedIdlePlan> frame_prepared_plan;
            std::vector<QueuedDownlinkPayload> frame_payloads;
            const auto fast_profile = _cfg.power_control.fast_dl_profiles
                ? std::atomic_load(&_latest_fast_profile) : nullptr;
            const auto fast_index = fast_profile ? fast_profile->profile_index : 0;
            const auto fast_plan = _cfg.power_control.fast_dl_profiles
                ? _fast_idle_plans[fast_index]->fallback->plan : nullptr;
            if (fast_plan)
                frame_power_control_plan = *fast_plan;
            if (fast_plan) {
                LdpcMiniHeader header;
                header.version = LdpcPacketFraming::kPowerControlVersion;
                header.flags = LdpcPacketFraming::kFlagPowerControl;
                header.plan_tag = _fast_idle_plans[fast_index]->fallback->plan_tag;
                std::array<int, LdpcPacketFraming::kControlSymbols> indices{};
                LdpcPacketFraming::write_control_qpsk(header, indices.data());
                for (const auto index : indices)
                    modulated_data_pool.push_back(_qpsk_symbol_from_int(index));
            }
            int64_t frame_ingest_ns = 0;  // T1: UDP recv time of first real packet
            int64_t frame_encoded_ns = 0; // T2: LDPC encode done time of first real packet
            size_t packets_pulled = 0;
            // Pull packets only when the *whole* packet fits in current frame room.
            while (modulated_data_pool.size() < max_data_syms_per_frame) {
                if (packets_pulled >= measurement_packet_limit_per_frame) {
                    break;
                }
                auto& packet_queue = modulated_data_pool.empty() && !_plan_packet_buffer.empty()
                    ? _plan_packet_buffer : _data_packet_buffer;
                EncodedPacket* pkt_slot = packet_queue.consumer_slot();
                if (pkt_slot == nullptr) {
                    break;
                }
                if (_phase4_plan_controller && frame_power_control_plan && pkt_slot->power_control_plan &&
                    frame_power_control_plan->plan_id != pkt_slot->power_control_plan->plan_id)
                    break;
                const size_t room =
                    max_data_syms_per_frame -
                    modulated_data_pool.size();
                if (fast_plan && pkt_slot->fast_profile_header) {
                    pkt_slot->power_control_plan = fast_plan;
                    auto& header = *pkt_slot->fast_profile_header;
                    header.plan_tag = _fast_idle_plans[fast_index]->fallback->plan_tag;
                    LdpcPacketFraming::write_control_qpsk(header, pkt_slot->qpsk_indices.data());
                }
                size_t pkt_size = 0;
                try {
                    pkt_size = _packet_resource_elements(
                        *pkt_slot, modulated_data_pool.size());
                } catch (const std::length_error& error) {
                    if (modulated_data_pool.empty()) {
                        LOG_G_WARN_M(ModLdpc)
                            << "[Power_Control_Phase1] queue head exceeds the "
                               "frame allocation: "
                            << error.what();
                    }
                    // A packet that only exceeds the remaining RE is retried
                    // from resource zero in the next frame.
                    break;
                } catch (const std::exception& error) {
                    LOG_G_WARN_M(ModLdpc)
                        << "[Power_Control_Phase1] queued packet cannot be mapped: "
                        << error.what();
                    break;
                }
                if (pkt_size > room) {
                    // Current frame has no room for the next complete packet: stop pulling.
                    // Leave remaining subcarriers blank/pregen in this frame.
                    if (pkt_size > max_data_syms_per_frame) {
                        // Keep packet in queue (strict "do not fetch if it does not fit").
                        // Warn periodically because this can stall queue progress.
                        oversize_head_warn_count++;
                        if (oversize_head_warn_count <= 20 || (oversize_head_warn_count % 100) == 0) {
                            LOG_RT_WARN_M(ModLdpc) << "[LDPC] Queue head packet exceeds per-frame capacity, not fetched: qpsk_syms="
                                          << pkt_size << ", max_qpsk_per_frame=" << max_data_syms_per_frame
                                          << ", warn_count=" << oversize_head_warn_count;
                        }
                    }
                    break;
                }
                EncodedPacket encoded_packet = std::move(*pkt_slot);
                if (encoded_packet.prepared_plan) frame_prepared_plan = std::move(encoded_packet.prepared_plan);
                if (encoded_packet.downlink_payload) frame_payloads.push_back(std::move(*encoded_packet.downlink_payload));
                if(encoded_packet.csi_probe)csi_probes.push_back(*encoded_packet.csi_probe);
                if (encoded_packet.announced_plan_id)
                    announced_plan_ids.push_back(*encoded_packet.announced_plan_id);
                packet_queue.consumer_pop();
                if (do_latency_profile && frame_ingest_ns == 0 && encoded_packet.ingest_time_ns != 0) {
                    frame_ingest_ns = encoded_packet.ingest_time_ns;
                    frame_encoded_ns = encoded_packet.encoded_time_ns;
                }
                if (encoded_packet.mixed_payload) {
                    if (!encoded_packet.power_control_plan) {
                        LOG_G_ERROR_M(ModLdpc)
                            << "[Power_Control_Phase4] mixed packet missing plan";
                        _data_packet_pool.release(
                            std::move(encoded_packet.qpsk_indices));
                        continue;
                    }
                    const auto& packet_plan =
                        *encoded_packet.power_control_plan;
                    if (!frame_power_control_plan.has_value()) {
                        frame_power_control_plan = packet_plan;
                    } else if (
                        frame_power_control_plan->plan_id !=
                            packet_plan.plan_id) {
                        // Multiple tagged plans remain decodable, but a frame
                        // has only one top-level recorder plan field.
                        frame_power_control_plan.reset();
                    }
                    const size_t packet_first =
                        modulated_data_pool.size();
                    for (size_t index = 0;
                         index < LdpcPacketFraming::kControlSymbols;
                         ++index) {
                        modulated_data_pool.push_back(
                            _qpsk_symbol_from_int(
                                encoded_packet.qpsk_indices[index]));
                    }
                    size_t bit_index =
                        LdpcPacketFraming::kControlSymbols;
                    size_t resource_index =
                        packet_first +
                        LdpcPacketFraming::kControlSymbols;
                    while (bit_index <
                           encoded_packet.qpsk_indices.size()) {
                        const size_t subcarrier =
                            static_cast<size_t>(
                                _payload_subcarrier_indices_flat[
                                    resource_index]);
                        const auto& constellation =
                            openisac::power_control::
                                constellation_definition(
                                    packet_plan
                                        .constellation_ids[subcarrier]);
                        std::uint16_t label = 0;
                        for (size_t bit = 0;
                             bit < constellation.bits_per_symbol;
                             ++bit) {
                            label = static_cast<std::uint16_t>(
                                label << 1U);
                            if (bit_index <
                                encoded_packet.qpsk_indices.size()) {
                                label =
                                    static_cast<std::uint16_t>(
                                        label |
                                        (encoded_packet
                                            .qpsk_indices[bit_index] &
                                         1));
                                ++bit_index;
                            }
                        }
                        modulated_data_pool.push_back(
                            openisac::power_control::
                                modulate_payload_label(
                                    packet_plan,
                                    subcarrier,
                                    label));
                        ++resource_index;
                    }
                } else {
                    data_pool.insert(
                        data_pool.end(),
                        encoded_packet.qpsk_indices.begin(),
                        encoded_packet.qpsk_indices.end());
                    for (const int index :
                         encoded_packet.qpsk_indices) {
                        modulated_data_pool.push_back(
                            _qpsk_symbol_from_int(index));
                    }
                }
                if (encoded_packet.ground_truth) {
                    packet_truth.push_back(
                        std::move(*encoded_packet.ground_truth));
                }
                _data_packet_pool.release(
                    std::move(encoded_packet.qpsk_indices));
                ++packets_pulled;
            }
            prof_step_end = ProfileClock::now();
            prof_data_fetch_total += std::chrono::duration<double, std::micro>(prof_step_end - prof_step_start).count();
            if (_arq_enabled && LOG_MOD_ON(Arq)) {
                _arq_profile_frames.fetch_add(1, std::memory_order_relaxed);
                _arq_profile_payload_re_used.fetch_add(
                    modulated_data_pool.size(),
                    std::memory_order_relaxed);
                _arq_profile_packets_pulled.fetch_add(packets_pulled, std::memory_order_relaxed);
            }
            // Control-only and idle frames retain the currently active waveform
            // and its digital scale, including while CSI/ACK updates are pending.
            if (!frame_power_control_plan && _phase4_plan_controller) {
                std::lock_guard<std::mutex> lock(_prepared_idle_mutex);
                frame_power_control_plan = _phase4_plan_controller->active_plan();
                if (frame_power_control_plan) frame_prepared_plan = _prepared_plan(frame_power_control_plan->plan_id);
            }
            const bool has_user_payload = std::any_of(
                packet_truth.begin(),
                packet_truth.end(),
                [](const EncodedPacketGroundTruth& truth) {
                    return LdpcPacketFraming::is_user_payload_flags(
                        truth.flags);
                });
            if (has_user_payload) {
                _offline_recorder.notify_payload_activity(
                    _one_shot() ? openisac::offline::PayloadDirection::Downlink
                                : openisac::offline::PayloadDirection::Any,
                    "BS communication TX received its first user payload");
            }

            // Monostatic sensing must not depend on application UDP traffic.
            // Announcement-only frames keep their legacy-QPSK control symbols,
            // but their idle RE and sensing metadata must retain the active
            // plan. Otherwise every announcement toggles plan -> none -> plan
            // and discards the partial sensing CPI (16-frame announcements can
            // starve a 20-frame CPI forever). Count actual queued packets here;
            // packet_truth is empty when recording is disabled.
            // A newly generated frame is queued behind the frames
            // already buffered, so this is a conservative lower bound for its
            // eventual air sequence. The controller therefore cannot activate
            // a plan before its requested activation frame.
            if (packets_pulled == announced_plan_ids.size() &&
                openisac::power_control::uses_only_monostatic_csi(_cfg.power_control.phase3) &&
                _phase4_plan_controller) {
                const std::uint64_t earliest_air_frame =
                    _next_tx_frame_seq.load(std::memory_order_relaxed) +
                    static_cast<std::uint64_t>(_circular_buffer.size());
                std::lock_guard<std::mutex> lock(_prepared_idle_mutex);
                frame_power_control_plan = _phase4_plan_controller->tx_plan(earliest_air_frame);
                if (frame_power_control_plan) frame_prepared_plan = _prepared_plan(frame_power_control_plan->plan_id);
            }

            if (!frame_power_control_plan.has_value() &&
                power_control_fixed_mode_enabled(_cfg.power_control)) {
                frame_power_control_plan = _cfg.power_control.static_plan;
            }
            if (frame_power_control_plan.has_value()) {
                if (!idle_plan || idle_plan->plan_id != frame_power_control_plan->plan_id) {
                    auto next = fast_plan ? _fast_idle_plans[fast_index] : frame_prepared_plan;
                    // Old tagged ARQ packets can select an earlier plan. Keep
                    // correctness even if it is no longer the prepared candidate.
                    if (!next) next = _idle_builder->prepare(_symbol_templates,
                        _payload_subcarrier_indices_flat, frame_power_control_plan,
                        power_control_digital_backoff(frame_power_control_plan, _cfg.power_control.phase3.allocation_subcarriers));
                    prepared_idle = std::move(next);
                    idle_plan = prepared_idle->fallback->plan;
                    idle_plan_backoff = prepared_idle->backoff;
                    idle_plan_tag = prepared_idle->fallback->plan_tag;
                }
            }

            double symbol_gen_time = 0.0;
            if (frame_power_control_plan.has_value()) {
                const auto idle_start = ProfileClock::now();
                prepared_idle->sequence.fill_symbols(modulated_data_pool.size(), idle_data_pool.data());
                symbol_gen_time += std::chrono::duration<double, std::micro>(
                    ProfileClock::now() - idle_start).count();
            }
            double ifft_time = 0.0;
            double cp_write_time = 0.0;
            double tdd_blanking_time = 0.0;
            float frame_scale = static_cast<float>(
                static_cast<double>(base_scale) /
                (frame_power_control_plan.has_value() ? idle_plan_backoff : 1.0));

            // Objects from pool are already correctly sized - no need to resize

            if (_cfg.ofdm.pilot_frame_id_enabled && ++_pilot_frame_counter == 0)
                throw std::overflow_error("pilot frame identity exhausted");
            const std::complex<float>* fixed_pilot_waveform = nullptr;
            const size_t symbol_samples = _cfg.ofdm.fft_size + _cfg.ofdm.cp_length;
            const size_t reference_bytes = _cfg.ofdm.fft_size * sizeof(std::complex<float>);
            for (size_t i = 0; i < _cfg.ofdm.num_symbols; ++i) {
                const size_t pos = _symbol_positions[i];
                auto* buf_ptr = current_frame.data() + pos;
                if (!_duplex_layout.is_downlink(i) &&
                    !_cfg.sensing.continuous_tx_during_tdd) {
                    const auto blank_start = ProfileClock::now();
                    std::fill_n(buf_ptr, _cfg.ofdm.fft_size + _cfg.ofdm.cp_length,
                                std::complex<float>(0.0f, 0.0f));
                    std::fill(current_symbols_ref[i].begin(), current_symbols_ref[i].end(),
                              std::complex<float>(0.0f, 0.0f));
                    tdd_blanking_time += std::chrono::duration<double, std::micro>(
                        ProfileClock::now() - blank_start).count();
                    continue;
                }

                // The first fixed pilot uses the regular FFTW plan and frame scale.
                // Reuse its CP and body before frame-wide normalization runs.
                if (_fixed_tdd_sensing_pilots[i] && fixed_pilot_waveform != nullptr) {
                    const auto copy_start = ProfileClock::now();
                    std::memcpy(current_symbols_ref[i].data(), _symbol_templates[i].data(),
                                reference_bytes);
                    std::copy_n(fixed_pilot_waveform, symbol_samples, buf_ptr);
                    cp_write_time += std::chrono::duration<double, std::micro>(
                        ProfileClock::now() - copy_start).count();
                    continue;
                }

                prof_step_start = ProfileClock::now();
                std::memcpy(_fft_in.data(), _symbol_templates[i].data(),
                            _cfg.ofdm.fft_size * sizeof(std::complex<float>));
                if (!is_reserved_sync_symbol(_cfg, i)) {
                    const int data_symbol_idx_int = _data_resource_layout.actual_symbol_to_data_symbol[i];
                    if (data_symbol_idx_int >= 0) {
                        const size_t data_symbol_idx = static_cast<size_t>(data_symbol_idx_int);
                        const size_t payload_begin = _data_resource_layout.payload_offsets[data_symbol_idx];
                        const size_t payload_end = _data_resource_layout.payload_offsets[data_symbol_idx + 1];
                        const size_t payload_count = payload_end - payload_begin;
                        const size_t payload_available =
                            (payload_begin <
                             modulated_data_pool.size())
                            ? std::min(
                                payload_count,
                                modulated_data_pool.size() -
                                    payload_begin)
                            : 0;
                        auto* __restrict__ fft_ptr = _fft_in.data();
                        const auto* __restrict__ payload_ptr = modulated_data_pool.data();
                        const int* __restrict__ payload_sc_ptr =
                            _payload_subcarrier_indices_flat.data() + payload_begin;

                        for (size_t payload_idx = 0; payload_idx < payload_available; ++payload_idx) {
                            const int k = payload_sc_ptr[payload_idx];
                            fft_ptr[k] = payload_ptr[payload_begin + payload_idx];
                        }
                        // Consume the sequence only on idle payload RE. Pilots
                        // and synchronization retain their known references.
                        if (frame_power_control_plan.has_value()) {
                            for (size_t payload_idx = payload_available;
                                 payload_idx < payload_count; ++payload_idx) {
                                const size_t k = static_cast<size_t>(payload_sc_ptr[payload_idx]);
                                fft_ptr[k] = idle_data_pool[payload_begin + payload_idx];
                            }
                        }
                    }
                }
                
                if (_cfg.ofdm.pilot_frame_id_enabled && i == openisac::pilot_identity::marker_symbol)
                    openisac::pilot_identity::apply(_fft_in.data(),
                        _data_resource_layout.non_pilot_subcarrier_indices,
                        _pilot_frame_session, _pilot_frame_counter);
                // Save frequency domain data of current symbol (for sensing) - direct memcpy
                std::memcpy(current_symbols_ref[i].data(), _fft_in.data(), _cfg.ofdm.fft_size * sizeof(std::complex<float>));
                prof_step_end = ProfileClock::now();
                symbol_gen_time += std::chrono::duration<double, std::micro>(prof_step_end - prof_step_start).count();

                // IFFT transform
                prof_step_start = ProfileClock::now();
                fftwf_execute(_ifft_plan);
                prof_step_end = ProfileClock::now();
                ifft_time += std::chrono::duration<double, std::micro>(prof_step_end - prof_step_start).count();

                // Add Cyclic Prefix (CP)
                prof_step_start = ProfileClock::now();
                #pragma omp simd
                for (size_t j = 0; j < _cfg.ofdm.cp_length; ++j) {
                    buf_ptr[j] = _fft_out[_cfg.ofdm.fft_size - _cfg.ofdm.cp_length + j] * frame_scale;
                }
                
                // Write symbol body
                #pragma omp simd
                for (size_t j = 0; j < _cfg.ofdm.fft_size; ++j) {
                    buf_ptr[_cfg.ofdm.cp_length + j] = _fft_out[j] * frame_scale;
                }
                if (_fixed_tdd_sensing_pilots[i]) {
                    fixed_pilot_waveform = buf_ptr;
                }
                prof_step_end = ProfileClock::now();
                cp_write_time += std::chrono::duration<double, std::micro>(prof_step_end - prof_step_start).count();
            }

            try {
                frame_scale *= static_cast<float>(openisac::power_control::normalize_tx_rms(
                    current_frame, _cfg.power_control.experiment_tx_rms));
            } catch (const std::runtime_error& error) {
                if (!_one_shot()) throw;
                // A clipped frame must not be transmitted or recorded as valid.
                // Shut down via main so the recorder and radio threads are joined.
                LOG_G_ERROR_M(ModProfiling) << "[OneShot TX] frame rejected: " << error.what();
                _frame_pool.release(std::move(current_frame));
                stop_signal.store(true);
                return;
            }
            prof_symbol_gen_total += symbol_gen_time;
            prof_ifft_total += ifft_time;
            prof_cp_write_total += cp_write_time;
            prof_tdd_blanking_total += tdd_blanking_time;

            {
                QueuedTxFrame queued_frame;
                queued_frame.downlink_payloads = std::move(frame_payloads);
                queued_frame.idle_fallback = frame_power_control_plan
                    ? prepared_idle->fallback : _initial_idle_plan->fallback;
                queued_frame.sensing_tx_reference_scale = frame_scale / base_scale;
                queued_frame.announced_plan_ids = announced_plan_ids;
                queued_frame.csi_probes = csi_probes;
                queued_frame.fast_profile_selection = fast_profile;
                // TX circular buffer cushions modulation; backoff when full is OK.
                // (Hard-RT is _tx_proc sample send, which never sleeps on empty.)
                SPSCBackoff queue_backoff;
                bool queued = false;
                if (_offline_recorder.enabled() &&
                    _offline_recorder.config().captures_tx()) {
                    const auto local_capture_index =
                        _cfg.ofdm.pilot_frame_id_enabled
                            ? std::optional<std::uint64_t>{0}
                            : _offline_recorder.reserve(_offline_tx_source_index++);
                    if (local_capture_index.has_value()) {
                        queued_frame.offline_capture = _make_tx_capture(
                            current_frame,
                            data_pool,
                            packet_truth,
                            frame_power_control_plan);
                        queued_frame.offline_capture->identity.local_capture_index =
                            *local_capture_index;
                        queued_frame.offline_capture->digital_scale = frame_scale;
                    }
                }
                if (frame_power_control_plan.has_value()) {
                    queued_frame.power_control_plan = idle_plan;
                    queued_frame.power_control_plan_id =
                        frame_power_control_plan->plan_id;
                    queued_frame.power_control_plan_tag = idle_plan_tag;
                }
                queued_frame.samples = std::move(current_frame);
                queued_frame.symbols = current_symbols;
                queued_frame.ingest_time_ns = frame_ingest_ns;
                queued_frame.encoded_time_ns = frame_encoded_ns;
                queued_frame.mod_done_time_ns = do_latency_profile
                    ? std::chrono::duration_cast<std::chrono::nanoseconds>(
                        std::chrono::high_resolution_clock::now().time_since_epoch()).count()
                    : 0;
                // Include recorder preparation, exclude intentional queue-full waits.
                frame_end = Clock::now();
                double frame_time = std::chrono::duration<double, std::milli>(frame_end - frame_start).count();
                prof_full_frame_total += frame_time * 1000.0;
                ++generated_frames;
                budget_overruns += frame_time > frame_budget_ms;
                worst_processing_ms = std::max(worst_processing_ms, frame_time);
                total_processing_time += frame_time;
                frame_times[frame_count] = frame_time;
                frame_count++;

                if (frame_count >= REPORT_INTERVAL) {
                    double avg_time = total_processing_time / frame_count;
                    double frame_duration = _cfg.samples_per_frame() / _cfg.rf_sampling.sample_rate * 1000.0; // Convert to ms
                    double load = avg_time / frame_duration;
                    auto sorted_times = frame_times;
                    std::sort(sorted_times.begin(), sorted_times.end());
                    const auto misses = std::count_if(frame_times.begin(), frame_times.end(),
                        [frame_duration](double t) { return t > frame_duration; });
                    std::ostringstream oss;
                    oss << std::fixed << std::setprecision(2)
                        << "Average processing time: " << avg_time
                        << " ms, Load: " << load * 100.0 << "%"
                        << ", p99: " << sorted_times[static_cast<size_t>(
                            std::ceil(0.99 * frame_count) - 1)] << " ms, max: " << sorted_times.back()
                        << " ms, Deadline misses: " << misses << "/" << frame_count;
                    LOG_RT_INFO_M(ModProfiling) << oss.str();
                    // Reset statistics
                    total_processing_time = 0.0;
                    frame_count = 0;
                }
                while (_running.load(std::memory_order_relaxed)) {
                    if (_circular_buffer.try_push(std::move(queued_frame))) {
                        queue_backoff.reset();
                        queued = true;
                        break;
                    }
                    queue_backoff.pause();
                }
                if (!queued) {
                    break;
                }
            }
            
            // ============== Profiling report ==============
            prof_frame_count++;
            if (prof_frame_count >= PROF_REPORT_INTERVAL && LOG_MOD_ON(ModProfiling)) {
                const double timed_stages = prof_data_fetch_total + prof_symbol_gen_total +
                    prof_ifft_total + prof_cp_write_total + prof_tdd_blanking_total;
                std::ostringstream oss;
                oss << "\n========== _modulation_proc Profiling (avg per frame, us) ==========\n"
                    << "Data Fetch:           " << prof_data_fetch_total / prof_frame_count << " us\n"
                    << "Symbol Generation:    " << prof_symbol_gen_total / prof_frame_count << " us\n"
                    << "IFFT (all symbols):   " << prof_ifft_total / prof_frame_count << " us\n"
                    << "CP & Write:           " << prof_cp_write_total / prof_frame_count << " us\n"
                    << "TDD blanking:         " << prof_tdd_blanking_total / prof_frame_count << " us\n"
                    << "Other frame work:     " << (prof_full_frame_total - timed_stages) / prof_frame_count << " us\n"
                    << "TOTAL (full frame):   " << prof_full_frame_total / prof_frame_count << " us\n";
                if (do_latency_profile) {
                    const LatencySnapshot latency = _take_latency_snapshot_and_reset();
                    if (latency.count > 0) {
                        const double n = static_cast<double>(latency.count);
                        oss << "\n---------- Latency (avg per valid frame, ms) ----------\n"
                            << "LDPC encode + ingest queue:   " << (latency.ldpc_total_ns / n) * 1e-6 << " ms\n"
                            << "Dequeue + IFFT/CP + mod queue:" << (latency.mod_total_ns / n) * 1e-6 << " ms\n"
                            << "TX circular buffer wait:      " << (latency.tx_wait_total_ns / n) * 1e-6 << " ms\n"
                            << "TOTAL E2E (excl. TX wait):    " << (latency.e2e_total_ns / n) * 1e-6 << " ms\n"
                            << "Latency sample count:         " << latency.count << "\n";
                    } else {
                        oss << "\n---------- Latency (avg per valid frame, ms) ----------\n"
                            << "No packet-backed latency samples in this interval.\n";
                    }
                }
                oss << "===================================================================\n";
                LOG_RT_INFO_M(ModProfiling) << oss.str();
                
                // Reset counters
                prof_data_fetch_total = 0.0;
                prof_symbol_gen_total = 0.0;
                prof_ifft_total = 0.0;
                prof_cp_write_total = 0.0;
                prof_tdd_blanking_total = 0.0;
                prof_full_frame_total = 0.0;
                prof_frame_count = 0;
            }
        }
        LOG_RT_INFO_M(ModProfiling) << "Modulation summary: frames=" << generated_frames
            << ", budget_overruns=" << budget_overruns << ", max_ms=" << worst_processing_ms
            << ", budget_ms=" << frame_budget_ms;
    }

    /**
     * @brief Tx Streamer Thread.
     * 
     * Continuous loop that sends frames from the circular buffer to the USRP.
     * Handles producer starvation with a prepared payload-free sensing frame.
     * Ensures continuous transmission for stable sensing and communication.
     */
    void _tx_proc() {
        async_logger::LoggerThreadModeGuard log_mode_guard(async_logger::LoggerThreadMode::Realtime);
        radio::set_thread_priority(1.0f, true);
        bind_current_thread_from_downlink_hint(_cfg, 0);
        prefault_thread_stack();
        const bool do_latency_profile =
            LOG_MOD_ON(ModProfiling);
        
        radio::TxMetadata md;
        md.start_of_burst = true;
        md.end_of_burst = false;
        const double tick_rate = _tx_dev->master_clock_rate();
        double tx_sample_rate = _cfg.rf_sampling.sample_rate;
        {
            const double actual_tx_rate = _tx_dev->get_tx_rate(_cfg.downlink.tx_channel);
            if (actual_tx_rate > 0.0) {
                tx_sample_rate = actual_tx_rate;
            }
        }
        const double exact_frame_ticks =
            static_cast<double>(_cfg.samples_per_frame()) * tick_rate / tx_sample_rate;
        const long long frame_ticks = std::llround(exact_frame_ticks);
        const double frame_tick_error = std::abs(exact_frame_ticks - static_cast<double>(frame_ticks));
        if (frame_tick_error > 1e-6) {
            LOG_G_WARN_M(Config) << std::fixed << std::setprecision(6)
                         << "[TX] Frame duration quantized to " << frame_ticks
                         << " ticks at tick_rate=" << tick_rate
                         << " Hz using tx_rate=" << tx_sample_rate
                         << " Hz (error=" << frame_tick_error << " ticks)"
                         << std::defaultfloat;
        }
        long long next_frame_ticks = _start_time.to_ticks(tick_rate);
        uint64_t handled_time_error_count = _tx_time_error_count.load(std::memory_order_relaxed);
        bool next_frame_starts_burst = true;
        std::optional<std::uint64_t> last_emitted_power_control_plan_id;
        auto last_idle_fallback = _initial_idle_plan->fallback;
        std::uint64_t fallback_count = 0;
        std::uint64_t last_fast_token = 0;
        bool bbox_restart = false;
        const bool simulated_radio = radio_is_sim(_cfg);

        const auto symbol_ticks = [&](size_t symbols) {
            return std::llround(static_cast<double>(symbols) *
                (_cfg.ofdm.fft_size + _cfg.ofdm.cp_length) * tick_rate / tx_sample_rate);
        };
        const auto wait_for_radio_tick = [&](long long target, bool finish_queued_burst) {
            if (simulated_radio) return _running.load(std::memory_order_relaxed);
            while (finish_queued_burst || _running.load(std::memory_order_relaxed)) {
                const auto remaining = target - _tx_dev->time_now().to_ticks(tick_rate);
                if (remaining <= 0) return true;
                std::this_thread::sleep_for(std::chrono::duration<double>(
                    std::min(static_cast<double>(remaining) / tick_rate, 0.005)));
            }
            return false;
        };
        const auto switch_bbox_before = [&](bool tx, long long deadline) {
            if (simulated_radio) {
                return _bbox_one->set_mode_simulated(tx,
                    [&] { return _tx_dev->time_now().get_real_secs(); },
                    0.002 * _cfg.uplink.bbox_one_switch_timeout_ms);
            }
            const auto settle = std::chrono::milliseconds(_cfg.uplink.bbox_one_settle_ms);
            const auto remaining = deadline - _tx_dev->time_now().to_ticks(tick_rate);
            const auto budget = std::chrono::duration_cast<BBoxLiteBridge::Clock::duration>(
                std::chrono::duration<double>(remaining / tick_rate) - settle);
            if (!_bbox_one->set_mode_with_retry(tx, budget)) return false;
            std::this_thread::sleep_for(settle);
            return _tx_dev->time_now().to_ticks(tick_rate) < deadline;
        };

        if (_tx_dev->supports(radio::Capability::TimedTx) &&
            _tx_dev->supports(radio::Capability::FreeRunningClock)) {
            constexpr double kTxSubmitLeadSec = 0.25;
            while (_running.load(std::memory_order_relaxed)) {
                const radio::TimeSpec next_frame_time =
                    radio::TimeSpec::from_ticks(next_frame_ticks, tick_rate);
                const double wait_s =
                    (next_frame_time - _tx_dev->time_now()).get_real_secs() - kTxSubmitLeadSec;
                if (wait_s <= 0.0) break;
                std::this_thread::sleep_for(std::chrono::duration<double>(std::min(wait_s, 0.05)));
            }
        }

        auto drop_one_queued_frame = [&](bool retry_payloads) -> bool {
            QueuedTxFrame dropped_frame;
            if (!_circular_buffer.try_pop(dropped_frame)) {
                return false;
            }
            if (retry_payloads && !dropped_frame.downlink_payloads.empty()) {
                std::lock_guard<std::mutex> lock(_dl_retry_mutex);
                for (auto& packet : dropped_frame.downlink_payloads)
                    _dl_retry_payloads.push_back(std::move(packet.payload));
            }
            _frame_pool.release(std::move(dropped_frame.samples));
            return true;
        };

        auto restart_tx_burst = [&](const char* reason, bool retry_payloads = false) {
            if (!_tx_dev->supports(radio::Capability::TimedTx) || !_tx_stream ||
                next_frame_ticks <= 0 || frame_ticks <= 0) {
                return;
            }

            radio::TxMetadata eob_md;
            eob_md.start_of_burst = false;
            eob_md.end_of_burst = true;
            eob_md.has_time_spec = false;
            try {
                _tx_stream->send(static_cast<const std::complex<float>*>(nullptr), 0, eob_md, 0.1);
            } catch (const std::exception& e) {
                LOG_RT_WARN_M(Mod) << "[TX] Failed to terminate burst after " << reason
                              << ": " << e.what();
            }

            constexpr double kRestartLeadSec = 1.0;
            const long long restart_lead_ticks = std::max<long long>(
                frame_ticks,
                static_cast<long long>(std::ceil(kRestartLeadSec * tick_rate)));
            const long long now_ticks = _tx_dev->time_now().to_ticks(tick_rate);
            const long long target_ticks = now_ticks + restart_lead_ticks;
            uint64_t frames_to_skip = 0;
            if (next_frame_ticks < target_ticks) {
                const long long late_ticks = target_ticks - next_frame_ticks;
                frames_to_skip = static_cast<uint64_t>((late_ticks + frame_ticks - 1) / frame_ticks);
            }

            size_t dropped_frames = 0;
            for (uint64_t i = 0; i < frames_to_skip; ++i) {
                if (drop_one_queued_frame(retry_payloads)) {
                    ++dropped_frames;
                }
            }

            next_frame_ticks += static_cast<long long>(frames_to_skip) * frame_ticks;
            _next_tx_frame_seq.fetch_add(frames_to_skip, std::memory_order_relaxed);
            _next_frame_start_symbol.fetch_add(
                frames_to_skip * static_cast<uint64_t>(_cfg.ofdm.num_symbols),
                std::memory_order_relaxed);
            handled_time_error_count = _tx_time_error_count.load(std::memory_order_relaxed);
            next_frame_starts_burst = true;

            const radio::TimeSpec restart_time =
                radio::TimeSpec::from_ticks(next_frame_ticks, tick_rate);
            const uint64_t restart_frame_seq =
                _next_tx_frame_seq.load(std::memory_order_relaxed);

            // The TX frame anchor jumped; RX paths anchored to the shared radio
            // clock must re-lock to the new framing instead of waiting for their
            // old frame sequence to naturally catch up to the skipped TX slots.
            if (_uplink_rx) {
                _uplink_rx->request_reacquire(restart_time);
            }
            for (auto& ch : _sensing_channels) {
                ch->request_reacquire(restart_time, restart_frame_seq);
            }
            if (_offline_recorder.enabled() && frames_to_skip != 0) {
                openisac::offline::RecorderEvent event;
                event.event = "tx_frame_skip";
                event.detail =
                    std::string(reason) + ": skipped_slots=" +
                    std::to_string(frames_to_skip) + ", dropped_queued_frames=" +
                    std::to_string(dropped_frames);
                event.air_frame_seq =
                    restart_frame_seq >= frames_to_skip
                        ? restart_frame_seq - frames_to_skip
                        : 0;
                event.host_time_ns = openisac::offline::recorder_host_time_ns();
                _offline_recorder.emit_event(std::move(event));
            }

            LOG_RT_WARN_M(Mod) << std::fixed << std::setprecision(6)
                          << "[TX] " << reason << " restart scheduled at "
                          << restart_time.get_real_secs()
                          << " s, skipped " << frames_to_skip
                          << " frame slots and dropped " << dropped_frames
                          << " queued frames" << std::defaultfloat;
        };

        bool inject_expiry = false;
#ifdef OPENISAC_TIMING_FAULT_INJECTION
        inject_expiry = radio_is_sim(_cfg) && std::getenv("OPENISAC_TEST_EXPIRE_DL_PLAN");
#endif
        while (_running.load(std::memory_order_relaxed)) {
            if (_tx_underflow_restart_requested.exchange(false, std::memory_order_relaxed)) {
                restart_tx_burst("UNDERFLOW");
            }

            if (_tx_time_error_restart_requested.exchange(false, std::memory_order_relaxed)) {
                handled_time_error_count = _tx_time_error_count.load(std::memory_order_relaxed);
                restart_tx_burst("TIME_ERROR");
            }

            const uint64_t observed_time_error_count =
                _tx_time_error_count.load(std::memory_order_relaxed);
            if (observed_time_error_count != handled_time_error_count) {
                handled_time_error_count = observed_time_error_count;
            }

            if (bbox_restart) {
                restart_tx_burst("BBOX_RX_SWITCH", true);
                bbox_restart = false;
            }
            if (_bbox_one) {
                const auto guard_start = next_frame_ticks - symbol_ticks(_duplex_layout.dl_guard);
                if (!wait_for_radio_tick(guard_start, false) || !_running.load(std::memory_order_relaxed)) break;
                const auto submit_deadline = next_frame_ticks - std::llround(tick_rate * 0.001);
                if (!switch_bbox_before(true, submit_deadline)) {
                    LOG_RT_WARN_M(Radio) << "[BS] BBox One TX switch failed or missed the DL guard; suppressing DL";
                    if (!_bbox_one->set_mode_with_retry(false))
                        LOG_RT_WARN_M(Radio) << "[BS] BBox One RX recovery failed after DL suppression";
                    if (simulated_radio) {
                        std::this_thread::sleep_for(std::chrono::milliseconds(100));
                    } else {
                        restart_tx_burst("BBOX_TX_SWITCH", true);
                    }
                    continue;
                }
                if (!_running.load(std::memory_order_relaxed)) break;
            }

            QueuedTxFrame frame_to_send;
            bool has_frame = _circular_buffer.try_pop(frame_to_send);
            const auto queued_id = frame_to_send.power_control_plan_id.value_or(0);
            if (has_frame && queued_id && queued_id != _csi_actual_plan.load(std::memory_order_acquire) &&
                _cfg.uplink.enabled && power_control_optimizer_enabled(_cfg.power_control)) {
                const auto& validity = frame_to_send.idle_fallback;
                const auto frame = _next_tx_frame_seq.load(std::memory_order_relaxed);
                const bool force_expiry = inject_expiry && !frame_to_send.downlink_payloads.empty() &&
                    _csi_actual_plan.load(std::memory_order_acquire) != 0;
                if (force_expiry) inject_expiry = false;
                const char* rejection = nullptr;
                if (queued_id == _csi_rejected_tx_plan.load(std::memory_order_acquire)) rejection = "previously_rejected";
                else if (!validity || !validity->plan || validity->plan->plan_id != queued_id) rejection = "missing_plan_waveform";
                else if (force_expiry || frame > validity->csi_valid_until_frame) rejection = "csi_frame_expiry";
                else if (openisac::power_control::csi_steady_ms() > validity->csi_valid_until_ms) rejection = "csi_time_expiry";
                else if (validity->csi_tx_gain_db != _measurement_tx_gain_x10.load(std::memory_order_relaxed)/10.0)
                    rejection = "tx_gain_mismatch";
                if (rejection) {
                    _csi_rejected_tx_plan.store(queued_id, std::memory_order_release);
                    if (!frame_to_send.downlink_payloads.empty()) {
                        std::lock_guard<std::mutex> lock(_dl_retry_mutex);
                        for (const auto& packet : frame_to_send.downlink_payloads) {
                            _dl_retry_payloads.push_back(packet.payload);
                            _trace_dl_payload("dl_payload_requeued_bs", packet, frame);
                        }
                    }
                    openisac::offline::RecorderEvent event;
                    event.event = "power_control_tx_frame_rejected";
                    event.detail = "plan_id=" + std::to_string(queued_id) + ", reason=" + rejection +
                        ", payloads=" + std::to_string(frame_to_send.downlink_payloads.size());
                    event.air_frame_seq = frame;
                    _offline_recorder.emit_event(std::move(event));
                    _frame_pool.release(std::move(frame_to_send.samples));
                    frame_to_send = QueuedTxFrame{};
                    has_frame = false;
                }
            }
            if (!has_frame) {
                // Never replay a data/announcement frame or select a future
                // plan. Continue the last successfully sent plan with pure idle.
                frame_to_send.idle_fallback = last_idle_fallback;
                frame_to_send.symbols = last_idle_fallback->symbols;
                frame_to_send.power_control_plan = last_idle_fallback->plan;
                if (last_idle_fallback->plan)
                    frame_to_send.power_control_plan_id = last_idle_fallback->plan->plan_id;
                frame_to_send.power_control_plan_tag = last_idle_fallback->plan_tag;
                frame_to_send.sensing_tx_reference_scale = last_idle_fallback->reference_scale;
            }
            const auto& samples_to_send = has_frame
                ? frame_to_send.samples : last_idle_fallback->samples;
            const uint64_t air_frame_seq = _next_tx_frame_seq.load(std::memory_order_relaxed);
            const uint64_t frame_start_symbol = _next_frame_start_symbol.load(std::memory_order_relaxed);
            const bool dl_only_burst = _cfg.sensing.shared_tdd_rx || _bbox_one || _cfg.uplink.shared_tx_rx_bursts;
            md.start_of_burst = dl_only_burst || next_frame_starts_burst;
            md.end_of_burst = false;
            md.has_time_spec = true;
            md.time_spec = radio::TimeSpec::from_ticks(next_frame_ticks, tick_rate);

            {
                // Measure per-stage latency
                if (do_latency_profile && frame_to_send.ingest_time_ns != 0) {
                    const int64_t t4_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
                        std::chrono::high_resolution_clock::now().time_since_epoch()).count();
                    const int64_t t1 = frame_to_send.ingest_time_ns;
                    const int64_t t2 = frame_to_send.encoded_time_ns;
                    const int64_t t3 = frame_to_send.mod_done_time_ns;
                    _latency_accumulator.ldpc_total_ns.fetch_add(t2 - t1, std::memory_order_relaxed);
                    _latency_accumulator.mod_total_ns.fetch_add(t3 - t2, std::memory_order_relaxed);
                    _latency_accumulator.tx_wait_total_ns.fetch_add(t4_ns - t3, std::memory_order_relaxed);
                    _latency_accumulator.e2e_total_ns.fetch_add(t3 - t1, std::memory_order_relaxed);
                    _latency_accumulator.count.fetch_add(1, std::memory_order_relaxed);
                }
                const size_t tx_samples = dl_only_burst
                    ? _symbol_positions[_duplex_layout.ul_start] : samples_to_send.size();
                const size_t sent = _send_frame_chunked(
                    samples_to_send.data(),
                    tx_samples,
                    md,
                    frame_to_send.offline_capture
                        ? &frame_to_send.offline_capture->stream : nullptr);
                const bool complete_send = sent == tx_samples;
                if (dl_only_burst && (complete_send || ((_bbox_one || _cfg.uplink.shared_tx_rx_bursts) && sent > 0))) {
                    radio::TxMetadata end;
                    end.end_of_burst = true;
                    _tx_stream->send(static_cast<const std::complex<float>*>(nullptr), 0, end, 0.1);
                }
                if (_bbox_one) {
                    const auto dl_end = next_frame_ticks + symbol_ticks(_duplex_layout.ul_start);
                    const auto ul_start = dl_end + symbol_ticks(_duplex_layout.ul_guard);
                    wait_for_radio_tick(dl_end, true);
                    if (!switch_bbox_before(false, ul_start)) {
                        LOG_RT_WARN_M(Radio) << "[BS] BBox One RX switch failed or missed the UL guard";
                        bbox_restart = !simulated_radio;
                    }
                }
                if(complete_send) {
                    for (const auto& packet : frame_to_send.downlink_payloads)
                        _trace_dl_payload("dl_payload_transmitted_bs", packet, air_frame_seq);
                    const auto actual=frame_to_send.power_control_plan_id.value_or(0);
                    const auto previous=actual ? _csi_actual_plan.exchange(actual,std::memory_order_acq_rel)
                        : _csi_actual_plan.load(std::memory_order_acquire);
                    if(actual && actual!=previous) {
                        openisac::offline::RecorderEvent event;event.event="power_control_plan_tx_active";
                        event.detail="plan_id="+std::to_string(actual);event.air_frame_seq=air_frame_seq;
                        _offline_recorder.emit_event(std::move(event));
                    }
                    if (const auto& selected = frame_to_send.fast_profile_selection;
                        selected && selected->token != last_fast_token) {
                        openisac::offline::RecorderEvent event;
                        event.event = "fast_dl_profile_transmitted";
                        event.air_frame_seq = air_frame_seq;
                        event.detail = "plan_id=" + std::to_string(actual) +
                            ", token=" + std::to_string(selected->token) +
                            ", source_air_frame=" + std::to_string(selected->source_frame);
                        _offline_recorder.emit_event(std::move(event));
                        last_fast_token = selected->token;
                    }
                    for(const auto& probe:frame_to_send.csi_probes) {
                        openisac::power_control::CsiTxReference reference{probe,air_frame_seq,actual,
                            frame_to_send.sensing_tx_reference_scale,_measurement_tx_gain_x10.load(std::memory_order_relaxed)/10.0,
                            openisac::power_control::csi_steady_ms()};
                        if(!_csi_tx_records.try_push(std::move(reference)))
                            LOG_RT_WARN_HZ_M(Sensing,2) << "[CommunicationCSI] TX reference queue full; feedback will be rejected";
                    }
                }
                if (complete_send && has_frame)
                    last_idle_fallback = frame_to_send.idle_fallback;
                if (complete_send && !has_frame) {
                    ++fallback_count;
                    openisac::offline::RecorderEvent event;
                    event.event = "tx_idle_fallback";
                    event.detail = "occurrences=" + std::to_string(fallback_count) +
                        ", plan_id=" + (frame_to_send.power_control_plan_id
                            ? std::to_string(*frame_to_send.power_control_plan_id) : "none") +
                        ", payload_packets=0";
                    event.air_frame_seq = air_frame_seq;
                    event.host_time_ns = openisac::offline::recorder_host_time_ns();
                    _offline_recorder.emit_event(std::move(event));
                    LOG_RT_WARN_HZ(5) << "TX idle fallback: queue empty, occurrences=" << fallback_count;
                }
                if (complete_send && _phase4_plan_controller) {
                    for (const auto plan_id : frame_to_send.announced_plan_ids) {
                        _phase4_plan_controller->announcement_transmitted(plan_id, air_frame_seq);
                        if (_cfg.power_control.phase4.fast_dynamic_control) {
                            openisac::offline::RecorderEvent event;
                            event.event = "power_control_plan_announcement_tx";
                            event.detail = "plan_id=" + std::to_string(plan_id);
                            event.air_frame_seq = air_frame_seq;
                            _offline_recorder.emit_event(std::move(event));
                        }
                    }
                }
                if (_phase4_plan_controller &&
                    openisac::power_control::uses_only_monostatic_csi(_cfg.power_control.phase3) &&
                    complete_send &&
                    frame_to_send.power_control_plan_id.has_value() &&
                    (!last_emitted_power_control_plan_id.has_value() ||
                     *last_emitted_power_control_plan_id !=
                         *frame_to_send.power_control_plan_id)) {
                    openisac::offline::RecorderEvent event;
                    event.event = "power_control_plan_activated_bs";
                    event.detail =
                        "plan_id=" + std::to_string(
                            *frame_to_send.power_control_plan_id) +
                        ", plan_tag=" + std::to_string(
                            static_cast<unsigned int>(
                                frame_to_send.power_control_plan_tag));
                    event.air_frame_seq = air_frame_seq;
                    event.host_time_ns =
                        openisac::offline::recorder_host_time_ns();
                    _offline_recorder.emit_event(std::move(event));
                    LOG_RT_INFO_M(Sensing) << "[Power_Control_Phase4] TX active plan_id="
                        << *frame_to_send.power_control_plan_id << ", air_frame=" << air_frame_seq;
                    last_emitted_power_control_plan_id =
                        frame_to_send.power_control_plan_id;
                }
                if (!complete_send) {
                    // In sim mode a short send after the hub stops is a clean shutdown,
                    // not a radio underflow — skip the underflow restart to avoid
                    // spurious log noise and frame-seq skips during teardown.
                    const bool backend_shutting_down =
                        !_running.load(std::memory_order_relaxed) || !_tx_dev->running();
                    if (!backend_shutting_down) {
                        _tx_underflow_restart_requested.store(true, std::memory_order_relaxed);
                        LOG_RT_WARN_M(Mod) << "TX Underflow: "
                                      << (tx_samples - sent) << " samples";
                    }
                    if (_offline_recorder.enabled()) {
                        openisac::offline::RecorderEvent event;
                        event.event = backend_shutting_down
                            ? "tx_cancelled_at_shutdown" : "tx_partial_send";
                        event.detail =
                            "sent_samples=" + std::to_string(sent) +
                            ", expected_samples=" +
                            std::to_string(tx_samples);
                        event.air_frame_seq = air_frame_seq;
                        event.host_time_ns =
                            openisac::offline::recorder_host_time_ns();
                        _offline_recorder.emit_event(std::move(event));
                    }
                } else if (frame_to_send.symbols) {
                    if (!_sensing_startup_epochs_ready) {
                        _sensing_startup_epochs_ready = std::all_of(
                            _sensing_channels.begin(),
                            _sensing_channels.end(),
                            [](const auto& channel) {
                                return channel->startup_rx_epoch_observed();
                            });
                        if (_sensing_startup_epochs_ready && !_sensing_channels.empty()) {
                            LOG_RT_INFO_M(SensingAggregate)
                                << "[Sensing Aggregate] all RX startup epochs observed; "
                                << "enabling common TX epoch selection at frame_seq="
                                << air_frame_seq;
                        }
                    }
                    if (_sensing_startup_epochs_ready) {
                        for (auto& ch : _sensing_channels) {
                            ch->enqueue_tx_symbols(
                                frame_to_send.symbols,
                                frame_start_symbol,
                                air_frame_seq,
                                frame_to_send.power_control_plan,
                                frame_to_send.sensing_tx_reference_scale);
                        }
                    }
                }
                // Pilot acquisition can run until Ctrl-C. A prepared frame is
                // not an emitted frame: reserve its recorder index only here,
                // after send, so abandoned modulation-queue entries are not
                // incorrectly reported as lost measurements on clean shutdown.
                if (frame_to_send.offline_capture && _cfg.ofdm.pilot_frame_id_enabled) {
                    const auto index = _offline_recorder.reserve(_offline_tx_source_index++);
                    if (index) frame_to_send.offline_capture->identity.local_capture_index = *index;
                    else frame_to_send.offline_capture.reset();
                }
                if (frame_to_send.offline_capture) {
                    auto& capture = *frame_to_send.offline_capture;
                    capture.identity.air_frame_seq = air_frame_seq;
                    capture.identity.frame_start_symbol_index =
                        frame_start_symbol;
                    capture.identity.radio_time_ns =
                        time_spec_to_ns(md.time_spec);
                    capture.identity.first_sample_index =
                        static_cast<std::int64_t>(std::llround(
                            md.time_spec.get_real_secs() *
                            tx_sample_rate));
                    capture.identity.generation = 0;
                    capture.identity.host_time_ns =
                        openisac::offline::recorder_host_time_ns();
                    capture.stream.source_stream_index = air_frame_seq;
                    capture.tx_send_complete = complete_send;
                    const auto& recorder_config = _offline_recorder.config();
                    const auto symbols = recorder_config.wants_grid() ? frame_to_send.symbols : nullptr;
                    std::shared_ptr<const AlignedVector> samples;
                    if (recorder_config.wants_raw_iq()) {
                        samples = std::shared_ptr<AlignedVector>(
                            new AlignedVector(std::move(frame_to_send.samples)),
                            [this](AlignedVector* buffer) {
                                _frame_pool.release(std::move(*buffer));
                                delete buffer;
                            });
                    }
                    if (symbols || samples) {
                        capture.prepare_artifacts = [symbols, samples](openisac::offline::CaptureArtifacts& data) {
                            if (samples) {
                                data.raw_iq.assign(samples->begin(), samples->end());
                            }
                            if (symbols) {
                                size_t grid_size = 0;
                                for (const auto& row : *symbols) grid_size += row.size();
                                data.tx_symbol_grid.reserve(grid_size);
                                for (const auto& row : *symbols) {
                                    data.tx_symbol_grid.insert(data.tx_symbol_grid.end(), row.begin(), row.end());
                                }
                            }
                        };
                    }
                    _offline_recorder.submit(std::move(capture));
                }
                // Return frame to pool for reuse (instead of destroying)
                if (has_frame && !frame_to_send.samples.empty()) {
                    _frame_pool.release(std::move(frame_to_send.samples));
                }
                if (!complete_send && (!_running.load(std::memory_order_relaxed) || !_tx_dev->running()))
                    break;
            }
            _next_tx_frame_seq.fetch_add(1, std::memory_order_relaxed);
            _next_frame_start_symbol.fetch_add(
                static_cast<uint64_t>(_cfg.ofdm.num_symbols),
                std::memory_order_relaxed);
            next_frame_ticks += frame_ticks;
            next_frame_starts_burst = false;
        }
        
        LOG_RT_INFO_M(ModProfiling) << "TX continuity summary: idle_fallback_frames=" << fallback_count;
        md.end_of_burst = true;
        _tx_stream->send(static_cast<const std::complex<float>*>(nullptr), 0, md, 0.1);
        if (_bbox_one && !_bbox_one->set_mode_with_retry(false))
            LOG_RT_WARN_M(Radio) << "[BS] BBox One did not confirm RX at shutdown";
    }

};

// --- Global Signal Handling ---
void signal_handler(int) { stop_signal.store(true); }

int UHD_SAFE_MAIN(int argc, char *[]) {
    const std::string default_config_file = "BS.yaml";
    Config cfg = make_default_bs_config();

    if (argc > 1) {
        std::cerr << "CLI parameters are no longer supported. Please configure BS via "
                  << default_config_file << ".\n";
        return 1;
    }

    if (!path_exists(default_config_file)) {
        std::cerr << "Config file '" << default_config_file
                      << "' not found. Copy a sample file from the repository config directory, "
                      << "such as 'BS_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml', to '" << default_config_file
                      << "' and edit it before starting BS.\n";
        return 1;
    }

    if (!initialize_cpu_affinity_from_yaml(default_config_file, true)) return 1;
    async_logger::AsyncLoggerGuard async_logger_guard;
    std::signal(SIGINT, &signal_handler);
    radio::set_thread_priority();
#if defined(__linux__)
    if (mlockall(MCL_CURRENT | MCL_FUTURE) == 0) {
        LOG_G_INFO_M(Config) << "Locked current and future process memory with mlockall().";
    } else {
        LOG_G_WARN_M(Config) << "mlockall() failed: " << std::strerror(errno);
    }
#endif
    if (!load_bs_config_from_yaml(cfg, default_config_file)) {
        return 1;
    }
    apply_logging_config(cfg.logging);

    LOG_G_INFO_M(Sensing) << "Loaded config from: " << default_config_file;
    normalize_bs_sensing_channels(cfg);

    // Load FFTW wisdom
    FFTWManager::import_wisdom();

    // Create and start engine
    BSEngine isac_engine(cfg);
    isac_engine.start();
    // Create UHD/background threads with the application mask, then pin main
    // only in manual mode. Nested workers restore their own masks explicitly.
    bind_current_thread_to_main_core(cfg);

    // Main loop
    while (!stop_signal.load()) {
        std::this_thread::sleep_for(std::chrono::milliseconds(100));
    }

    // Stop processing
    isac_engine.stop();
    
    // Save FFTW wisdom
    FFTWManager::export_wisdom();
    LOG_G_INFO_M(Sensing) << "\nTransmission and sensing stopped.\n";
    return 0;
}
