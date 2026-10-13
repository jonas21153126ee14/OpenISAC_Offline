#include "CpuAffinity.hpp"
#include <functional>
#include <thread>

using namespace openisac::cpu;

namespace {
void check(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}
void rejects(const std::function<void()>& fn, const char* message) {
    try { fn(); } catch (const std::exception&) { return; }
    throw std::runtime_error(message);
}

void planning_tests() {
    const std::vector<CpuList> smt = {{3, 11}, {0, 8}, {2, 10}, {1, 9}};
    auto p = make_plan({0, 1, 2, 3, 8, 9, 10, 11}, smt, {});
    check(p.reserved == CpuList({0, 1, 8, 9}), "Reservation must include both SMT siblings");
    check(p.application == CpuList({2, 3, 10, 11}), "Application must exclude reserved cores");
    check(p.application_physical_cores == 2 && p.worker_count == 1, "Count physical, not logical CPUs");
    p = make_plan({3, 8, 10, 11}, smt, {});
    check(p.reserved == CpuList({3, 8, 11}) && p.application == CpuList({10}),
          "Sparse/partial SMT cpuset must use minimum permitted logical CPU ordering");
    check(p.allowed == CpuList({3, 8, 10, 11}), "Must not widen externally restricted affinity");
    p = make_plan({2, 10, 2000, 3000}, {{3000}, {2000}, {2, 10}}, {Mode::Auto, 1});
    check(p.application == CpuList({2000, 3000}), "Do not assume CPU IDs are dense or below CPU_SETSIZE");
    p = make_plan({2}, {}, {Mode::Manual, 2});
    check(p.application == CpuList({2}) && p.reserved.empty(), "Manual requires no topology or reservation");
    p = make_plan({0,1,2,3,4,8,9,10,11,12}, {{0,8},{1,9},{2,10},{3,11},{4,12}}, {Mode::Auto,2,true});
    check(p.modulation == CpuList({2}) && p.background == CpuList({3,4,11,12}),
          "BS modulation must exclude its entire SMT group from background work");
    check(p.reserved == CpuList({0,1,8,9}), "BS isolation must preserve system reservation");
    p = make_plan({0,1,2}, {{0},{1},{2}}, {Mode::Auto,1,true});
    check(p.modulation.empty() && p.background == p.application, "Small CPU budgets must retain a shared pool");
    p = make_plan({0,1,2}, {}, {Mode::Manual,2,true});
    check(p.modulation.empty() && p.background == p.allowed, "BS manual mode must not reserve extra CPUs");
    for (int n : {1, 3, 4, 7, 8, 12, 16, 32}) {
        CpuList allowed;
        std::vector<CpuList> groups;
        for (int i = 0; i < n + 2; ++i) { allowed.push_back(i); groups.push_back({i}); }
        p = make_plan(allowed, groups, {});
        check(p.worker_count == std::clamp<size_t>(n / 4, 1, 4), "Automatic worker budget");
    }
    p = make_plan({5}, {{5, 7}}, {Mode::Auto, 0});
    check(p.application == CpuList({5}) && p.reserved.empty(), "Explicit zero reservation");
    rejects([] { make_plan({0, 1}, {{0}, {1}}, {}); }, "Must reject exhausted CPU budget");
    rejects([] { make_plan({0, 1, 2}, {{0}, {1}}, {}); }, "Must reject incomplete topology");
    rejects([] { make_plan({0, 1, 2}, {{0, 1}, {1, 2}}, {}); }, "Must reject inconsistent topology");
    rejects([] { make_plan({}, {}, {}); }, "Must reject empty affinity");
    rejects([] { make_plan({0, 0}, {{0}}, {}); }, "Must reject duplicate CPU IDs");
    rejects([] { discover_topology({0}, "/nonexistent-openisac-topology"); }, "Missing topology must fail");
    check(resolve_options("auto", 2, "manual").mode == Mode::Manual, "Environment manual overrides YAML auto");
    check(resolve_options("manual", 2, "auto").mode == Mode::Auto, "Environment auto overrides YAML manual");
    check(resolve_options("manual", 2, nullptr).mode == Mode::Manual, "Manual YAML");
    check(resolve_options("auto", 2, nullptr).mode == Mode::Auto, "Default auto YAML");
    rejects([] { resolve_options("wrong", 2, nullptr); }, "Invalid YAML mode must fail");
    rejects([] { resolve_options("auto", 2, ""); }, "Empty override must fail");
    rejects([] { resolve_options("auto", -1, nullptr); }, "Negative reservation must fail");
    check(parse_cpu_list("0-2,8,10-11\n") == CpuList({0, 1, 2, 8, 10, 11}), "Topology range parser");
    for (const std::string bad : {"", "-1", "2-1", "0,0", "0junk", "1-", "1,,2"}) {
        rejects([&] { parse_cpu_list(bad); }, "Invalid topology list must fail");
    }
}

#if defined(__linux__)
void linux_test(Mode mode, bool bs = false) {
    const auto original = current_affinity();
    const auto groups = discover_topology(original);
    // The pure tests cover the default two-core exhaustion error. Permit this
    // inheritance test to run even on a one-core CI runner.
    const int reserve = std::min<int>(2, static_cast<int>(groups.size()) - 1);
    initialize({mode, reserve, bs});
    const auto application = runtime().plan.application;
    const auto background = runtime().plan.background;
    check(current_affinity() == background, "Main mask was not applied before child creation");
    CpuList inherited, grandchild_inherited, restored, explicitly_bound, invalid_fallback;
    bool dedicated = true;
    std::exception_ptr thread_error;
    std::thread parent([&] {
        try {
            inherited = current_affinity();
            set_affinity({application.front()});
            std::thread child([&] {
                try {
                    grandchild_inherited = current_affinity();
                    dedicated = openisac::cpu::bind(std::nullopt, "test_unbound");
                    restored = current_affinity();
                    openisac::cpu::bind(static_cast<size_t>(original.front()), "test_explicit");
                    explicitly_bound = current_affinity();
                    openisac::cpu::bind(static_cast<size_t>(original.back()) + 100, "test_invalid");
                    invalid_fallback = current_affinity();
                } catch (...) { thread_error = std::current_exception(); }
            });
            child.join();
        } catch (...) { thread_error = std::current_exception(); }
    });
    parent.join();
    if (thread_error) std::rethrow_exception(thread_error);
    check(inherited == background, "Background thread inherited the wrong mask");
    check(grandchild_inherited == CpuList({application.front()}), "Negative control did not reproduce inherited single-core restriction");
    check(!dedicated && restored == background, "Unbound worker did not restore background CPUs");
    check(explicitly_bound == (mode == Mode::Auto ? background : CpuList({original.front()})),
          "Auto must ignore explicit IDs; manual must honor them");
    check(invalid_fallback == background, "Invalid CPU fallback must restore allowed background CPUs");
    if (bs && !runtime().plan.modulation.empty()) {
        std::thread mod([&] {
            openisac::cpu::bind(std::nullopt, "bs_modulation");
            restored = current_affinity();
        });
        mod.join();
        check(restored == runtime().plan.modulation, "BS modulation role was not pinned");
    }
    for (int cpu : current_affinity()) {
        check(!std::binary_search(runtime().plan.reserved.begin(), runtime().plan.reserved.end(), cpu),
              "Auto leaked onto reserved CPU");
    }
    set_affinity(original);
}
#endif
} // namespace

int main(int argc, char** argv) {
    try {
        if (argc == 1) planning_tests();
#if defined(__linux__)
        else if (std::string(argv[1]) == "auto") linux_test(Mode::Auto);
        else if (std::string(argv[1]) == "manual") linux_test(Mode::Manual);
        else if (std::string(argv[1]) == "bs") linux_test(Mode::Auto, true);
#endif
        else throw std::runtime_error("Unknown test mode");
        std::cout << "CPU affinity tests PASS\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "CPU affinity tests FAIL: " << error.what() << '\n';
        return 1;
    }
}
