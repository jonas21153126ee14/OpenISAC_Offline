#pragma once

#include "Common.hpp"
#include "RadioBackend.hpp"

// The sensing ingest owns the radio stream. The uplink ingest reads a bounded
// copy of its timeline and independently extracts the scheduled UL samples.
class SharedTddRx {
public:
    class Uplink final : public radio::IRxStream {
    public:
        // Blank DL/guard blocks need timestamps only. Reserve IQ capacity
        // for actual UL samples without growing the 32 MiB sample pool.
        explicit Uplink(double rate) : _rate(rate), _timeline(1024), _samples(256) {}

        size_t num_channels() const override { return 1; }
        size_t max_num_samps() const override { return block_size; }

        void issue_stream_cmd(const radio::StreamCmd& cmd) override {
            _minimum = cmd.stream_now ? 0 : cmd.time_spec.to_ticks(_rate);
            _expected.reset();
        }

        void publish(const radio::sample_t* samples, size_t count, const radio::RxMetadata& md,
                     bool uplink_selected = true) {
            auto* slot = _timeline.producer_slot();
            if (!slot || count > block_size) return; // Next timestamp reports the gap.
            uplink_selected = uplink_selected && count != 0;
            if (uplink_selected) {
                auto* data = _samples.producer_slot();
                if (!data) return;
                std::copy_n(samples, count, data->data());
                _samples.producer_commit();
            }
            slot->md = md;
            slot->count = count;
            slot->has_uplink = uplink_selected;
            _timeline.producer_commit();
        }

        size_t recv(radio::sample_t* samples, size_t count, radio::RxMetadata& md,
                    double timeout, bool) override {
            const auto deadline = std::chrono::steady_clock::now() + std::chrono::duration<double>(timeout);
            while (std::chrono::steady_clock::now() < deadline) {
                auto* slot = _timeline.consumer_slot();
                if (!slot) {
                    std::this_thread::sleep_for(std::chrono::microseconds(50));
                    continue;
                }
                md = slot->md;
                if (md.error_code != radio::RxError::None || slot->count == 0) {
                    pop();
                    _expected.reset();
                    return 0;
                }
                const auto start = md.time_spec.to_ticks(_rate);
                if (start + static_cast<int64_t>(slot->count) <= _minimum) {
                    pop();
                    continue;
                }
                if (start < _minimum)
                    _offset = std::max(_offset, static_cast<size_t>(_minimum - start));
                const auto first = start + static_cast<int64_t>(_offset);
                if (_expected && first != *_expected) {
                    _expected.reset();
                    md.error_code = radio::RxError::Overflow;
                    md.out_of_sequence = true;
                    return 0;
                }
                const auto n = std::min(count, slot->count - _offset);
                if (slot->has_uplink) {
                    std::copy_n(_samples.consumer_slot()->data() + _offset, n, samples);
                } else {
                    std::fill_n(samples, n, radio::sample_t{});
                }
                md.time_spec = radio::TimeSpec::from_ticks(first, _rate);
                _expected = first + static_cast<int64_t>(n);
                _offset += n;
                if (_offset == slot->count) pop();
                return n;
            }
            md.reset();
            md.error_code = radio::RxError::Timeout;
            return 0;
        }

        static constexpr size_t block_size = 16384;

    private:
        struct Block {
            radio::RxMetadata md;
            size_t count = 0;
            bool has_uplink = false;
        };

        void pop() {
            _offset = 0;
            if (_timeline.consumer_slot()->has_uplink) _samples.consumer_pop();
            _timeline.consumer_pop();
        }

        double _rate;
        SPSCRingBuffer<Block> _timeline;
        SPSCRingBuffer<std::array<radio::sample_t, block_size>> _samples;
        size_t _offset = 0;
        int64_t _minimum = 0;
        std::optional<int64_t> _expected;
    };

    class Sensing final : public radio::IRxStream {
    public:
        Sensing(const Config& cfg, radio::IDevicePtr device, radio::IRxStreamPtr input,
                std::shared_ptr<Uplink> uplink, radio::IRxStreamPtr simulated_uplink)
            : _device(std::move(device)), _input(std::move(input)), _uplink(std::move(uplink)),
              _simulated_uplink(std::move(simulated_uplink)), _channel(cfg.uplink.rx_channel),
              _rate(cfg.rf_sampling.sample_rate), _period(cfg.samples_per_frame()) {
            const auto layout = build_duplex_frame_layout(cfg);
            const size_t symbol = cfg.ofdm.fft_size + cfg.ofdm.cp_length;
            _to_uplink = (layout.ul_start + layout.ul_guard / 2) * symbol;
            _to_sensing = (layout.ul_start + layout.ul_count + layout.dl_guard / 2) * symbol;
        }

        size_t num_channels() const override { return 1; }
        size_t max_num_samps() const override { return std::min(_input->max_num_samps(), Uplink::block_size); }

        void issue_stream_cmd(const radio::StreamCmd& cmd) override {
            if (_simulated_uplink && _sim_started) {
                // Keep both hub feeds draining together during a rebase. Seeking
                // either ring independently can block the hub on its other ring.
                if (cmd.mode == radio::StreamMode::StartContinuous)
                    _epoch = cmd.time_spec.to_ticks(_rate);
                return;
            }
            if (cmd.mode == radio::StreamMode::StartContinuous) {
                _epoch = _next = cmd.time_spec.to_ticks(_rate);
                select_uplink(false);
            }
            _input->issue_stream_cmd(cmd);
            if (_simulated_uplink) {
                _simulated_uplink->issue_stream_cmd(cmd);
                _sim_started = cmd.mode == radio::StreamMode::StartContinuous;
            }
        }

