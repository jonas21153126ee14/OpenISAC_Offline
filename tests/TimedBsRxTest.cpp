#include "TimedBsRx.hpp"
#include <array>
#include <vector>

static void check(bool ok) { if (!ok) throw std::runtime_error("Timed RX regression"); }
struct Source final : radio::IRxStream {
    std::vector<radio::StreamCmd> commands;
    int64_t next = 0;
    bool bad = false, timeout = false;
    size_t num_channels() const override { return 1; }
    size_t max_num_samps() const override { return 3; }
    void issue_stream_cmd(const radio::StreamCmd& cmd) override {
        commands.push_back(cmd);
        next = cmd.time_spec.to_ticks(125e6);
    }
    size_t recv(radio::sample_t* out, size_t count, radio::RxMetadata& md, double, bool) override {
        md.reset();
        if (timeout) {
            md.error_code = radio::RxError::Timeout;
            return 0;
        }
        md.has_time_spec = true;
        md.time_spec = radio::TimeSpec::from_ticks(next + bad, 125e6);
        const auto n = std::min(count, max_num_samps());
        for (size_t i = 0; i < n; ++i) out[i] = float(next++);
        return n;
    }
};
int main() {
    radio::StreamCmd start;
    start.stream_now = false;
    start.time_spec = radio::TimeSpec::from_ticks(1000,125e6);
    radio::RxMetadata md;
    std::array<radio::sample_t, 10> out{};
    for (size_t offset : {0,5}) {
        auto source = std::make_shared<Source>();
        TimedBsRx rx(source,125e6,24,offset,14);
        rx.issue_stream_cmd(start);
        for (size_t p=0; p<72;) {
            auto n = rx.recv(out.data(),out.size(),md,1,false);
            check(n && md.time_spec.to_ticks(125e6) == int64_t(1000+p));
            for (size_t i=0; i<n; ++i,++p)
                check(out[i] == radio::sample_t(p%24 >= offset && p%24 < 14 ? 1000+p : 0));
        }
        check(source->commands.size()==3);
        for (const auto& c : source->commands)
            check(!c.stream_now && c.mode==radio::StreamMode::NumSampsAndDone && c.num_samps==14-offset);
        rx.use_continuous();
        check(rx.recv(out.data(),3,md,1,false)==3 && out[0].real()==1072);
        check(source->commands.back().mode==radio::StreamMode::StartContinuous);
    }
    auto source = std::make_shared<Source>();
    TimedBsRx rx(source,125e6,24,0,14);
    rx.issue_stream_cmd(start);
    for (int i=0; i<2; ++i) {
        source->timeout = true;
        check(!rx.recv(out.data(),3,md,1,false) && md.error_code==radio::RxError::Timeout);
        source->timeout = false;
        check(rx.recv(out.data(),3,md,1,false)==3 && out[0].real()==1000+i*3);
    }
    check(source->commands.size()==1 && rx.empty_timeouts()==2 && !rx.errors());
    source->bad = true;
    check(!rx.recv(out.data(),3,md,1,false) && md.error_code==radio::RxError::Alignment);
    check(source->commands.back().mode==radio::StreamMode::StartContinuous);
}
