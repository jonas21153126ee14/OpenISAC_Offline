#include "power_control/CsiFeedback.hpp"
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstring>
#include <limits>
#include <stdexcept>

namespace openisac::power_control {
namespace {
constexpr std::size_t max_groups = 2048; // Per-tone feedback including 1250-point FFT.
void require(bool ok, const char* reason) { if (!ok) throw std::invalid_argument(reason); }
void put(std::vector<std::uint8_t>& b, std::uint64_t v, unsigned n) {
    for (unsigned i=0;i<n;++i) b.push_back(static_cast<std::uint8_t>(v>>(8*i)));
}
std::uint64_t get(const std::uint8_t*& p, unsigned n) {
    std::uint64_t v=0; for(unsigned i=0;i<n;++i) v|=std::uint64_t(*p++)<<(8*i); return v;
}
void put_double(std::vector<std::uint8_t>& b,double v) {
    std::uint64_t u; std::memcpy(&u,&v,8);put(b,u,8);
}
double get_double(const std::uint8_t*& p) { auto u=get(p,8);double v;std::memcpy(&v,&u,8);return v; }
bool magic(const std::uint8_t* p,std::size_t n,char kind) noexcept {
    return p && n>=8 && p[0]=='O' && p[1]=='C' && p[2]=='S' && p[3]==kind;
}
void validate_probe(const CsiProbe& p) {
    require(p.token && p.waveform_id && p.fft_size>=2 && p.fft_size<=65536 && p.group_size>=1 &&
        p.group_size<=p.fft_size && (p.fft_size+p.group_size-1)/p.group_size<=max_groups,"csi_invalid_dimensions");
}
void validate_feedback(const DownlinkCsiFeedback& f) {
    validate_probe(f.probe);
    require(f.group_power_gains.size()==(f.probe.fft_size+f.probe.group_size-1)/f.probe.group_size,"csi_group_count_mismatch");
    require(std::isfinite(f.rx_gain_db) && f.rx_time_ns>=0 && f.noise_power>0 && std::isfinite(f.noise_power) &&
        f.ue_processing_ms>=0 && std::isfinite(f.ue_processing_ms),"csi_invalid_scale_or_measurement");
    for(auto v:f.group_power_gains) require(v>=0 && std::isfinite(v),"csi_invalid_channel_gain");
}
void put_probe(std::vector<std::uint8_t>& b,const CsiProbe& p) {
    put(b,p.token,8);put(b,p.plan_id,8);put(b,p.waveform_id,8);put(b,p.fft_size,4);put(b,p.group_size,4);
}
CsiProbe get_probe(const std::uint8_t*& p) {
    CsiProbe r;r.token=get(p,8);r.plan_id=get(p,8);r.waveform_id=get(p,8);r.fft_size=get(p,4);r.group_size=get(p,4);return r;
}
}
double csi_steady_ms() noexcept {
    return std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now().time_since_epoch()).count();
}
const char* to_string(CommunicationCsiSource s) noexcept {
    return s==CommunicationCsiSource::DownlinkFeedback?"downlink_feedback":"uplink_reciprocity";
}
CommunicationCsiSource communication_csi_source_from_string(const std::string& s) {
    if(s=="uplink_reciprocity") return CommunicationCsiSource::UplinkReciprocity;
    if(s=="downlink_feedback") return CommunicationCsiSource::DownlinkFeedback;
    throw std::invalid_argument("optimizer_communication_csi_source must be uplink_reciprocity or downlink_feedback");
}
void validate_csi_feedback_config(const CsiFeedbackConfig& c,std::size_t n) {
    require(c.interval_frames>0 && c.max_age_frames>0 && c.max_age_ms>0 && std::isfinite(c.max_age_ms),"csi_invalid_update_or_age_limit");
    validate_probe({1,0,1,static_cast<std::uint32_t>(n),c.group_size});
}
bool is_csi_probe(const std::uint8_t* p,std::size_t n) noexcept { return magic(p,n,'P'); }
bool is_csi_feedback(const std::uint8_t* p,std::size_t n) noexcept { return magic(p,n,'F'); }
std::vector<std::uint8_t> encode_csi_probe(const CsiProbe& p) {
    validate_probe(p);std::vector<std::uint8_t>b{'O','C','S','P',1,0,0,0};put_probe(b,p);return b;
}
CsiProbe decode_csi_probe(const std::uint8_t* p,std::size_t n) {
    require(is_csi_probe(p,n)&&n==40&&p[4]==1&&p[5]==0&&p[6]==0&&p[7]==0,"csi_invalid_probe_packet");
    p+=8;auto r=get_probe(p);validate_probe(r);return r;
}
std::vector<std::uint8_t> encode_csi_feedback(const DownlinkCsiFeedback& f) {
    validate_feedback(f);std::vector<std::uint8_t>b{'O','C','S','F',1,0,0,0};put_probe(b,f.probe);
    put(b,f.measurement_frame,8);put(b,f.generation,8);put(b,static_cast<std::uint64_t>(f.rx_time_ns),8);
    put_double(b,f.rx_gain_db);put_double(b,f.noise_power);put_double(b,f.ue_processing_ms);
    for(float v:f.group_power_gains) {std::uint32_t u;std::memcpy(&u,&v,4);put(b,u,4);}return b;
}
DownlinkCsiFeedback decode_csi_feedback(const std::uint8_t* p,std::size_t n) {
    require(is_csi_feedback(p,n)&&n>=88&&n<=88+4*max_groups&&p[4]==1&&p[5]==0&&p[6]==0&&p[7]==0,"csi_invalid_feedback_packet");
    p+=8;DownlinkCsiFeedback f;f.probe=get_probe(p);validate_probe(f.probe);
    const auto count=(f.probe.fft_size+f.probe.group_size-1)/f.probe.group_size;
    require(n==88+4*count,"csi_feedback_length_mismatch");
    f.measurement_frame=get(p,8);f.generation=get(p,8);f.rx_time_ns=static_cast<std::int64_t>(get(p,8));
    f.rx_gain_db=get_double(p);f.noise_power=get_double(p);f.ue_processing_ms=get_double(p);
    for(std::size_t i=0;i<count;++i) {std::uint32_t u=get(p,4);float v;std::memcpy(&v,&u,4);f.group_power_gains.push_back(v);}
    validate_feedback(f);return f;
}
std::vector<float> conservative_csi_groups(const std::vector<double>& h,std::size_t width) {
    require(width>0 && !h.empty(),"csi_empty_measurement");std::vector<float> result;
    for(std::size_t i=0;i<h.size();i+=width) {
        double minimum=std::numeric_limits<double>::infinity();
        for(std::size_t k=i;k<std::min(i+width,h.size());++k) {require(h[k]>=0&&std::isfinite(h[k]),"csi_invalid_channel_gain");minimum=std::min(minimum,h[k]);}
        float value=static_cast<float>(minimum);
        if(value>minimum)value=std::nextafter(value,0.0f);
        require(std::isfinite(value),"csi_channel_overflow");result.push_back(value);
    }return result;
}
std::vector<double> feedback_solver_gains(const DownlinkCsiFeedback& f,const CsiTxReference& r,
    const CsiFeedbackConfig& c,std::uint64_t frame,std::uint64_t plan,double tx_gain,double now,double scale) {
    validate_feedback(f);validate_csi_feedback_config(c,f.probe.fft_size);
    require(c.source==CommunicationCsiSource::DownlinkFeedback,"csi_unselected_source");
    require(f.probe.token==r.probe.token&&f.probe.waveform_id==r.probe.waveform_id&&
        f.probe.fft_size==r.probe.fft_size&&f.probe.group_size==r.probe.group_size,"csi_probe_identity_mismatch");
    require(f.probe.plan_id==r.probe.plan_id,"csi_plan_mismatch");
    if (!c.use_transmitted_profile)
        require(r.actual_plan_id==r.probe.plan_id&&plan==r.actual_plan_id,"csi_plan_mismatch");
    require(frame>=r.air_frame&&frame-r.air_frame<=c.max_age_frames&&now>=r.sent_steady_ms&&
        now-r.sent_steady_ms<=c.max_age_ms&&f.ue_processing_ms<=c.max_age_ms,"csi_expired");
    require(std::isfinite(tx_gain)&&tx_gain==r.tx_gain_db,"csi_tx_gain_changed");
    require(r.reference_scale>0&&std::isfinite(r.reference_scale)&&scale>0&&std::isfinite(scale),"csi_invalid_tx_scale");
    std::vector<double> h(f.probe.fft_size);
    const double factor=(scale/r.reference_scale)*(scale/r.reference_scale)/f.noise_power;
    for(std::size_t k=0;k<h.size();++k) {h[k]=f.group_power_gains[k/f.probe.group_size]*factor;require(std::isfinite(h[k]),"csi_scaled_gain_overflow");}
    return h;
}
} // namespace openisac::power_control
