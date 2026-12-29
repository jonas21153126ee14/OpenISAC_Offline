#ifndef UPLINK_TX_ENGINE_HPP
#define UPLINK_TX_ENGINE_HPP

// UplinkTxEngine — focused uplink (UE->BS) OFDM transmit engine.
//
// This is the matched TX half of the duplex uplink. It builds a self-contained
// compact OFDM frame (ZC sync at symbol 0, comb pilots, LDPC/QPSK payload) using
// the uplink config derived by make_uplink_config(), then places that frame at
// the uplink symbol window of the downlink frame period and streams it. With
// BBox Lite or native shared-port TDD enabled, it sends only the timed UL window as a separate burst. The UE
// can gate the whole uplink waveform to zero until downlink synchronization is locked.
//
// It deliberately reuses only the pure DSP primitives from OFDMCore.hpp
// (QPSKModulator, generate_zc_freq, LdpcPacketFraming, Scrambler,
// BitBlockInterleaver) + LDPCCodec — no sensing / AGC / OCXO / control coupling.
// The uplink runs no active clock/timing loop: it rides the shared radio clock,
// with alignment provided passively by the host (timing advance / frame shift).
//
// Payload source: a UDP input socket (mirrors the BS udp_input_* path).

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstring>
#include <deque>
#include <limits>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <thread>
#include <vector>

#include <arpa/inet.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <unistd.h>

#include <fftw3.h>
#include "RadioBackend.hpp"
#include "BBoxLiteBridge.hpp"

#include "Common.hpp"
#include "OFDMCore.hpp"
#include "LDPCCodec.hpp"
#include "offline/RecorderManager.hpp"

class UplinkTxEngine {
private:
    struct EncodedPacketGroundTruth {
        std::uint16_t packet_sequence = 0;
        std::uint8_t flags = 0;
        std::vector<std::uint8_t> payload;
        std::vector<std::uint8_t> information_bits;
        std::vector<std::uint8_t> coded_bits;
        std::size_t qpsk_count = 0;
    };

    struct QueuedUplinkPacket {
        AlignedIntVector qpsk_indices;
        std::unique_ptr<EncodedPacketGroundTruth> ground_truth;
        std::uint8_t flags = LdpcPacketFraming::kFlags;
        bool csi_feedback = false;
    };

    struct QueuedUplinkPeriod {
        AlignedVector samples;
        std::unique_ptr<openisac::offline::CaptureRecord> offline_capture;
        bool contains_power_control_ack = false;
        bool contains_csi_feedback = false;
    };

public:
    explicit UplinkTxEngine(const Config& link_cfg)
        : _link_cfg(link_cfg),
          _cfg(make_uplink_config(link_cfg)),
          _duplex(build_duplex_frame_layout(link_cfg)),
          _layout(build_data_resource_grid_layout(_cfg)),
          _fft_in(_cfg.ofdm.fft_size),
          _fft_out(_cfg.ofdm.fft_size),
          _period_samples(link_cfg.samples_per_frame()),
          _window_offset(_duplex.ul_sample_offset(link_cfg)),
          _window_samples(_duplex.ul_sample_count(link_cfg)) {
        if (_cfg.ofdm.num_symbols < 2) {
            throw std::runtime_error("UplinkTxEngine: uplink needs >= 2 OFDM symbols (1 sync + data).");
        }
        if (_window_samples != _cfg.samples_per_frame()) {
            throw std::runtime_error("UplinkTxEngine: uplink window samples != uplink frame samples.");
        }
        _zc_seq = generate_zc_freq(_cfg, _cfg.ofdm.zc_root);
        _bit_interleaver = std::make_unique<BitBlockInterleaver>(_ldpc.get_N(), 21);
        // Downlink ARQ uses the uplink only as an ACK feedback carrier. Uplink
        // user-data ARQ will get its own config namespace when added.
        _arq_feedback_enabled = link_cfg.network_output.arq_enabled;
        _arq_enabled = link_cfg.uplink_arq.arq_enabled;
        if (_arq_enabled) {
            _ul_arq_tx.configure(link_cfg.uplink_arq);
            _ul_arq_tx.set_direction(1); // uplink direction
        }
        _build_symbol_templates();
        _ifft_plan = fftwf_plan_dft_1d(
            static_cast<int>(_cfg.ofdm.fft_size),
            reinterpret_cast<fftwf_complex*>(_fft_in.data()),
            reinterpret_cast<fftwf_complex*>(_fft_out.data()),
            FFTW_BACKWARD, FFTW_MEASURE);
        // Deeper queue than the historical depth-2 design: absorb modulation
        // jitter so the TX thread can keep the USRP continuously fed (mirrors
        // BS _circular_buffer prefill philosophy).
        _period_queue.reset((link_cfg.power_control.fast_dl_profiles ||
                             link_cfg.power_control.phase4.fast_dynamic_control) ? 1 : kPeriodQueueDepth, [this]() {
            QueuedUplinkPeriod frame;
            frame.samples.resize(_period_samples);
            return frame;
        });
        _timing_pad_buffer.assign(_period_samples, std::complex<float>(0.0f, 0.0f));
        _blank_period_frame.assign(_period_samples, std::complex<float>(0.0f, 0.0f));
    }

    ~UplinkTxEngine() {
        stop();
        if (_ifft_plan) {
            fftwf_destroy_plan(_ifft_plan);
            _ifft_plan = nullptr;
        }
    }

    UplinkTxEngine(const UplinkTxEngine&) = delete;
    UplinkTxEngine& operator=(const UplinkTxEngine&) = delete;

    void set_tx_stream(radio::ITxStreamPtr stream) { _tx_stream = std::move(stream); }
    void set_burst_clock(radio::IDevicePtr dev) { _burst_radio = std::move(dev); }
    void set_bbox_bridge(radio::IDevicePtr radio_device,
                         std::shared_ptr<BBoxLiteBridge> bridge) {
        _burst_radio = std::move(radio_device);
        _bbox_bridge = std::move(bridge);
    }
    radio::ITxStreamPtr tx_stream() const { return _tx_stream; }
    void set_offline_recorder(openisac::offline::RecorderManager* recorder) noexcept {
        _offline_recorder = recorder;
    }

    // Enable timed (real-USRP) transmission scheduled on the radio clock. When
    // not enabled (sim), frames are streamed back-to-back, paced by the shm ring.
    void set_timed_tx(radio::TimeSpec start_time, double tick_rate, double tx_sample_rate) {
        if ((_bbox_bridge || _link_cfg.uplink.shared_tx_rx_bursts) && tick_rate <= 0.0) {
            throw std::runtime_error("Timed UL bursts require a positive radio tick rate.");
        }
        std::lock_guard<std::mutex> lock(_timing_mutex);
        _start_time = start_time;
        _tick_rate = tick_rate;
        _tx_sample_rate = tx_sample_rate > 0.0 ? tx_sample_rate : _link_cfg.rf_sampling.sample_rate;
        _use_timed_tx = (tick_rate > 0.0);
        _scheduled_restart_epoch.store(0, std::memory_order_relaxed);
        _restart_requested.store(false, std::memory_order_release);
    }

    void reschedule_timed_tx(radio::TimeSpec start_time, uint64_t restart_epoch = 0) {
        {
            std::lock_guard<std::mutex> lock(_timing_mutex);
            _start_time = start_time;
        }
        _scheduled_restart_epoch.store(restart_epoch, std::memory_order_release);
        _restart_requested.store(true, std::memory_order_release);
    }

    void request_restart() {
        _restart_requested.store(true, std::memory_order_release);
    }

    bool wait_for_restart_submitted(
        uint64_t restart_epoch,
        std::chrono::milliseconds timeout = std::chrono::milliseconds(750)) const
    {
        if (restart_epoch == 0) {
            return true;
        }
        const auto deadline = std::chrono::steady_clock::now() + timeout;
        while (_running.load(std::memory_order_relaxed) &&
               std::chrono::steady_clock::now() < deadline) {
            if (_submitted_restart_epoch.load(std::memory_order_acquire) >= restart_epoch) {
                return true;
            }
            std::this_thread::sleep_for(std::chrono::microseconds(100));
        }
        return _submitted_restart_epoch.load(std::memory_order_acquire) >= restart_epoch;
    }

    // Runtime-adjustable Timing Advance (samples). Pulls the uplink TX window
    // earlier on the shared clock so it lands aligned at the BS.
    std::atomic<int32_t>& timing_advance() { return _timing_advance; }
    // Relative shift tracking the UE RX alignment (Phase 5).
    std::atomic<int32_t>& rx_alignment_shift() { return _rx_alignment_shift; }
    std::atomic<uint64_t>& tx_error_count() { return _tx_error_count; }

    void store_rx_alignment_shift(
        int32_t shift_samples,
        uint64_t alignment_id,
        uint64_t restart_epoch)
    {
        _rx_alignment_update_id.store(alignment_id, std::memory_order_relaxed);
        _rx_alignment_restart_epoch.store(restart_epoch, std::memory_order_relaxed);
        _rx_alignment_shift.store(shift_samples, std::memory_order_release);
    }

    void reset_rx_alignment_shift(uint64_t restart_epoch = 0) {
        store_rx_alignment_shift(0, 0, restart_epoch);
    }

    bool set_waveform_enabled(bool enabled) {
        return _waveform_enabled.exchange(enabled, std::memory_order_acq_rel) != enabled;
    }
    bool waveform_enabled() const {
        return _waveform_enabled.load(std::memory_order_acquire);
    }

    const Config& uplink_config() const { return _cfg; }