        size_t recv(radio::sample_t* samples, size_t count, radio::RxMetadata& md,
                    double timeout, bool one_packet) override {
            for (;;) {
                const auto position = phase(_next);
                const auto boundary = position < _to_uplink ? _to_uplink :
                    (position < _to_sensing ? _to_sensing : _period + _to_uplink);
                select_uplink(position >= _to_uplink && position < _to_sensing);
                auto limit = std::min({count, Uplink::block_size, boundary - position});
                const bool discarding = _simulated_uplink && _next < _epoch;
                if (discarding) limit = std::min(limit, static_cast<size_t>(_epoch - _next));
                const auto n = receive_block(samples, limit, md, timeout, one_packet);
                if (n == 0) return 0;
                // A sensing-only startup rebase must not punch a hole in
                // the UL clock. The UL consumer applies its own start tick.
                _uplink->publish(samples, n, md, _on_uplink);
                if (discarding && _next <= _epoch) continue;
                if (_on_uplink) std::fill_n(samples, n, radio::sample_t{});
                return n;
            }
        }

    private:
        size_t receive_block(radio::sample_t* samples, size_t count, radio::RxMetadata& md,
                             double timeout, bool one_packet) {
            // The simulator may pause between the sensing and UL writes at
            // startup. Retry the same timestamp instead of consuming a second
            // sensing block and leaving the two feeds permanently out of phase.
            const bool retry = _pending_count != 0;
            size_t n;
            if (retry) {
                n = std::min(count, _pending_count);
                md = _pending_md;
                std::copy_n(_pending_samples.data() + _pending_offset, n, samples);
            } else {
                n = _input->recv(samples, count, md, timeout, one_packet);
            }
            if (md.error_code == radio::RxError::Timeout && n != 0)
                md.error_code = radio::RxError::None;
            if (md.error_code != radio::RxError::None) {
                if (md.error_code != radio::RxError::Timeout) _uplink->publish(samples, 0, md);
                return 0;
            }
            if (n == 0) return 0;
            if (!md.has_time_spec) {
                md.has_time_spec = true;
                md.time_spec = radio::TimeSpec::from_ticks(_next, _rate);
            }
            const auto first = md.time_spec.to_ticks(_rate);
            if (_simulated_uplink) {
                // The hub produces the two antenna feeds independently on the
                // same BS clock. Consume both and select one as on the radio.
                for (size_t got = 0; got < n;) {
                    radio::RxMetadata ul_md;
                    const auto read = _simulated_uplink->recv(_sim_samples.data() + got,
                        n - got, ul_md, timeout, false);
                    if (!read && ul_md.error_code == radio::RxError::Timeout) {
                        // Save only the unpaired suffix. Return any matched
                        // prefix now, with its original timestamp.
                        if (!retry) {
                            std::copy_n(samples + got, n - got, _pending_samples.data());
                            _pending_count = n - got;
                            _pending_offset = 0;
                            _pending_md = md;
                        } else {
                            _pending_offset += got;
                            _pending_count -= got;
                        }
                        _next = first + static_cast<int64_t>(got);
                        _pending_md.time_spec = radio::TimeSpec::from_ticks(_next, _rate);
                        if (!got) md.error_code = radio::RxError::Timeout;
                        if (_on_uplink) std::copy_n(_sim_samples.data(), got, samples);
                        return got;
                    }
                    if (read == 0 || (ul_md.error_code != radio::RxError::None &&
                        ul_md.error_code != radio::RxError::Timeout) ||
                        !ul_md.has_time_spec ||
                        ul_md.time_spec.to_ticks(_rate) != first + static_cast<int64_t>(got)) {
                        _pending_count = 0;
                        _next = first + static_cast<int64_t>(n);
                        md.error_code = radio::RxError::Alignment;
                        _uplink->publish(samples, 0, md);
                        return 0;
                    }
                    got += read;
                }
                if (_on_uplink) std::copy_n(_sim_samples.data(), n, samples);
            }
            _next = first + static_cast<int64_t>(n);
            if (retry) {
                _pending_count -= n;
                _pending_offset += n;
                _pending_md.time_spec = radio::TimeSpec::from_ticks(_next, _rate);
            }
            return n;
        }

        size_t phase(int64_t sample) const {
            const auto period = static_cast<int64_t>(_period);
            return static_cast<size_t>(((sample - _epoch) % period + period) % period);
        }

        void select_uplink(bool uplink) {
            if (_on_uplink == uplink) return;
            if (!_simulated_uplink) _device->set_rx_antenna(uplink ? "TX/RX" : "RX2", _channel);
            _on_uplink = uplink;
        }

        radio::IDevicePtr _device;
        radio::IRxStreamPtr _input;
        std::shared_ptr<Uplink> _uplink;
        radio::IRxStreamPtr _simulated_uplink;
        size_t _channel;
        double _rate;
        size_t _period;
        size_t _to_uplink = 0;
        size_t _to_sensing = 0;
        int64_t _epoch = 0;
        int64_t _next = 0;
        bool _on_uplink = false;
        bool _sim_started = false;
        size_t _pending_count = 0, _pending_offset = 0;
        radio::RxMetadata _pending_md;
        std::array<radio::sample_t, Uplink::block_size> _pending_samples{};
        std::array<radio::sample_t, Uplink::block_size> _sim_samples{};
    };
};
