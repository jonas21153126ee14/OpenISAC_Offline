#pragma once

#include "Common.hpp"

// The sensing ingest owns the radio stream. The uplink ingest reads a bounded
// copy of its timeline and independently extracts the scheduled UL samples.
class SharedTddRx {
public:
    class Uplink final : public radio::IRxStream {
    public:
        explicit Uplink(double rate) : _rate(rate), _blocks(256, [] { return Block{}; }) {}

        size_t num_channels() const override { return 1; }
        size_t max_num_samps() const override { return block_size; }

        void issue_stream_cmd(const radio::StreamCmd& cmd) override {
            _minimum = cmd.stream_now ? 0 : cmd.time_spec.to_ticks(_rate);
            _expected.reset();
        }

        void publish(const radio::sample_t* samples, size_t count, const radio::RxMetadata& md,
                     bool uplink_selected = true) {
            auto* slot = _blocks.producer_slot();
            if (!slot) return; // The next received timestamp reports the gap.
            if (uplink_selected) std::copy_n(samples, count, slot->samples.data());
            slot->md = md;
            slot->count = count;
            slot->has_uplink = uplink_selected;
            _blocks.producer_commit();
        }

        size_t recv(radio::sample_t* samples, size_t count, radio::RxMetadata& md,
                    double timeout, bool) override {
            const auto deadline = std::chrono::steady_clock::now() + std::chrono::duration<double>(timeout);
            while (std::chrono::steady_clock::now() < deadline) {
                auto* slot = _blocks.consumer_slot();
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
                    std::copy_n(slot->samples.data() + _offset, n, samples);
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
            std::array<radio::sample_t, block_size> samples{};
            radio::RxMetadata md;
            size_t count = 0;
            bool has_uplink = false;
        };

        void pop() {
            _offset = 0;
            _blocks.consumer_pop();
        }

        double _rate;
        SPSCRingBuffer<Block> _blocks;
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
                if (discarding && _next <= _epoch) continue;
                _uplink->publish(samples, n, md, _on_uplink);
                if (_on_uplink) std::fill_n(samples, n, radio::sample_t{});
                return n;
            }
        }

    private:
        size_t receive_block(radio::sample_t* samples, size_t count, radio::RxMetadata& md,
                             double timeout, bool one_packet) {
            const auto n = _input->recv(samples, count, md, timeout, one_packet);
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
            _next = first + static_cast<int64_t>(n);
            if (_simulated_uplink) {
                // The hub produces the two antenna feeds independently on the
                // same BS clock. Consume both and select one as on the radio.
                for (size_t got = 0; got < n;) {
                    radio::RxMetadata ul_md;
                    const auto read = _simulated_uplink->recv(_sim_samples.data() + got,
                        n - got, ul_md, timeout, false);
                    if (read == 0 || (ul_md.error_code != radio::RxError::None &&
                        ul_md.error_code != radio::RxError::Timeout) ||
                        !ul_md.has_time_spec ||
                        ul_md.time_spec.to_ticks(_rate) != first + static_cast<int64_t>(got)) {
                        md.error_code = radio::RxError::Alignment;
                        _uplink->publish(samples, 0, md);
                        return 0;
                    }
                    got += read;
                }
                if (_on_uplink) std::copy_n(_sim_samples.data(), n, samples);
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
        std::array<radio::sample_t, Uplink::block_size> _sim_samples{};
    };
};