    // ARQ: access the uplink TX ARQ window for ACK processing from the DL RX side.
    ArqTxWindow& arq_tx_window() { return _ul_arq_tx; }
    bool arq_enabled() const { return _arq_enabled; }
    bool arq_feedback_enabled() const { return _arq_feedback_enabled; }
    uint64_t arq_feedback_injected_count() const {
        return _arq_feedback_injected.load(std::memory_order_relaxed);
    }
    uint64_t arq_feedback_dropped_disabled_count() const {
        return _arq_feedback_dropped_disabled.load(std::memory_order_relaxed);
    }
    uint64_t arq_feedback_drained_count() const {
        return _arq_feedback_drained.load(std::memory_order_relaxed);
    }
    size_t arq_feedback_pending_count() const {
        std::lock_guard<std::mutex> lock(_arq_feedback_mutex);
        return _arq_pending_feedback.size();
    }

    // ARQ: inject a feedback packet for transmission. Called from the downlink
    // decode thread, so we must NOT touch the SPSC _packet_buffer here (the
    // uplink encode thread is its sole producer). Instead queue the feedback
    // payload and let _ldpc_encode_proc drain it, mirroring the BS-side pattern.
    bool inject_arq_feedback(const ArqFeedback& feedback) {
        if (!_arq_feedback_enabled) {
            const uint64_t dropped =
                _arq_feedback_dropped_disabled.fetch_add(1, std::memory_order_relaxed) + 1;
            if (dropped <= 20 || (dropped % 100) == 0) {
                LOG_G_WARN_M(ArqUl) << "[UL-TX ARQ] feedback disabled; dropping ACK"
                             << ": dropped=" << dropped;
            }
            return false;
        }
        std::vector<uint8_t> fb_payload;
        feedback.pack(fb_payload);
        std::lock_guard<std::mutex> lock(_arq_feedback_mutex);
        _arq_pending_feedback.push_back(std::move(fb_payload));
        _arq_feedback_injected.fetch_add(1, std::memory_order_relaxed);
        return true;
    }

    bool inject_control_payload(
        std::vector<std::uint8_t> payload,
        std::uint8_t flags,
        bool* coalesced = nullptr)
    {
        if (coalesced != nullptr) *coalesced = false;
        if (!LdpcPacketFraming::flags_are_known(flags) ||
            LdpcPacketFraming::is_user_payload_flags(flags) ||
            payload.empty()) {
            return false;
        }
        std::lock_guard<std::mutex> lock(_control_payload_mutex);
        if (openisac::power_control::is_csi_feedback(payload.data(), payload.size())) {
            for (auto& pending : _pending_control_payloads) {
                if (openisac::power_control::is_csi_feedback(pending.bytes.data(), pending.bytes.size())) {
                    pending = PendingControlPayload{std::move(payload), flags};
                    if (coalesced) *coalesced = true;
                    return true;
                }
            }
        }
        const auto duplicate = std::find_if(
            _pending_control_payloads.begin(),
            _pending_control_payloads.end(),
            [&](const PendingControlPayload& pending) {
                return pending.flags == flags && pending.bytes == payload;
            });
        if (duplicate != _pending_control_payloads.end()) {
            if (coalesced != nullptr) *coalesced = true;
            return true;
        }
        if (_pending_control_payloads.size() >=
            kMaximumPendingControlPayloads) {
            return false;
        }
        _pending_control_payloads.push_back(
            PendingControlPayload{std::move(payload), flags});
        return true;
    }

    void start() {
        if (!_tx_stream) {
            throw std::runtime_error("UplinkTxEngine::start without a TX stream.");
        }
        _waveform_enabled.store(false, std::memory_order_release);
        _running.store(true);
        _tx_running.store(true);
        // Prefill the entire period queue before TX starts so the first timed
        // bursts are not starved while modulation warms up.
        const size_t prefilled = _prefill_period_queue();
        LOG_G_INFO_M(UlTx) << "[UL-TX] period queue prefilled "
                           << prefilled << "/" << _period_queue.capacity()
                           << " frames before stream start";
        if (prefilled < _period_queue.capacity()) {
            LOG_G_WARN_M(UlTx) << "[UL-TX] period queue not fully prefilled; "
                               << "TX may inject blank periods until modulation catches up";
        }
        _ldpc_encode_thread = std::thread(&UplinkTxEngine::_ldpc_encode_proc, this);
        _udp_recv_thread = std::thread(&UplinkTxEngine::_udp_recv_proc, this);
        _mod_thread = std::thread(&UplinkTxEngine::_mod_proc, this);
        _tx_thread = std::thread(&UplinkTxEngine::_tx_proc, this);
    }

    void stop() {
        _running.store(false);
        const int udp_sock = _udp_sock.load(std::memory_order_acquire);
        if (udp_sock >= 0) {
            ::shutdown(udp_sock, SHUT_RDWR);
        }
        if (_udp_recv_thread.joinable()) _udp_recv_thread.join();
        if (_ldpc_encode_thread.joinable()) _ldpc_encode_thread.join();
        if (_mod_thread.joinable()) _mod_thread.join();
        const auto drain_deadline =
            std::chrono::steady_clock::now() + std::chrono::seconds(2);
        while (_tx_thread.joinable() && _period_queue.size() != 0U &&
               std::chrono::steady_clock::now() < drain_deadline) {
            std::this_thread::sleep_for(std::chrono::milliseconds(1));
        }
        _tx_running.store(false, std::memory_order_release);
        if (_tx_thread.joinable()) _tx_thread.join();
        if (_bbox_bridge && !_bbox_bridge->set_mode_with_retry(false)) {
            LOG_G_WARN_M(UlTx) << "[UL-TX] failed to restore BBox Lite RX on stop";
        }
        _waveform_enabled.store(false, std::memory_order_release);

        {
            std::lock_guard<std::mutex> lock(_arq_feedback_mutex);
            _arq_pending_feedback.clear();
        }
        {
            std::lock_guard<std::mutex> lock(_control_payload_mutex);
            _pending_control_payloads.clear();
        }
        _raw_udp_buffer.clear();
        _control_packet_buffer.clear();
        _packet_buffer.clear();
        _period_queue.clear();
    }

private:
    // ---- One-time setup: build per-symbol frequency templates + payload map ----
    static int _template_payload_qpsk(size_t payload_rank) {
        return static_cast<int>(
            splitmix32(0x554C544Du ^ static_cast<uint32_t>(payload_rank)) & 0x3u);
    }

    void _build_symbol_templates() {
        _symbol_templates.assign(_cfg.ofdm.num_symbols, AlignedVector(_cfg.ofdm.fft_size, {0.0f, 0.0f}));
        _payload_subcarrier_indices_flat.clear();
        _payload_subcarrier_indices_flat.reserve(_layout.payload_re_count);

        size_t data_symbol_idx = 0;
        for (size_t sym = 0; sym < _cfg.ofdm.num_symbols; ++sym) {
            AlignedVector& tmpl = _symbol_templates[sym];
            if (is_zc_sync_symbol(_cfg, sym)) {
                std::memcpy(tmpl.data(), _zc_seq.data(), _cfg.ofdm.fft_size * sizeof(std::complex<float>));
                continue;
            }
            const size_t base = _layout.non_pilot_offsets[data_symbol_idx];
            for (size_t di = 0; di < _layout.num_non_pilot_subcarriers; ++di) {
                const size_t k = static_cast<size_t>(_layout.non_pilot_subcarrier_indices[di]);
                const int payload_rank = _layout.payload_rank[base + di];
                if (payload_rank >= 0) {
                    // Payload RE: prefilled like downlink, then overwritten by
                    // per-frame UDP payload symbols where available.
                    _payload_subcarrier_indices_flat.push_back(static_cast<int>(k));
                    if (_link_cfg.uplink.idle_waveform == kUplinkIdleWaveformRandomQpsk) {
                        tmpl[k] = _qpsk_from_int(_template_payload_qpsk(static_cast<size_t>(payload_rank)));
                    }
                } else {
                    // deterministic unit-magnitude filler (RX ignores these REs).
                    tmpl[k] = _zc_seq[k];
                }
            }
            for (const size_t k : _cfg.ofdm.pilot_positions) {
                if (k < _cfg.ofdm.fft_size) tmpl[k] = _zc_seq[k];
            }
            ++data_symbol_idx;
        }
        if (_payload_subcarrier_indices_flat.size() != _layout.payload_re_count) {
            throw std::runtime_error("UplinkTxEngine: payload RE flatten mismatch.");
        }

        _offline_tx_resource_type.assign(
            _cfg.ofdm.num_symbols * _cfg.ofdm.fft_size,
            static_cast<std::uint8_t>(0));
        for (size_t sym = 0; sym < _cfg.ofdm.num_symbols; ++sym) {
            auto* resource =
                _offline_tx_resource_type.data() + sym * _cfg.ofdm.fft_size;
            if (is_zc_sync_symbol(_cfg, sym)) {
                std::fill_n(resource, _cfg.ofdm.fft_size, static_cast<std::uint8_t>(3));
                for (size_t k = 0; k < _cfg.ofdm.fft_size; ++k)
                    if (!ofdm_subcarrier_active(_cfg.ofdm, k)) resource[k] = 0;
                continue;
            }
            const int data_symbol = _layout.actual_symbol_to_data_symbol[sym];
            if (data_symbol < 0) continue;
            const size_t base =
                _layout.non_pilot_offsets[static_cast<size_t>(data_symbol)];
            for (size_t k = 0; k < _cfg.ofdm.fft_size; ++k) {
                if (_layout.pilot_mask[k] != 0) {
                    resource[k] = 2;
                    continue;
                }
                const int non_pilot =
                    _layout.subcarrier_to_non_pilot_index[k];
                if (non_pilot >= 0 &&
                    _layout.payload_mask[
                        base + static_cast<size_t>(non_pilot)] != 0) {
                    resource[k] = 1;
                }
            }
        }
    }

