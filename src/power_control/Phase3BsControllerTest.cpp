#include "power_control/Phase3BsController.hpp"
#include "power_control/Phase4PlanProtocol.hpp"

#include <algorithm>
#include <cmath>
#include <complex>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

bool close_to(double actual, double expected, double tolerance) {
    return std::abs(actual - expected) <= tolerance;
}

}  // namespace

int main() {
    try {
        openisac::power_control::Phase3BsConfig config;
        config.enabled = true;
        config.csi_ewma_alpha = 1.0;
        config.csi_min_observations = 1;
        config.update_interval_frames = 1;
        config.channel_gain_floor = 1.0e-6;
        config.normalize_mean_gain = true;
        config.target_mean_gain = 1.0;

        const std::vector<std::complex<float>> channel{
            {1.0e-4F, 0.0F},
            {1.0e-3F, 0.0F},
            {1.0e-1F, 0.0F},
            {2.0e-1F, 0.0F},
        };
        openisac::power_control::Phase3CsiAccumulator accumulator(
            config, channel.size());
        const auto snapshot = accumulator.ingest_channel_estimate(
            channel.data(), channel.size(), 17);
        require(snapshot.has_value(), "CSI snapshot was not emitted");
        require(
            snapshot->raw_minimum_gain < config.channel_gain_floor,
            "raw CSI telemetry was clamped by the optimizer floor");
        require(
            snapshot->raw_maximum_gain > snapshot->raw_minimum_gain,
            "raw CSI extrema lost frequency selectivity");
        require(
            close_to(snapshot->normalized_mean_gain, 1.0, 1.0e-12),
            "normalized CSI mean does not match its target");
        require(
            snapshot->minimum_gain > 0.0,
            "optimizer CSI floor was not applied");

        const std::vector<double> sensing_power{8.0, 8.0, 0.25, 0.25};
        openisac::power_control::Phase3CsiAccumulator sensing_accumulator(
            config, sensing_power.size());
        const auto sensing_snapshot = sensing_accumulator.ingest_power_gains(
            sensing_power.data(), sensing_power.size(), 19);
        require(
            sensing_snapshot.has_value(),
            "monostatic power snapshot was not emitted");

        config.use_monostatic_csi = true;
        config.joint_csi_max_age_frames = 4;
        config.activation_lead_frames = 2;
        config.optimizer.average_power = 2.0;
        config.optimizer.peak_power = 4.0;
        config.optimizer.minimum_average_rate = 2.0;
        config.optimizer.ber_threshold = 1.0e-2;
        // Keep QPSK feasible even at the floored deep-fade carrier. The old
        // fixture depended on an underestimated APSK BER threshold.
        config.optimizer.communication_noise = 1.0e-5;
        config.optimizer.bilevel_max_iterations = 40;
        config.optimizer.dual_search_rate_samples = 9;
        config.optimizer.dual_search_power_samples = 11;
        config.optimizer.dual_search_mf_rate_max = 20.0;
        const openisac::power_control::Phase3JointCsiSnapshot joint{
            *snapshot, *sensing_snapshot};
        const auto candidate =
            openisac::power_control::generate_phase3_plan_candidate(
                joint, config);
        require(
            candidate.sensing_csi.has_value(),
            "joint candidate lost monostatic CSI provenance");
        require(
            candidate.optimization.plan.activation_frame == 21,
            "joint candidate activation frame does not use newest CSI");
        require(
            candidate.channel_weighted_sensing_metric > 0.0,
            "joint sensing metric is invalid");

        auto standalone_config = config;
        standalone_config.standalone_monostatic = true;
        standalone_config.optimizer.minimum_average_rate = 6.0;
        const auto standalone = openisac::power_control::
            generate_phase3_standalone_monostatic_plan_candidate(
                *sensing_snapshot, standalone_config);
        require(
            standalone.standalone_monostatic,
            "standalone candidate lost its mode provenance");
        require(
            standalone.optimization.plan.activation_frame == 21,
            "standalone activation frame is incorrect");
        require(
            standalone.optimization.plan.minimum_average_rate == 6.0,
            "standalone candidate lost its constellation-rate constraint");
        require(
            standalone.optimization.achieved_average_rate >= 6.0,
            "standalone candidate violated its constellation-rate constraint");
        require(
            std::any_of(
                standalone.optimization.plan.constellation_ids.begin(),
                standalone.optimization.plan.constellation_ids.end(),
                [](const auto id) {
                    return id != openisac::power_control::ConstellationId::Qpsk;
                }),
            "standalone joint selection collapsed to all QPSK");
        const auto [minimum_power, maximum_power] = std::minmax_element(
            standalone.optimization.plan.power_linear.begin(),
            standalone.optimization.plan.power_linear.end());
        require(
            maximum_power != standalone.optimization.plan.power_linear.end() &&
                *maximum_power - *minimum_power > 1.0e-9,
            "standalone joint selection collapsed to fixed power");
        require(
            standalone.channel_weighted_sensing_metric > 0.0,
            "standalone sensing metric is invalid");
        std::cout << "standalone_rate="
                  << standalone.optimization.achieved_average_rate
                  << " constellation_counts=";
        bool wrote_count = false;
        for (const auto& constellation :
             openisac::power_control::constellation_catalog()) {
            const auto count = std::count(
                standalone.optimization.plan.constellation_ids.begin(),
                standalone.optimization.plan.constellation_ids.end(),
                constellation.id);
            if (count == 0) continue;
            if (wrote_count) std::cout << '|';
            std::cout << constellation.name << ':' << count;
            wrote_count = true;
        }
        std::cout << '\n';

        openisac::power_control::Phase4RuntimeConfig phase4_config;
        phase4_config.enabled = true;
        openisac::power_control::Phase4BsPlanController local_controller(
            phase4_config);
        require(
            local_controller.stage_local_candidate(
                standalone.optimization.plan),
            "standalone plan was not locally staged");
        require(
            !local_controller.announcement_if_due(20).has_value(),
            "standalone plan unexpectedly generated an announcement");
        require(
            !local_controller.tx_plan(20).has_value(),
            "standalone plan activated before its frame");
        require(
            local_controller.tx_plan(21).has_value(),
            "standalone plan did not activate locally");
        auto switched=config;
        switched.monostatic_only=true;
        openisac::power_control::configure_phase3_feedback_mode(switched,true);
        require(!openisac::power_control::uses_only_monostatic_csi(switched) &&
                switched.optimizer.enforce_communication_ber,"uplink must select communication CSI/BER");
        switched.optimizer.allowed_constellations={openisac::power_control::ConstellationId::Qpsk};
        switched.optimizer.minimum_average_rate=2;
        auto strong=joint;strong.communication.channel_power_gains.assign(4,1);
        const auto linked=openisac::power_control::generate_phase3_plan_candidate(strong,switched);
        require(linked.optimization.communication_ber_enforced,"joint BER disabled");
        auto deep=strong;deep.communication.channel_power_gains[0]=0;
        bool rejected=false;
        try{(void)openisac::power_control::generate_phase3_plan_candidate(deep,switched);}
        catch(const std::runtime_error&){rejected=true;}
        require(rejected,"joint mode ignored communication CSI deep fade");
        openisac::power_control::configure_phase3_feedback_mode(switched,false);
        const auto no_feedback=openisac::power_control::generate_phase3_standalone_monostatic_plan_candidate(strong.monostatic,switched);
        require(!no_feedback.optimization.communication_ber_enforced,"no-uplink mode still enforces BER");
        openisac::power_control::configure_phase3_receiver_window(switched,4,100);
        require(switched.optimizer.coherent_symbols==100,"receiver symbol count not propagated");
        require(switched.optimizer.coherent_variance_factor>.01 && switched.optimizer.coherent_variance_factor<.02,"Hamming effective coherent count");
        require(switched.receiver_noise_weights[0]>switched.receiver_noise_weights[2],"native FFT window alignment");
        switched.allocation_subcarriers={1,3};
        openisac::power_control::configure_phase3_feedback_mode(switched,true);
        strong.communication.channel_power_gains={0,1,0,1};
        auto mapped=openisac::power_control::generate_phase3_plan_candidate(strong,switched);
        require(mapped.optimization.plan.power_linear.size()==4,"payload plan not expanded for wire format");
        require(mapped.optimization.ber_minimum_power[0]==0 && mapped.optimization.ber_minimum_power[2]==0,"non-payload carriers consume BER budget");
        const double rf_before=mapped.reciprocal_filter_metric;
        openisac::power_control::apply_phase3_tx_reference_scale(mapped,switched,.5);
        require(close_to(mapped.reciprocal_filter_metric,rf_before*.25,1e-8),"TX backoff not reflected in sensing metric");
        {
            using namespace openisac::power_control;
            auto dl = switched;
            dl.communication_csi.source = CommunicationCsiSource::DownlinkFeedback;
            dl.optimizer.average_power = 1;
            dl.optimizer.peak_power = 2;
            auto probe = strong;
            auto& input = probe.communication;
            input.communication_source = dl.communication_csi.source;
            input.channel_power_gains = {0, 1000, 0, 1000};
            input.unit_scale_snr = input.channel_power_gains;
            auto first = generate_phase3_plan_candidate(probe, dl);
            require(check_one_shot_backoff(first, dl, 1.0), "strong probe failed BER");
            const auto& p = first.optimization.plan.power_linear;
            const auto weak = p[1] < p[3] ? 1u : 3u;
            const double target = (p[weak] + 1.5) / 2;
            const double threshold = required_symbol_snr(ConstellationId::Qpsk, dl.optimizer.ber_threshold);
            input.channel_power_gains[weak] = input.unit_scale_snr[weak] = 4 * threshold / target;
            auto trial = generate_phase3_plan_candidate(probe, dl);
            require(!check_one_shot_backoff(trial, dl, .5), "backoff violation accepted");
            require(close_to(trial.optimization.ber_minimum_power[weak], target, 1e-8),
                    "incorrect squared TX scale");
            input = trial.csi;
            auto retry = generate_phase3_plan_candidate(probe, dl);
            require(check_one_shot_backoff(retry, dl, .5), "reallocation failed BER");
            require(retry.optimization.ber_minimum_power[0] == 0 &&
                    retry.optimization.ber_minimum_power[2] == 0, "null bins included in BER");
            require(!check_one_shot_backoff(retry, dl, .1), "new, worse backoff not rechecked");
            require(check_one_shot_backoff(retry, dl, .5), "backoff compounded across retries");
        }
        auto weak_payload = strong;
        weak_payload.communication.channel_power_gains[3] = 0.0;
        std::string detail;
        try {
            (void)openisac::power_control::generate_phase3_plan_candidate(weak_payload, switched);
        } catch (const std::runtime_error& error) {
            detail = error.what();
        }
        require(detail.find("allocation_index=1") != std::string::npos &&
                detail.find("fft_bin=3, signed_bin=-1") != std::string::npos &&
                detail.find("min_required_power=") != std::string::npos,
                "BER failure did not report the native FFT bin and required power");
        std::cout << "PowerControlRuntimeUnit passed\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
