#include "power_control/Phase1Modem.hpp"
#include "power_control/Phase4PlanProtocol.hpp"

#include <algorithm>
#include <cmath>
#include <exception>
#include <iostream>
#include <stdexcept>
#include <string>

namespace pc = openisac::power_control;

namespace {

int failures = 0;
std::size_t checks = 0;

void check(bool condition, const std::string& message) {
    ++checks;
    if (!condition) {
        ++failures;
        std::cerr << "FAIL: " << message << '\n';
    }
}

template <typename Exception, typename Function>
void check_throws(Function&& function, const std::string& message) {
    ++checks;
    try {
        function();
    } catch (const Exception&) {
        return;
    } catch (const std::exception& error) {
        ++failures;
        std::cerr << "FAIL: " << message
                  << " (wrong exception: " << error.what() << ")\n";
        return;
    }
    ++failures;
    std::cerr << "FAIL: " << message << " (no exception)\n";
}

pc::AllocationPlan make_plan(std::size_t count = 64) {
    pc::AllocationPlan plan;
    plan.plan_id = 4001;
    plan.activation_frame = 120;
    plan.sensing_mode = pc::SensingFilterMode::MatchedFilter;
    plan.constellation_ids.assign(count, pc::ConstellationId::Qam256);
    plan.power_linear.assign(count, 1.0);
    plan.average_power = 1.0;
    plan.peak_power = 2.0;
    plan.minimum_average_rate = 8.0;
    plan.ber_threshold = 1.0e-4;
    plan.coherent_symbols = 16;
    return plan;
}

void test_wire_protocol() {
    const auto plan = make_plan();
    const auto tag = pc::allocation_plan_tag(plan);
    const auto bytes = pc::make_phase4_plan_announcement(plan, tag);
    check(pc::looks_like_phase4_message(bytes.data(), bytes.size()), "announcement magic is detectable");
    check(bytes.size() == 68 + 5 * 64, "announcement uses compact five-byte entries");
    const auto decoded = pc::parse_phase4_message(bytes.data(), bytes.size(), 64);
    check(decoded.type == pc::Phase4MessageType::PlanAnnouncement, "announcement type round trips");
    check(decoded.plan_tag == tag, "announcement tag round trips");
    check(decoded.plan.has_value(), "announcement contains a plan");
    if (decoded.plan.has_value()) {
        check(decoded.plan->plan_id == plan.plan_id, "plan id round trips");
        check(decoded.plan->activation_frame == plan.activation_frame, "activation frame round trips");
        check(decoded.plan->constellation_ids == plan.constellation_ids, "constellations round trip");
        check(std::all_of(decoded.plan->power_linear.begin(), decoded.plan->power_linear.end(), [](double value) {
            return std::abs(value - 1.0) < 1.0e-6;
        }), "float32 power entries round trip");
    }

    const auto ack_bytes = pc::make_phase4_plan_acknowledgement(
        plan.plan_id, plan.activation_frame, tag);
    const auto ack = pc::parse_phase4_message(
        ack_bytes.data(), ack_bytes.size(), 64);
    check(ack.type == pc::Phase4MessageType::PlanAcknowledgement, "ACK type round trips");
    check(!ack.plan.has_value(), "ACK carries no allocation array");

    auto corrupt = bytes;
    corrupt[4] = 99;
    check_throws<std::invalid_argument>(
        [&] { (void)pc::parse_phase4_message(corrupt.data(), corrupt.size(), 64); },
        "unsupported protocol version is rejected");
    check_throws<std::invalid_argument>(
        [&] { (void)pc::parse_phase4_message(bytes.data(), bytes.size(), 63); },
        "FFT size mismatch is rejected");
}

void test_bs_ue_handshake() {
    pc::Phase4RuntimeConfig config;
    config.enabled = true;
    config.announcement_interval_frames = 4;
    config.maximum_announcement_retries = 3;
    pc::Phase4BsPlanController bs(config);
    pc::Phase4UePlanController ue(64);
    const auto plan = make_plan();

    check(bs.stage_candidate(plan), "BS stages first candidate");
    check(!bs.stage_candidate(plan), "BS does not replace an outstanding candidate");
    const auto first = bs.announcement_if_due(100);
    check(first.has_value(), "BS announces immediately");
    check(!bs.announcement_if_due(103).has_value(), "announcement interval is enforced");
    const auto repeated = bs.announcement_if_due(104);
    check(repeated.has_value(), "BS repeats an unacknowledged plan");

    const auto announcement = pc::parse_phase4_message(
        first->data(), first->size(), 64);
    const auto ack_bytes = ue.accept_announcement(announcement);
    check(ue.pending_plan().has_value(), "UE stages announced plan");
    const auto ack = pc::parse_phase4_message(
        ack_bytes.data(), ack_bytes.size(), 64);
    check(bs.accept_acknowledgement(ack), "BS accepts matching UE ACK");
    check(!bs.tx_plan(119).has_value(), "BS waits for activation lower bound");
    const auto active = bs.tx_plan(120);
    check(active.has_value() && active->plan_id == plan.plan_id, "BS activates acknowledged plan");
    check(!bs.pending_plan().has_value(), "BS clears activated pending plan");

    const auto tag = pc::allocation_plan_tag(plan);
    check(!ue.select_plan(static_cast<std::uint8_t>(tag + 1), true).has_value(), "UE rejects unknown plan tag");
    const auto selected = ue.select_plan(tag, true);
    check(selected.has_value() && selected->plan_id == plan.plan_id, "first tagged packet activates UE plan");
    check(ue.active_plan().has_value(), "UE retains active plan");

    auto wrong_ack = ack;
    wrong_ack.plan_id += 1;
    check(!bs.accept_acknowledgement(wrong_ack), "BS rejects stale ACK");
}

}  // namespace

int main() {
    test_wire_protocol();
    test_bs_ue_handshake();
    std::cout << "Power_Control_Phase4: " << checks
              << " checks, " << failures << " failures\n";
    return failures == 0 ? 0 : 1;
}