    static std::complex<float> _qpsk_from_int(int sym) {
        const int idx = (sym & 3) * 2;
        return std::complex<float>(QPSKModulator::QPSK_TABLE_FLAT[idx],
                                   QPSKModulator::QPSK_TABLE_FLAT[idx + 1]);
    }

    void _append_idle_symbols(AlignedIntVector& data_pool) {
        if (_layout.payload_re_count < LdpcPacketFraming::kControlSymbols) {
            return;
        }
        const uint32_t idle_seq = _idle_seq.fetch_add(1, std::memory_order_relaxed);
        const LdpcMiniHeader hdr{
            LdpcPacketFraming::kVersion,
            LdpcPacketFraming::kFlags,
            0,
            0,
            static_cast<uint16_t>(idle_seq & 0xFFFFu),
        };
        data_pool.resize(LdpcPacketFraming::kControlSymbols);
        LdpcPacketFraming::write_control_qpsk(hdr, data_pool.data());

        if (_link_cfg.uplink.idle_waveform != kUplinkIdleWaveformRandomQpsk) {
            return;
        }
        data_pool.reserve(_layout.payload_re_count);
        while (data_pool.size() < _layout.payload_re_count) {
            const uint32_t rnd = splitmix32(0x554C4944u ^ idle_seq ^ static_cast<uint32_t>(data_pool.size()));
            data_pool.push_back(static_cast<int>(rnd & 0x3u));
        }
    }

    // ---- LDPC encode: raw UDP packet queue -> encoded packet queue ----
    void _ldpc_encode_proc() {
        bind_current_thread_from_uplink_hint(_link_cfg, 0);
        std::vector<uint16_t> retransmit_seqs;
        std::deque<std::vector<uint8_t>> pending_fb;
        while (_running.load(std::memory_order_relaxed)) {
            std::deque<PendingControlPayload> pending_control;
            {
                std::lock_guard<std::mutex> lock(_control_payload_mutex);
                pending_control.swap(_pending_control_payloads);
            }
            for (auto& control : pending_control) {
                const bool encoded = _encode_and_enqueue_payload(
                    control.bytes.data(),
                    control.bytes.size(),
                    false,
                    false,
                    control.flags);
                if (_offline_recorder != nullptr &&
                    _offline_recorder->enabled() &&
                    LdpcPacketFraming::is_power_control_update_flags(
                        control.flags)) {
                    openisac::offline::RecorderEvent event;
                    const bool csi = openisac::power_control::is_csi_feedback(control.bytes.data(), control.bytes.size());
                    event.event = csi
                        ? (encoded ? "communication_csi_feedback_encoded_ue" : "communication_csi_feedback_encode_failed_ue")
                        : (encoded ? "power_control_plan_ack_encoded_ue" : "power_control_plan_ack_encode_failed_ue");
                    event.detail =
                        "payload_bytes=" +
                        std::to_string(control.bytes.size());
                    event.host_time_ns =
                        openisac::offline::recorder_host_time_ns();
                    _offline_recorder->emit_event(std::move(event));
                }
            }
            // ARQ: drain pending feedback (queued by the DL decode thread) and
            // encode it here on the single producer thread. Highest priority.
            if (_arq_feedback_enabled) {
                {
                    std::lock_guard<std::mutex> lock(_arq_feedback_mutex);
                    pending_fb.swap(_arq_pending_feedback);
                }
                for (auto& fb : pending_fb) {
                    if (_encode_and_enqueue_payload(fb.data(), fb.size(), false, true)) {
                        _arq_feedback_drained.fetch_add(1, std::memory_order_relaxed);
                    }
                }
                pending_fb.clear();
            }

            // ARQ: check for retransmissions first (priority over new data)
            if (_arq_enabled) {
                const int64_t now = arq_now_ms();
                const size_t abandoned = _ul_arq_tx.drop_abandoned(now);
                if (abandoned > 0) {
                    LOG_G_WARN_M(ArqUl) << "[UL-TX ARQ] max retries exceeded; dropping "
                                 << abandoned << " unacknowledged packets";
                }
                _ul_arq_tx.get_retransmit(retransmit_seqs, now);
                for (uint16_t seq : retransmit_seqs) {
                    ArqTxEntry entry;
                    if (!_ul_arq_tx.get_entry_copy(seq, entry)) {
                        continue;
                    }
                    if (!entry.encoded_qpsk.empty()) {
                        // Cheap retransmit: push pre-encoded QPSK directly
                        QueuedUplinkPacket retrans;
                        retrans.qpsk_indices.assign(
                            entry.encoded_qpsk.begin(), entry.encoded_qpsk.end());
                        retrans.ground_truth = _make_packet_ground_truth(
                            entry.raw_payload.data(),
                            entry.raw_payload.size(),
                            retrans.qpsk_indices,
                            seq,
                            LdpcPacketFraming::kFlags,
                            nullptr);
                        SPSCBackoff bo;
                        bool enqueued = false;
                        while (_running.load(std::memory_order_relaxed)) {
                            if (_packet_buffer.try_push(std::move(retrans))) {
                                enqueued = true;
                                break;
                            }
                            bo.pause();
                        }
                        if (!enqueued) {
                            break;
                        }
                        _ul_arq_tx.mark_transmitted(seq, now);
                    } else {
                        // Re-encode from raw payload
                        if (!_encode_and_enqueue_payload(
                                entry.raw_payload.data(), entry.raw_payload.size(), false)) {
                            LOG_G_WARN_M(ArqUl) << "[UL-TX ARQ] retransmission was not queued"
                                         << ": seq=" << seq;
                            break;
                        }
                        _ul_arq_tx.mark_transmitted(seq, now);
                    }
                }
            }

            RawUdpPacket* pkt = nullptr;
            // Only read new data if no pending retransmissions (backpressure)
            if (!_arq_enabled || !_ul_arq_tx.has_retransmit_pending(arq_now_ms())) {
                pkt = _raw_udp_buffer.consumer_slot();
            }
            if (!_running.load(std::memory_order_relaxed)) break;
            if (pkt == nullptr) {
                // Return to the outer loop instead of waiting here. Control
                // payloads (notably the Phase4 ACK) are injected by the DL
                // decode thread and must be drained even when no ordinary
                // uplink UDP traffic exists during CSI warm-up.
                std::this_thread::sleep_for(std::chrono::microseconds(200));
                continue;
            }
            // ARQ: check window room before encoding new data
            if (_arq_enabled && !_ul_arq_tx.has_room()) {
                // Window full, drop new packet with backpressure
                static std::atomic<uint64_t> arq_drop_count{0};
                const uint64_t dc = arq_drop_count.fetch_add(1, std::memory_order_relaxed) + 1;
                if (dc <= 20 || (dc % 100) == 0) {
                    LOG_G_WARN_M(ArqUl) << "[UL-TX ARQ] TX window full, dropping new packet: dropped=" << dc;
                }
                _raw_udp_buffer.consumer_pop();
                continue;
            }
            _encode_and_enqueue_payload(pkt->bytes.data(), pkt->bytes.size());
            _raw_udp_buffer.consumer_pop();
        }
    }

    void _udp_recv_proc() {
        bind_current_thread_from_uplink_hint(_link_cfg, 3);
        const int sock = ::socket(AF_INET, SOCK_DGRAM, 0);
        if (sock < 0) {
            LOG_G_ERROR_M(UlTx) << "[UL-TX] UDP socket create failed";
            return;
        }
        _udp_sock.store(sock, std::memory_order_release);

        auto close_sock = [&]() {
            int expected = sock;
            if (_udp_sock.compare_exchange_strong(expected, -1, std::memory_order_acq_rel)) {
                ::close(sock);
            }
        };

        int enable = 1;
        ::setsockopt(sock, SOL_SOCKET, SO_REUSEADDR, &enable, sizeof(enable));
        constexpr int rcvbuf_size = 4 * 1024 * 1024;
        ::setsockopt(sock, SOL_SOCKET, SO_RCVBUF, &rcvbuf_size, sizeof(rcvbuf_size));
        sockaddr_in addr{};
        addr.sin_family = AF_INET;
        addr.sin_port = htons(static_cast<uint16_t>(_link_cfg.network_output.ul_udp_input_port));
        if (_link_cfg.network_output.ul_udp_input_ip == "0.0.0.0") {
            addr.sin_addr.s_addr = INADDR_ANY;
        } else if (inet_pton(AF_INET, _link_cfg.network_output.ul_udp_input_ip.c_str(), &addr.sin_addr) != 1) {
            LOG_G_ERROR_M(UlTx) << "[UL-TX] Invalid ul_udp_input_ip: " << _link_cfg.network_output.ul_udp_input_ip;
            close_sock();
            return;
        }
        if (::bind(sock, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) < 0) {
            LOG_G_ERROR_M(UlTx) << "[UL-TX] UDP bind failed on " << _link_cfg.network_output.ul_udp_input_ip << ":"
                          << _link_cfg.network_output.ul_udp_input_port;
            close_sock();
            return;
        }
        ::fcntl(sock, F_SETFL, O_NONBLOCK);
        const bool overflow_reporting = enable_udp_rx_overflow_reporting(sock);
        if (!overflow_reporting) {
            LOG_G_WARN_M(UlTx) << "[UL-TX] UDP input could not enable kernel overflow reporting; "
                          << "socket-buffer drops may be unobservable";
        }
        if (LOG_MOD_ON(UlTx)) {
            LOG_G_INFO_M(UlTx) << "[UL-TX] uplink payload UDP input on " << _link_cfg.network_output.ul_udp_input_ip << ":"
                         << _link_cfg.network_output.ul_udp_input_port;
        }

        std::vector<uint8_t> buf(65536);
        uint32_t last_kernel_drop_count = 0;
        while (_running.load(std::memory_order_relaxed)) {
            const UdpDatagramReceiveResult received =
                receive_udp_datagram(sock, buf.data(), buf.size());
            if (received.bytes < 0) {
                if (!_running.load(std::memory_order_relaxed)) break;
                if (errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR) {
                    LOG_G_WARN_M(UlTx) << "[UL-TX] UDP input receive failed: "
                                  << std::strerror(errno);
                }
                std::this_thread::sleep_for(std::chrono::microseconds(200));
                continue;
            }
            if (received.has_kernel_drop_count) {
                const uint32_t dropped = received.kernel_drop_count - last_kernel_drop_count;
                last_kernel_drop_count = received.kernel_drop_count;
                if (dropped > 0) {
                    LOG_G_WARN_M(UlTx) << "[UL-TX] UDP socket receive buffer overflow; kernel dropped "
                                  << dropped << " datagrams"
                                  << ": cumulative=" << received.kernel_drop_count;
                }
            }
            if (received.truncated) {
                LOG_G_WARN_M(UlTx) << "[UL-TX] UDP input datagram exceeded receive buffer; dropping truncated packet"
                              << ": copied_bytes=" << received.bytes
                              << ", buffer_bytes=" << buf.size();
                continue;
            }
            const ssize_t n = received.bytes;
            if (n == 0) {
                LOG_RT_WARN_HZ_M(UlTx, 1)
                    << "[UL-TX] UDP input received an empty datagram; dropping packet";
                continue;
            }
            RawUdpPacket* pkt = _raw_udp_buffer.producer_slot();
            if (pkt == nullptr) {
                static std::atomic<uint64_t> drop_count{0};
                const uint64_t dc = drop_count.fetch_add(1, std::memory_order_relaxed) + 1;
                if (dc <= 20 || (dc % 100) == 0) {
                    LOG_G_WARN_M(UlTx) << "[UL-TX] UDP recv intermediate buffer full, dropping packet: dropped=" << dc;
                }
                continue;
            }
            pkt->bytes.resize(static_cast<size_t>(n));
            std::memcpy(pkt->bytes.data(), buf.data(), static_cast<size_t>(n));
            _raw_udp_buffer.producer_commit();
        }
        close_sock();
    }

    bool _encode_and_enqueue_payload(const uint8_t* data, size_t len, bool track_arq = true,
                                     bool is_feedback = false,
                                     std::uint8_t packet_flags =
                                         LdpcPacketFraming::kFlags) {
        const size_t bytes_per_block = (_ldpc.get_K() + 7) / 8;
        if (bytes_per_block != LdpcPacketFraming::kLdpcInfoBytesPerBlock ||
            _ldpc.get_N() != LdpcPacketFraming::kLdpcCodeBitsPerBlock) {
            throw std::runtime_error("UplinkTxEngine: LDPC dimensions do not match framing.");
        }
        if (!LdpcPacketFraming::payload_len_fits(len)) {
            static std::atomic<uint64_t> oversize_drop_count{0};
            const uint64_t dropped =
                oversize_drop_count.fetch_add(1, std::memory_order_relaxed) + 1;
            if (dropped <= 20 || (dropped % 100) == 0) {
                LOG_G_WARN_M(UlTx) << "[UL-TX] payload exceeds mini-header limit; dropping"
                            << ": payload_bytes=" << len << ", dropped=" << dropped;
            }
            return false;
        }
        const size_t payload_blocks = LdpcPacketFraming::payload_blocks_for_len(len);
        const size_t packet_qpsk = LdpcPacketFraming::packet_qpsk_symbols(payload_blocks);
        if (packet_qpsk > _layout.payload_re_count) {
            LOG_RT_WARN_HZ_M(UlTx, 2) << "[UL-TX] dropping payload: " << packet_qpsk
                              << " qpsk syms > capacity " << _layout.payload_re_count;
            return false;
        }

        AlignedIntVector packet;
        packet.resize(LdpcPacketFraming::kControlSymbols);
        const uint16_t frame_seq = is_feedback
            ? static_cast<uint16_t>(_arq_feedback_seq.fetch_add(1, std::memory_order_relaxed) & 0xFFFFu)
            : static_cast<uint16_t>(_packet_seq.fetch_add(1, std::memory_order_relaxed) & 0xFFFFu);
        const LdpcMiniHeader hdr{
            LdpcPacketFraming::kVersion,
            static_cast<uint8_t>(is_feedback ? LdpcPacketFraming::kFlagArqFeedback
                                             : packet_flags),
            static_cast<uint16_t>(len),
            LdpcPacketFraming::payload_blocks_field_for_len(len),
            frame_seq,
        };
        LdpcPacketFraming::write_control_qpsk(hdr, packet.data());

        LDPCCodec::AlignedIntVector encoded_bits;
        if (payload_blocks > 0) {
            LDPCCodec::AlignedByteVector input_bytes(payload_blocks * bytes_per_block, 0);
            std::memcpy(input_bytes.data(), data, len);
            LDPCCodec::AlignedIntVector qpsk_ints;
            _ldpc.encode_frame(input_bytes, encoded_bits);
            _scrambler.scramble(encoded_bits);
            _bit_interleaver->interleave_inplace(encoded_bits, _interleaver_scratch);
            LDPCCodec::pack_bits_qpsk(encoded_bits, qpsk_ints);
            packet.insert(packet.end(), qpsk_ints.begin(), qpsk_ints.end());
        }
        if (packet.size() != packet_qpsk) {
            throw std::runtime_error("UplinkTxEngine: packet symbol count mismatch.");
        }
        // ARQ: store encoded packet in TX window for potential retransmission.
        // Feedback frames are never tracked as data.
        if (_arq_enabled && track_arq && !is_feedback) {
            const int64_t now = arq_now_ms();
            AlignedIntVector arq_copy(packet); // copy before move
            if (!_ul_arq_tx.try_insert_encoded(
                    hdr.seq, data, len, std::move(arq_copy), now)) {
                LOG_G_WARN_M(ArqUl) << "[UL-TX ARQ] failed to track packet in TX window"
                             << ": seq=" << hdr.seq
                             << "; packet will not be retransmittable";
            }
        }
        QueuedUplinkPacket queued_packet;
        queued_packet.ground_truth = _make_packet_ground_truth(
            data,
            len,
            packet,
            hdr.seq,
            hdr.flags,
            payload_blocks > 0 ? &encoded_bits : nullptr);
        queued_packet.qpsk_indices = std::move(packet);
        queued_packet.flags = hdr.flags;
        queued_packet.csi_feedback = openisac::power_control::is_csi_feedback(data, len);
        bool enqueued = false;
        SPSCBackoff backoff;
        auto& destination =
            (is_feedback ||
             !LdpcPacketFraming::is_user_payload_flags(packet_flags))
                ? _control_packet_buffer
                : _packet_buffer;
        while (_running.load(std::memory_order_relaxed)) {
            if (destination.try_push(std::move(queued_packet))) {
                enqueued = true;
                break;
            }
            backoff.pause();
        }
        if (!enqueued && !queued_packet.qpsk_indices.empty()) {
            return false;
        }
        return enqueued;
    }

    std::unique_ptr<EncodedPacketGroundTruth> _make_packet_ground_truth(
        const std::uint8_t* payload_data,
        size_t payload_len,
        const AlignedIntVector& qpsk_indices,
        std::uint16_t packet_sequence,
        std::uint8_t flags,
        const LDPCCodec::AlignedIntVector* exact_coded_bits) const
    {
        if (_offline_recorder == nullptr ||
            !_offline_recorder->enabled() ||
            !_offline_recorder->config().captures_tx() ||
            !_offline_recorder->config().wants_bits()) {
            return nullptr;
        }
        auto truth = std::make_unique<EncodedPacketGroundTruth>();
        truth->packet_sequence = packet_sequence;
        truth->flags = flags;
        truth->qpsk_count = qpsk_indices.size();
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
        } else if (qpsk_indices.size() >= LdpcPacketFraming::kControlSymbols) {
            truth->coded_bits.reserve(
                (qpsk_indices.size() - LdpcPacketFraming::kControlSymbols) * 2U);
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

    // ---- Build one uplink frame's IQ into period_buffer at the UL window ----
    void _build_period_buffer(QueuedUplinkPeriod& queued_period) {
        AlignedVector& period_buffer = queued_period.samples;
        queued_period.offline_capture.reset();
        queued_period.contains_power_control_ack = false;
        queued_period.contains_csi_feedback = false;
        std::optional<std::uint64_t> local_capture_index;
        const bool capture_tx_enabled =
            _offline_recorder != nullptr &&
            _offline_recorder->enabled() &&
            _offline_recorder->config().captures_tx() &&
            _waveform_enabled.load(std::memory_order_acquire);
        // The period buffers come from the pool zero-initialized and the only
        // region ever written is the UL window [_window_offset, +_window_samples),
        // which the symbol loop below overwrites in full every frame (the ctor
        // asserts _window_samples == uplink samples_per_frame() == num_symbols *
        // sym_len, and the loop writes exactly that many contiguous samples). So
        // the rest of the DL-period buffer stays zero permanently — no per-frame
        // fill over the (large) full period is needed. If a future layout leaves
        // gaps inside the UL window, re-add a window-scoped zeroing here.

        // Pull payload packets up to one frame's payload capacity.
        AlignedIntVector& data_pool = _data_pool;
        data_pool.clear();
        data_pool.reserve(_layout.payload_re_count);
        std::vector<EncodedPacketGroundTruth> packet_truth;
        bool has_user_payload = false;
        const auto drain_packet_queue =
            [&](SPSCRingBuffer<QueuedUplinkPacket>& packet_buffer) {
                while (data_pool.size() < _layout.payload_re_count) {
                    QueuedUplinkPacket* slot = packet_buffer.consumer_slot();
                    if (slot == nullptr) break;
                    const size_t room =
                        _layout.payload_re_count - data_pool.size();
                    if (slot->qpsk_indices.size() > room) {
                        if (slot->qpsk_indices.size() >
                            _layout.payload_re_count) {
                            LOG_RT_WARN_M(UlTx)
                                << "[UL-TX] encoded packet exceeds frame capacity; "
                                << "dropping queue head: qpsk_syms="
                                << slot->qpsk_indices.size()
                                << ", capacity="
                                << _layout.payload_re_count;
                            packet_buffer.consumer_pop();
                        }
                        break;
                    }
                    data_pool.insert(
                        data_pool.end(),
                        slot->qpsk_indices.begin(),
                        slot->qpsk_indices.end());
                    has_user_payload = has_user_payload ||
                        LdpcPacketFraming::is_user_payload_flags(
                            slot->flags);
                    queued_period.contains_power_control_ack =
                        queued_period.contains_power_control_ack ||
                        (LdpcPacketFraming::is_power_control_update_flags(
                            slot->flags) && !slot->csi_feedback);
                    queued_period.contains_csi_feedback = queued_period.contains_csi_feedback || slot->csi_feedback;
                    if (capture_tx_enabled && slot->ground_truth) {
                        packet_truth.push_back(
                            std::move(*slot->ground_truth));
                    }
                    packet_buffer.consumer_pop();
                }
            };
        drain_packet_queue(_control_packet_buffer);
        drain_packet_queue(_packet_buffer);
        if (capture_tx_enabled && has_user_payload) {
            _offline_recorder->notify_payload_activity(
                openisac::offline::PayloadDirection::Uplink,
                "UE uplink TX received its first payload");
        }
        if (capture_tx_enabled) {
            local_capture_index = _offline_recorder->reserve_uplink(
                _offline_source_index++);
        }
        if (data_pool.empty()) {
            _append_idle_symbols(data_pool);
        }

        _mod_pool.resize(data_pool.size());
        for (size_t i = 0; i < data_pool.size(); ++i) _mod_pool[i] = _qpsk_from_int(data_pool[i]);

        if (local_capture_index.has_value()) {
            queued_period.offline_capture =
                std::make_unique<openisac::offline::CaptureRecord>();
            auto& capture = *queued_period.offline_capture;
            capture.role = openisac::offline::CaptureRole::UeUplinkTx;
            capture.identity.local_capture_index = *local_capture_index;
            capture.ofdm.fft_size = _cfg.ofdm.fft_size;
            capture.ofdm.cp_length = _cfg.ofdm.cp_length;
            capture.ofdm.num_symbols = _cfg.ofdm.num_symbols;
            capture.ofdm.sync_pos = _cfg.ofdm.sync_pos;
            capture.ofdm.sample_rate_hz = _link_cfg.rf_sampling.sample_rate;
            capture.ofdm.bandwidth_hz = _link_cfg.rf_sampling.bandwidth;
            capture.rf.center_frequency_hz =
                (_link_cfg.uplink.duplex.mode == DuplexMode::FDD &&
                 _link_cfg.uplink.duplex.ul_center_freq > 0.0)
                    ? _link_cfg.uplink.duplex.ul_center_freq
                    : _link_cfg.downlink.center_freq;
            capture.rf.tx_gain_db = _link_cfg.uplink.tx_gain;
            capture.rf.clock_source = _link_cfg.clock_time.clock_source;
            capture.rf.time_source = _link_cfg.clock_time.time_source;
            capture.rf.duplex_mode =
                duplex_mode_to_string(_link_cfg.uplink.duplex.mode);
            capture.digital_scale =
                1.0F / std::sqrt(static_cast<float>(_cfg.ofdm.fft_size)) / 4.0F;
            capture.active_window_offset_samples = _window_offset;
            capture.active_window_sample_count = _window_samples;
            capture.contains_full_duplex_period = true;
            capture.idle_waveform = _link_cfg.uplink.idle_waveform;
            const auto& recorder_config = _offline_recorder->config();
            if (recorder_config.wants_grid()) {
                capture.artifacts.tx_symbol_grid.reserve(
                    _cfg.ofdm.num_symbols * _cfg.ofdm.fft_size);
                capture.artifacts.tx_resource_type = _offline_tx_resource_type;
            }
            if (recorder_config.wants_bits()) {
                capture.artifacts.tx_qpsk_indices.reserve(data_pool.size());
                for (const int index : data_pool) {
                    capture.artifacts.tx_qpsk_indices.push_back(
                        static_cast<std::uint8_t>(index & 3));
                }
                std::size_t qpsk_offset = 0;
                for (const auto& truth : packet_truth) {
                    openisac::offline::TxPacketGroundTruth packet;
                    packet.packet_sequence = truth.packet_sequence;
                    packet.flags = truth.flags;
                    packet.payload_offset = capture.artifacts.tx_payload.size();
                    packet.payload_size = truth.payload.size();
                    packet.information_bit_offset =
                        capture.artifacts.tx_information_bits.size();
                    packet.information_bit_count = truth.information_bits.size();
                    packet.coded_bit_offset =
                        capture.artifacts.tx_coded_bits.size();
                    packet.coded_bit_count = truth.coded_bits.size();
                    packet.qpsk_offset = qpsk_offset;
                    packet.qpsk_count = truth.qpsk_count;
                    qpsk_offset += truth.qpsk_count;
                    capture.artifacts.tx_payload.insert(
                        capture.artifacts.tx_payload.end(),
                        truth.payload.begin(), truth.payload.end());
                    capture.artifacts.tx_information_bits.insert(
                        capture.artifacts.tx_information_bits.end(),
                        truth.information_bits.begin(), truth.information_bits.end());
                    capture.artifacts.tx_coded_bits.insert(
                        capture.artifacts.tx_coded_bits.end(),
                        truth.coded_bits.begin(), truth.coded_bits.end());
                    capture.artifacts.tx_packets.push_back(packet);
                }
            }
        }

        const float scale = 1.0f / std::sqrt(static_cast<float>(_cfg.ofdm.fft_size)) / 4.0f;
        const size_t sym_len = _cfg.ofdm.fft_size + _cfg.ofdm.cp_length;
        size_t data_symbol_idx = 0;
        for (size_t sym = 0; sym < _cfg.ofdm.num_symbols; ++sym) {
            std::memcpy(_fft_in.data(), _symbol_templates[sym].data(),
                        _cfg.ofdm.fft_size * sizeof(std::complex<float>));
            if (!is_zc_sync_symbol(_cfg, sym)) {
                const size_t begin = _layout.payload_offsets[data_symbol_idx];
                const size_t end = _layout.payload_offsets[data_symbol_idx + 1];
                const size_t avail = (begin < _mod_pool.size())
                    ? std::min(end - begin, _mod_pool.size() - begin) : 0;
                for (size_t p = 0; p < avail; ++p) {
                    _fft_in[static_cast<size_t>(_payload_subcarrier_indices_flat[begin + p])] =
                        _mod_pool[begin + p];
                }
                ++data_symbol_idx;
            }
            if (queued_period.offline_capture &&
                _offline_recorder->config().wants_grid()) {
                auto& grid =
                    queued_period.offline_capture->artifacts.tx_symbol_grid;
                grid.insert(grid.end(), _fft_in.begin(), _fft_in.end());
            }
            fftwf_execute(_ifft_plan);
            std::complex<float>* __restrict__ dst =
                period_buffer.data() + _window_offset + sym * sym_len;
            const auto* __restrict__ src = _fft_out.data();
            // Cyclic prefix (tail of the IFFT body) then the symbol body, scaled.
            #pragma omp simd
            for (size_t j = 0; j < _cfg.ofdm.cp_length; ++j) {
                dst[j] = src[_cfg.ofdm.fft_size - _cfg.ofdm.cp_length + j] * scale;
            }
            #pragma omp simd
            for (size_t j = 0; j < _cfg.ofdm.fft_size; ++j) {
                dst[_cfg.ofdm.cp_length + j] = src[j] * scale;
            }
        }
        if (queued_period.offline_capture &&
            _offline_recorder->config().wants_raw_iq()) {
            queued_period.offline_capture->artifacts.raw_iq.assign(
                period_buffer.begin(), period_buffer.end());
        }
    }

    /**
     * @brief Prefill period queue with fully-built frames (single-threaded producer).
     * @return Number of frames placed into the queue.
     */
    size_t _prefill_period_queue() {
        size_t filled = 0;
        while (QueuedUplinkPeriod* slot = _period_queue.producer_slot()) {
            _build_period_buffer(*slot);
            _period_queue.producer_commit();
            ++filled;
        }
        return filled;
    }

    void _mod_proc() {
        async_logger::LoggerThreadModeGuard log_mode_guard(async_logger::LoggerThreadMode::Realtime);
        // Below TX priority so IFFT work cannot starve USRP send (mirrors BS).
        radio::set_thread_priority(0.6f, true);
        if (!bind_current_thread_from_uplink_hint(_link_cfg, 1) && !openisac::cpu::automatic()) {
            LOG_G_WARN_M(UlTx) << "[UL-TX] modulation thread unbound "
                               << "(set uplink_cpu_cores[1] for a dedicated mod core)";
        }
        prefault_thread_stack();
        // period_queue (depth 8) cushions modulation; cooperative backoff OK.
        // Hard-RT is _tx_proc sample send only.
        SPSCBackoff backoff;
        while (_running.load(std::memory_order_relaxed)) {
            QueuedUplinkPeriod* frame = _period_queue.producer_slot();
            if (frame == nullptr) {
                backoff.pause();
                continue;
            }
            _build_period_buffer(*frame);
            _period_queue.producer_commit();
            backoff.reset();
        }
    }

    void _tx_proc() {
        async_logger::LoggerThreadModeGuard log_mode_guard(async_logger::LoggerThreadMode::Realtime);
        // Highest RT priority among UL threads; BBox Lite mode uses timed bursts.
        radio::set_thread_priority(1.0f, true);
        if (!bind_current_thread_from_uplink_hint(_link_cfg, 2) && !openisac::cpu::automatic()) {
            LOG_G_WARN_M(UlTx) << "[UL-TX] TX send thread unbound "
                               << "(set uplink_cpu_cores[2] to a dedicated isolated core)";
        }
        prefault_thread_stack();
        radio::TxMetadata md;
        md.start_of_burst = true;
        md.end_of_burst = false;

        long long period_ticks = 0;
        long long next_ticks = 0;
        int64_t applied_shift_samples = 0;
        bool first = true;
        uint64_t tx_period_seq = 0;
        bool retried_slot = false;
        uint64_t active_restart_epoch = 0;
        uint32_t recovery_log_periods_remaining = 0;
        int64_t last_logged_target_shift = std::numeric_limits<int64_t>::min();
        uint64_t last_logged_alignment_id = 0;
        if (_use_timed_tx) {
            const double exact = static_cast<double>(_period_samples) * _tick_rate / _tx_sample_rate;
            period_ticks = std::llround(exact);
            std::lock_guard<std::mutex> lock(_timing_mutex);
            next_ticks = _start_time.to_ticks(_tick_rate);
        }

        while (_tx_running.load(std::memory_order_relaxed)) {
            if (_use_timed_tx && _restart_requested.exchange(false, std::memory_order_acq_rel)) {
                retried_slot = false;
                radio::TxMetadata eob_md;
                eob_md.start_of_burst = false;
                eob_md.end_of_burst = true;
                eob_md.has_time_spec = false;
                try {
                    _tx_stream->send(&_eob_sample, 0, eob_md, 0.1);
                } catch (const std::exception& e) {
                    if (LOG_MOD_ON(UlTx)) {
                        LOG_RT_WARN_M(UlTx) << "[UL-TX] failed to terminate burst before restart: " << e.what();
                    }
                }
                {
                    std::lock_guard<std::mutex> lock(_timing_mutex);
                    next_ticks = _start_time.to_ticks(_tick_rate);
                }
                applied_shift_samples = 0;
                first = true;
                // Drop stale periods; TX will inject blank periods until mod refills.
                // Only the mod thread may produce into the queue (SPSC contract).
                const size_t dropped_periods = _period_queue.size();
                _period_queue.clear();
                if (dropped_periods > 0) {
                    LOG_RT_WARN_M(UlTx) << "[UL-TX] timed restart dropped "
                                  << dropped_periods << " queued transmit periods";
                }
                active_restart_epoch =
                    _scheduled_restart_epoch.load(std::memory_order_acquire);
                recovery_log_periods_remaining = 8;
                if (LOG_MOD_ON(UlTx)) {
                    LOG_RT_WARN_M(UlTx) << "[UL-TX] timed TX restart scheduled at "
                                  << radio::TimeSpec::from_ticks(next_ticks, _tick_rate).get_real_secs()
                                  << " s";
                }
                if (LOG_MOD_ON(Recovery)) {
                    LOG_RT_WARN_M(Recovery) << "[UL-TX recovery] restart_seen restart_epoch="
                                  << active_restart_epoch
                                  << ", next_tx_time="
                                  << radio::TimeSpec::from_ticks(next_ticks, _tick_rate).get_real_secs()
                                  << ", rx_alignment_shift="
                                  << _rx_alignment_shift.load(std::memory_order_acquire)
                                  << ", rx_alignment_id="
                                  << _rx_alignment_update_id.load(std::memory_order_relaxed)
                                  << ", rx_alignment_restart_epoch="
                                  << _rx_alignment_restart_epoch.load(std::memory_order_relaxed)
                                  << ", waveform_enabled="
                                  << _waveform_enabled.load(std::memory_order_acquire);
                }
            }

            QueuedUplinkPeriod* frame = _period_queue.consumer_slot();
            bool has_frame = (frame != nullptr);
            const bool native_burst = _link_cfg.uplink.shared_tx_rx_bursts;
            const bool read_at_guard = native_burst || (_bbox_bridge &&
                (_link_cfg.power_control.fast_dl_profiles || _link_cfg.power_control.phase4.fast_dynamic_control));
            if (!has_frame && !read_at_guard) {
                LOG_RT_WARN_HZ_M(UlTx, 5) << "[UL-TX] blank period injected (period queue empty)";
            }

            const int32_t timing_advance_samples =
                _timing_advance.load(std::memory_order_relaxed);
            const int32_t rx_alignment_shift_samples =
                _rx_alignment_shift.load(std::memory_order_acquire);
            const uint64_t rx_alignment_id =
                _rx_alignment_update_id.load(std::memory_order_relaxed);
            const uint64_t rx_alignment_restart_epoch =
                _rx_alignment_restart_epoch.load(std::memory_order_relaxed);
            const int64_t target_shift_samples =
                static_cast<int64_t>(timing_advance_samples) +
                static_cast<int64_t>(rx_alignment_shift_samples);
            const int64_t applied_shift_before = applied_shift_samples;
            const uint64_t period_seq = ++tx_period_seq;
            bool send_waveform_enabled =
                _waveform_enabled.load(std::memory_order_acquire);
            if (_use_timed_tx) {
                if (first) {
                    // A new burst can use timed metadata for the initial alignment.
                    // Later in the same continuous burst, metadata follows the
                    // target and the sample count change moves the real boundary.
                    applied_shift_samples = target_shift_samples;
                }
                md.has_time_spec = true;
                md.start_of_burst = first;
                md.end_of_burst = false;
                md.time_spec = radio::TimeSpec::from_ticks(
                    next_ticks - _samples_to_ticks(target_shift_samples),
                    _tick_rate);
                next_ticks += period_ticks;
            } else {
                md.has_time_spec = false;
                md.start_of_burst = first;
            }

            SendResult result;
            bool submitted_burst = false;
            bool retry_unsent_slot = false;
            if (_bbox_bridge || native_burst) {
                // Separate UHD bursts leave the N310 TX/RX port in RX between UL slots.
                // The external switch is commanded only inside the blank guards.
                result.expected_samples = send_waveform_enabled ? _window_samples : 0;
                result.complete = !send_waveform_enabled;
                const long long frame_ticks = next_ticks - period_ticks -
                    _samples_to_ticks(target_shift_samples);
                const long long guard_ticks = frame_ticks +
                    _samples_to_ticks(static_cast<int64_t>(_duplex.ul_start) *
                                      static_cast<int64_t>(_cfg.ofdm.fft_size + _cfg.ofdm.cp_length));
                const long long tx_ticks = frame_ticks +
                    _samples_to_ticks(static_cast<int64_t>(_window_offset));
                const size_t warmup_samples = native_burst ? 0 : static_cast<size_t>(std::llround(
                    _tx_sample_rate * _link_cfg.uplink.bbox_lite_tx_warmup_ms / 1000.0));
                const long long warmup_ticks = _samples_to_ticks(
                    static_cast<int64_t>(warmup_samples));
                const long long burst_ticks = tx_ticks - warmup_ticks;
                const long long settle_ticks = native_burst ? 0 : std::llround(
                    _tick_rate * _link_cfg.uplink.bbox_lite_settle_ms / 1000.0);
                md.time_spec = radio::TimeSpec::from_ticks(tx_ticks, _tick_rate);
                md.start_of_burst = true;
                const long long end_ticks = tx_ticks +
                    _samples_to_ticks(static_cast<int64_t>(_window_samples));
                const long long dl_ticks = frame_ticks + period_ticks;
                const auto wait_until = [&](long long ticks) {
                    const double deadline = radio::TimeSpec::from_ticks(ticks, _tick_rate).get_real_secs();
                    while (_tx_running.load(std::memory_order_relaxed) &&
                           _burst_radio->time_now().get_real_secs() < deadline) {
                        std::this_thread::sleep_for(std::chrono::microseconds(200));
                    }
                };
                const auto switch_before = [&](bool tx, long long deadline) {
                    if (native_burst) return true; // UHD SOB/EOB controls the port.
                    const auto remaining = deadline - settle_ticks -
                        _burst_radio->time_now().to_ticks(_tick_rate);
                    if (remaining <= 0) return false;
                    const auto budget = std::chrono::duration_cast<BBoxLiteBridge::Clock::duration>(
                        std::chrono::duration<double>(remaining / _tick_rate));
                    const bool confirmed = radio_is_sim(_link_cfg)
                        ? _bbox_bridge->set_mode_simulated(tx,
                            [&] { return _burst_radio->time_now().get_real_secs(); },
                            remaining / _tick_rate)
                        : _bbox_bridge->set_mode_with_retry(tx, budget);
                    return confirmed &&
                        _burst_radio->time_now().to_ticks(_tick_rate) + settle_ticks < deadline;
                };
                wait_until(guard_ticks);
                if (read_at_guard) {
                    if (_restart_requested.load(std::memory_order_acquire))
                        continue;
                    frame = _period_queue.consumer_slot();
                    has_frame = frame != nullptr;
                    send_waveform_enabled = _waveform_enabled.load(std::memory_order_acquire);
                    // A missed or empty slot stays silent with the bridge in RX.
                    // The next timed burst has its own start timestamp.
                    result.expected_samples = send_waveform_enabled && has_frame ? _window_samples : 0;
                    result.complete = result.expected_samples == 0;
                }
                const bool recovering_rx = _bbox_fault.load(std::memory_order_acquire);
                const bool attempted_tx = send_waveform_enabled && has_frame && !recovering_rx &&
                    _tx_running.load(std::memory_order_relaxed) &&
                    _burst_radio->time_now().to_ticks(_tick_rate) + settle_ticks < burst_ticks;
                const bool can_tx = attempted_tx && switch_before(true, burst_ticks);
                const long long ready_ticks =
                    _burst_radio->time_now().to_ticks(_tick_rate) + settle_ticks;
                if (can_tx && ready_ticks < burst_ticks) {
                    wait_until(ready_ticks);
                }
                if (can_tx && _tx_running.load(std::memory_order_relaxed) &&
                    ready_ticks < burst_ticks &&
                    _burst_radio->time_now().to_ticks(_tick_rate) < burst_ticks) {
                    submitted_burst = true;
                    radio::TxMetadata burst_md;
                    burst_md.has_time_spec = true;
                    burst_md.time_spec = radio::TimeSpec::from_ticks(burst_ticks, _tick_rate);
                    burst_md.start_of_burst = true;
                    burst_md.end_of_burst = false;
                    const size_t warmed = warmup_samples > 0
                        ? _send_zeros(warmup_samples, burst_md) : 0;
                    if (warmed == warmup_samples) {
                        radio::TxMetadata data_md = burst_md;
                        if (warmup_samples > 0) {
                            data_md.has_time_spec = false;
                            data_md.start_of_burst = false;
                        }
                        result.sent_samples = _send_period_samples(
                            frame->samples, _window_offset, _window_samples, data_md);
                        result.complete = result.sent_samples == _window_samples;
                    }
                    radio::TxMetadata eob_md;
                    eob_md.end_of_burst = true;
                    _tx_stream->send(&_eob_sample, 0, eob_md, 0.1);
                } else if (attempted_tx && !native_burst) {
                    LOG_RT_WARN_M(UlTx) << "[UL-TX] BBox TX switch failed or missed warmup window; burst skipped";
                }
                wait_until(end_ticks);
                if (!native_burst && (attempted_tx || recovering_rx)) {
                    const bool rx_confirmed = switch_before(false, dl_ticks);
                    _bbox_fault.store(!rx_confirmed, std::memory_order_release);
                    if (!rx_confirmed && !recovering_rx) {
                        LOG_RT_ERROR_M(UlTx) << "[UL-TX] BBox RX not confirmed within guard; pausing UL TX";
                    } else if (rx_confirmed && recovering_rx) {
                        LOG_RT_INFO_M(UlTx) << "[UL-TX] BBox RX recovered; UL TX can resume";
                    }
                }
                // Keep an unsent One Shot payload for the next independent
                // burst only when the return to RX was acknowledged.
                retry_unsent_slot = !retried_slot && _link_cfg.power_control.mode == PowerControlMode::OneShot &&
                    attempted_tx && !submitted_burst && !_bbox_fault.load(std::memory_order_acquire);
                applied_shift_samples = target_shift_samples;
            } else {
                const auto& period_src = has_frame ? frame->samples : _blank_period_frame;
                result = _send_period_with_stream_shift(
                    period_src, md, target_shift_samples, applied_shift_samples);
            }
            if (LOG_MOD_ON(Recovery)) {
                const bool log_period =
                    first ||
                    recovery_log_periods_remaining > 0 ||
                    target_shift_samples != last_logged_target_shift ||
                    rx_alignment_id != last_logged_alignment_id ||
                    !result.complete ||
                    !has_frame;
                if (log_period) {
                    LOG_RT_WARN_M(Recovery) << "[UL-TX recovery] period period_seq=" << period_seq
                                  << ", restart_epoch=" << active_restart_epoch
                                  << ", first=" << first
                                  << ", blank=" << !has_frame
                                  << ", md_time="
                                  << (md.has_time_spec ? md.time_spec.get_real_secs() : -1.0)
                                  << ", target_shift=" << target_shift_samples
                                  << ", applied_before=" << applied_shift_before
                                  << ", applied_after=" << applied_shift_samples
                                  << ", timing_advance=" << timing_advance_samples
                                  << ", rx_alignment_shift=" << rx_alignment_shift_samples
                                  << ", rx_alignment_id=" << rx_alignment_id
                                  << ", rx_alignment_restart_epoch="
                                  << rx_alignment_restart_epoch
                                  << ", sent=" << result.sent_samples
                                  << "/" << result.expected_samples
                                  << ", complete=" << result.complete
                                  << ", waveform_enabled="
                                  << _waveform_enabled.load(std::memory_order_acquire);
                    last_logged_target_shift = target_shift_samples;
                    last_logged_alignment_id = rx_alignment_id;
                }
                if (recovery_log_periods_remaining > 0) {
                    --recovery_log_periods_remaining;
                }
            }
            if (!result.complete && _running.load(std::memory_order_relaxed)) {
                // An unsent fast-profile slot can be retried at the next
                // independent timed burst without dropping DL synchronization.
                if ((!read_at_guard && !retry_unsent_slot) || submitted_burst ||
                    _bbox_fault.load(std::memory_order_acquire))
                    _tx_error_count.fetch_add(1, std::memory_order_relaxed);
                if (_bbox_bridge) {
                    LOG_RT_WARN_M(UlTx) << "[UL-TX] BBox-controlled burst skipped or incomplete: "
                                       << result.sent_samples << "/" << result.expected_samples;
                } else {
                    LOG_RT_WARN_M(UlTx) << "[UL-TX] short send; dropping "
                                  << (result.expected_samples - result.sent_samples)
                                  << " unsent samples"
                                  << (has_frame ? "" : " (blank period)")
                                  << " due to underflow";
                }
            }
            retried_slot = retry_unsent_slot;
            if ((read_at_guard || retry_unsent_slot) && has_frame && !result.complete && !submitted_burst &&
                !_bbox_fault.load(std::memory_order_acquire))
                continue;
            if (first && active_restart_epoch != 0 && result.sent_samples > 0) {
                _submitted_restart_epoch.store(active_restart_epoch, std::memory_order_release);
            }
            if (result.sent_samples > 0) {
                first = false;
            }
            if (has_frame) {
                if ((frame->contains_power_control_ack || frame->contains_csi_feedback) &&
                    _offline_recorder != nullptr &&
                    _offline_recorder->enabled()) {
                    openisac::offline::RecorderEvent event;
                    event.event = frame->contains_power_control_ack
                        ? (result.complete && send_waveform_enabled ? "power_control_plan_ack_transmitted_ue" : "power_control_plan_ack_transmit_failed_ue")
                        : (result.complete && send_waveform_enabled ? "communication_csi_feedback_transmitted_ue" : "communication_csi_feedback_transmit_failed_ue");
                    event.detail =
                        "sent_samples=" +
                        std::to_string(result.sent_samples) +
                        ", expected_samples=" +
                        std::to_string(result.expected_samples);
                    event.air_frame_seq = period_seq - 1U;
                    event.generation = active_restart_epoch;
                    event.host_time_ns =
                        openisac::offline::recorder_host_time_ns();
                    _offline_recorder->emit_event(std::move(event));
                }
                if (frame->offline_capture && result.complete && send_waveform_enabled) {
                    auto& capture = *frame->offline_capture;
                    capture.identity.air_frame_seq = period_seq - 1U;
                    capture.identity.frame_start_symbol_index =
                        (period_seq - 1U) * _link_cfg.ofdm.num_symbols +
                        (_duplex.mode == DuplexMode::TDD ? _duplex.ul_start : 0U);
                    if (md.has_time_spec) {
                        capture.identity.radio_time_ns =
                            static_cast<std::int64_t>(std::llround(
                                md.time_spec.get_real_secs() * 1.0e9));
                        capture.identity.first_sample_index =
                            static_cast<std::int64_t>(std::llround(
                                md.time_spec.get_real_secs() * _tx_sample_rate));
                    } else {
                        capture.identity.first_sample_index =
                            static_cast<std::int64_t>(
                                (period_seq - 1U) * _period_samples);
                    }
                    capture.identity.generation = active_restart_epoch;
                    capture.identity.host_time_ns =
                        openisac::offline::recorder_host_time_ns();
                    capture.timing_advance_samples = timing_advance_samples;
                    capture.rx_alignment_shift_samples =
                        rx_alignment_shift_samples;
                    capture.waveform_enabled = send_waveform_enabled;
                    capture.tx_send_complete = true;
                    _offline_recorder->submit(std::move(capture));
                } else if (frame->offline_capture) {
                    openisac::offline::RecorderEvent event;
                    event.event = "tx_partial_send";
                    event.detail = send_waveform_enabled
                        ? "uplink period send incomplete: sent_samples=" +
                            std::to_string(result.sent_samples) +
                            ", expected_samples=" +
                            std::to_string(result.expected_samples)
                        : "uplink waveform gate closed before queued capture was sent";
                    event.local_capture_index =
                        frame->offline_capture->identity.local_capture_index;
                    event.air_frame_seq = period_seq - 1U;
                    event.generation = active_restart_epoch;
                    event.host_time_ns =
                        openisac::offline::recorder_host_time_ns();
                    _offline_recorder->emit_event(std::move(event));
                }
                _period_queue.consumer_pop();
            }
        }
        radio::TxMetadata eob_md;
        eob_md.start_of_burst = false;
        eob_md.end_of_burst = true;
        eob_md.has_time_spec = false;
        _tx_stream->send(&_eob_sample, 0, eob_md, 0.1);
    }

    struct SendResult {
        size_t sent_samples = 0;
        size_t expected_samples = 0;
        bool complete = true;
    };

    int64_t _target_shift_samples() const {
        return static_cast<int64_t>(_timing_advance.load(std::memory_order_relaxed)) +
               static_cast<int64_t>(_rx_alignment_shift.load(std::memory_order_relaxed));
    }

    long long _samples_to_ticks(int64_t samples) const {
        if (!_use_timed_tx || _tick_rate <= 0.0 || _tx_sample_rate <= 0.0) {
            return samples;
        }
        return static_cast<long long>(std::llround(
            static_cast<double>(samples) * _tick_rate / _tx_sample_rate));
    }

    size_t _send_samples(
        const std::complex<float>* data,
        size_t sample_count,
        const radio::TxMetadata& first_md)
    {
        size_t sent_total = 0;
        radio::TxMetadata md = first_md;
        // Hard-RT TX path: never yield/sleep on short send. UHD may block inside
        // send() up to the timeout while waiting for device buffer space; when it
        // returns 0 we stay on-core and retry with a CPU relax only.
        SPSCBusySpin spin;
        while (sent_total < sample_count &&
               _tx_running.load(std::memory_order_relaxed)) {
            const size_t sent = _tx_stream->send(
                data + sent_total,
                sample_count - sent_total,
                md,
                0.1);
            if (sent == 0) {
                spin.pause();
                // Safety valve: if the device never accepts samples, surface a
                // short-send rather than spinning forever (caller increments
                // tx_error_count / recovery). Bound is large enough that normal
                // buffer-full waits still retry many times.
                if (spin.spins() >= 10'000'000u) {
                    break;
                }
                continue;
            }
            spin.reset();
            sent_total += sent;
            md.has_time_spec = false;
            md.start_of_burst = false;
        }
        return sent_total;
    }

    size_t _send_zeros(size_t sample_count, const radio::TxMetadata& first_md) {
        size_t sent_total = 0;
        radio::TxMetadata md = first_md;
        while (sent_total < sample_count &&
               _tx_running.load(std::memory_order_relaxed)) {
            const size_t chunk = std::min(_timing_pad_buffer.size(), sample_count - sent_total);
            const size_t sent = _send_samples(_timing_pad_buffer.data(), chunk, md);
            sent_total += sent;
            md.has_time_spec = false;
            md.start_of_burst = false;
            if (sent < chunk) {
                break;
            }
        }
        return sent_total;
    }

    size_t _send_period_samples(
        const AlignedVector& frame,
        size_t sample_offset,
        size_t sample_count,
        const radio::TxMetadata& first_md)
    {
        if (sample_offset >= frame.size() || sample_count == 0) {
            return 0;
        }
        const size_t frame_end = sample_count >= (frame.size() - sample_offset)
            ? frame.size()
            : (sample_offset + sample_count);
        const size_t bounded_count = frame_end - sample_offset;
        if (_waveform_enabled.load(std::memory_order_acquire)) {
            return _send_samples(frame.data() + sample_offset, bounded_count, first_md);
        }
        return _send_zeros(bounded_count, first_md);
    }

    SendResult _send_period_with_stream_shift(
        const AlignedVector& frame,
        const radio::TxMetadata& first_md,
        int64_t target_shift_samples,
        int64_t& applied_shift_samples)
    {
        SendResult result{};
        result.expected_samples = _period_samples;
        result.complete = true;

        int64_t delta = target_shift_samples - applied_shift_samples;
        radio::TxMetadata frame_md = first_md;

        if (delta < 0) {
            const size_t insert_samples = static_cast<size_t>(-delta);
            result.expected_samples += insert_samples;
            if (insert_samples > 0) {
                LOG_RT_INFO_HZ_M(UlTx, 2) << "[UL-TX] delaying stream by lengthening this period by "
                                  << insert_samples << " samples (target_shift="
                                  << target_shift_samples << ", applied_shift="
                                  << target_shift_samples << ")";
            }
            const size_t sent = _send_period_samples(frame, 0, frame.size(), frame_md);
            result.sent_samples += sent;
            if (sent < frame.size()) {
                result.complete = false;
                return result;
            }
            frame_md.has_time_spec = false;
            frame_md.start_of_burst = false;
            const size_t inserted = _send_zeros(insert_samples, frame_md);
            result.sent_samples += inserted;
            if (inserted < insert_samples) {
                result.complete = false;
                return result;
            }
            applied_shift_samples = target_shift_samples;
            return result;
        } else if (delta > 0) {
            const size_t skip_samples = std::min<size_t>(
                static_cast<size_t>(delta),
                frame.size());
            result.expected_samples -= skip_samples;
            if (skip_samples > 0) {
                LOG_RT_INFO_HZ_M(UlTx, 2) << "[UL-TX] advancing stream by dropping "
                                  << skip_samples << " samples from this period (target_shift="
                                  << target_shift_samples << ", applied_shift="
                                  << (applied_shift_samples + static_cast<int64_t>(skip_samples))
                                  << ")";
            }
            if (skip_samples >= frame.size()) {
                applied_shift_samples += static_cast<int64_t>(skip_samples);
                return result;
            }
            const size_t sent = _send_period_samples(
                frame,
                0,
                frame.size() - skip_samples,
                frame_md);
            result.sent_samples += sent;
            result.complete = (sent == frame.size() - skip_samples);
            if (result.complete) {
                applied_shift_samples += static_cast<int64_t>(skip_samples);
            }
            return result;
        }

        const size_t sent = _send_period_samples(frame, 0, frame.size(), frame_md);
        result.sent_samples += sent;
        result.complete = (sent == frame.size());
        return result;
    }

    const Config _link_cfg;
    const Config _cfg;                       // derived uplink (sub)frame config
    const DuplexFrameLayout _duplex;
    const DataResourceGridLayout _layout;

    AlignedVector _zc_seq;
    SymbolVector _symbol_templates;
    std::vector<int> _payload_subcarrier_indices_flat;
    std::vector<std::uint8_t> _offline_tx_resource_type;

    AlignedVector _fft_in;
    AlignedVector _fft_out;
    fftwf_plan _ifft_plan = nullptr;
    AlignedVector _mod_pool;
    AlignedIntVector _data_pool;   // reused per-frame payload symbol scratch

    // Match BS-style multi-frame TX cushion (was 2; too shallow under load).
    static constexpr size_t kPeriodQueueDepth = 8;
    static constexpr size_t kMaximumPendingControlPayloads = 8;

    const size_t _period_samples;
    const size_t _window_offset;
    const size_t _window_samples;
    SPSCRingBuffer<QueuedUplinkPeriod> _period_queue;
    std::complex<float> _eob_sample{0.0f, 0.0f};
    AlignedVector _timing_pad_buffer;
    AlignedVector _blank_period_frame;  // zeros; injected when period queue is empty

    LDPCCodec _ldpc{make_ldpc_5041008_cfg()};
    std::unique_ptr<BitBlockInterleaver> _bit_interleaver;
    LDPCCodec::AlignedIntVector _interleaver_scratch;
    Scrambler _scrambler{201600, 0x5A};
    std::atomic<uint32_t> _packet_seq{0};
    std::atomic<uint32_t> _idle_seq{0};
    SPSCRingBuffer<QueuedUplinkPacket> _control_packet_buffer{8};
    SPSCRingBuffer<QueuedUplinkPacket> _packet_buffer{256};
    openisac::offline::RecorderManager* _offline_recorder = nullptr;
    std::uint64_t _offline_source_index = 0;

    // ARQ transmit window for uplink direction
    ArqTxWindow _ul_arq_tx;
    bool _arq_enabled{false};
    bool _arq_feedback_enabled{false};
    // Dedicated seq space for feedback frames so they never collide with data seqs.
    std::atomic<uint32_t> _arq_feedback_seq{0};
    std::atomic<uint64_t> _arq_feedback_injected{0};
    std::atomic<uint64_t> _arq_feedback_dropped_disabled{0};
    std::atomic<uint64_t> _arq_feedback_drained{0};
    // Feedback queued by the DL decode thread, drained by the encode thread to
    // preserve the single-producer contract of _packet_buffer.
    mutable std::mutex _arq_feedback_mutex;
    std::deque<std::vector<uint8_t>> _arq_pending_feedback;
    struct PendingControlPayload {
        std::vector<std::uint8_t> bytes;
        std::uint8_t flags = 0;
    };
    mutable std::mutex _control_payload_mutex;
    std::deque<PendingControlPayload> _pending_control_payloads;

    struct RawUdpPacket {
        std::vector<uint8_t> bytes;
    };
    SPSCRingBuffer<RawUdpPacket> _raw_udp_buffer{256};
    std::thread _udp_recv_thread;

    radio::ITxStreamPtr _tx_stream;
    radio::IDevicePtr _burst_radio;
    std::shared_ptr<BBoxLiteBridge> _bbox_bridge;
    std::atomic<bool> _bbox_fault{false};
    bool _use_timed_tx = false;
    std::mutex _timing_mutex;
    radio::TimeSpec _start_time{0.0};
    double _tick_rate = 0.0;
    double _tx_sample_rate = 0.0;
    std::atomic<int32_t> _timing_advance{0};
    std::atomic<int32_t> _rx_alignment_shift{0};
    std::atomic<uint64_t> _rx_alignment_update_id{0};
    std::atomic<uint64_t> _rx_alignment_restart_epoch{0};
    std::atomic<uint64_t> _scheduled_restart_epoch{0};
    std::atomic<uint64_t> _submitted_restart_epoch{0};
    std::atomic<bool> _waveform_enabled{false};
    std::atomic<bool> _tx_running{false};
    std::atomic<bool> _restart_requested{false};
    std::atomic<uint64_t> _tx_error_count{0};

    std::atomic<bool> _running{false};
    std::thread _ldpc_encode_thread;
    std::thread _mod_thread;
    std::thread _tx_thread;
    std::atomic<int> _udp_sock{-1};
};

#endif // UPLINK_TX_ENGINE_HPP
