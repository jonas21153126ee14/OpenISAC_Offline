#ifndef OPENISAC_CPU_AFFINITY_HPP
#define OPENISAC_CPU_AFFINITY_HPP

// Independent of UHD/YAML so topology and Linux inheritance can be tested
// without a radio. Initialize once, on main, before creating any threads.
#include <algorithm>
#include <cerrno>
#include <cstring>
#include <fstream>
#include <iostream>
#include <map>
#include <mutex>
#include <optional>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>
#if defined(__linux__)
#include <sched.h>
#include <sys/syscall.h>
#include <unistd.h>
#endif

namespace openisac::cpu {

using CpuList = std::vector<int>;
enum class Mode { Auto, Manual };

struct Options {
    Mode mode = Mode::Auto;
    int reserved_physical_cores = 2;
    bool isolate_bs_modulation = false;
    bool log_default_thread_bindings = true;
};

inline Options resolve_options(const std::string& yaml_mode, int reserved,
                               const char* environment_override) {
    const std::string mode = environment_override ? environment_override : yaml_mode;
    if (mode != "auto" && mode != "manual") {
        throw std::runtime_error("CPU affinity mode must be auto or manual (OPENISAC_CPU_AFFINITY overrides cpu_cores.affinity_mode)");
    }
    if (reserved < 0) {
        throw std::runtime_error("cpu_cores.reserved_physical_cores must be non-negative");
    }
    return {mode == "auto" ? Mode::Auto : Mode::Manual, reserved};
}

inline std::string format(const CpuList& cpus) {
    std::ostringstream out;
    for (size_t i = 0; i < cpus.size(); ++i) {
        if (i) out << ',';
        out << cpus[i];
    }
    return cpus.empty() ? "none" : out.str();
}

inline CpuList parse_cpu_list(const std::string& text) {
    CpuList cpus;
    std::istringstream input(text);
    std::string item;
    while (std::getline(input, item, ',')) {
        std::istringstream range(item);
        int first = -1, last = -1;
        if (!(range >> first) || first < 0) throw std::runtime_error("Invalid CPU topology list: " + text);
        last = first;
        range >> std::ws;
        if (range.peek() == '-') {
            range.get();
            if (!(range >> last) || last < first) throw std::runtime_error("Invalid CPU topology range: " + text);
        }
        range >> std::ws;
        if (!range.eof() || last > 1048575) throw std::runtime_error("Invalid CPU topology list: " + text);
        for (int cpu = first; cpu <= last; ++cpu) cpus.push_back(cpu);
    }
    std::sort(cpus.begin(), cpus.end());
    if (cpus.empty() || std::adjacent_find(cpus.begin(), cpus.end()) != cpus.end()) {
        throw std::runtime_error("Empty or duplicate CPU topology list: " + text);
    }
    return cpus;
}

struct Plan {
    Options options;
    CpuList allowed;
    CpuList reserved;
    CpuList application;
    CpuList background;
    CpuList modulation;
    size_t application_physical_cores = 0;
    size_t worker_count = 1;
};

inline Plan make_plan(CpuList allowed, const std::vector<CpuList>& physical_groups,
                      Options options) {
    std::sort(allowed.begin(), allowed.end());
    if (allowed.empty() || allowed.front() < 0 ||
        std::adjacent_find(allowed.begin(), allowed.end()) != allowed.end()) {
        throw std::runtime_error("Invalid or empty startup CPU affinity");
    }
    if (options.reserved_physical_cores < 0) throw std::runtime_error("Negative reserved CPU count");
    Plan plan;
    plan.options = options;
    plan.allowed = allowed;
    plan.application = allowed;
    plan.background = allowed;
    if (options.mode == Mode::Manual) return plan;

    std::vector<CpuList> groups;
    std::set<int> seen;
    for (const auto& group : physical_groups) {
        CpuList permitted;
        for (int cpu : group) {
            if (!std::binary_search(allowed.begin(), allowed.end(), cpu)) continue;
            if (!seen.insert(cpu).second) throw std::runtime_error("Overlapping physical CPU topology groups");
            permitted.push_back(cpu);
        }
        if (!permitted.empty()) {
            std::sort(permitted.begin(), permitted.end());
            groups.push_back(std::move(permitted));
        }
    }
    if (seen.size() != allowed.size()) throw std::runtime_error("Incomplete physical CPU topology");
    std::sort(groups.begin(), groups.end());
    if (static_cast<size_t>(options.reserved_physical_cores) >= groups.size()) {
        throw std::runtime_error("CPU reservation leaves no application cores: allowed_physical=" +
            std::to_string(groups.size()) + ", reserved_physical_cores=" +
            std::to_string(options.reserved_physical_cores) +
            "; reduce cpu_cores.reserved_physical_cores or expand the launch cpuset");
    }
    plan.application.clear();
    for (size_t i = 0; i < groups.size(); ++i) {
        auto& destination = i < static_cast<size_t>(options.reserved_physical_cores)
            ? plan.reserved : plan.application;
        destination.insert(destination.end(), groups[i].begin(), groups[i].end());
    }
    std::sort(plan.reserved.begin(), plan.reserved.end());
    std::sort(plan.application.begin(), plan.application.end());
    plan.application_physical_cores = groups.size() - options.reserved_physical_cores;
    plan.worker_count = std::clamp<size_t>(plan.application_physical_cores / 4, 1, 4);
    plan.background = plan.application;
    // Keep at least two other physical cores for radio I/O, sensing and the
    // optimizer. Reserve the entire SMT group against competing background
    // work, but run the single modulation thread on just its first logical CPU.
    if (options.isolate_bs_modulation && plan.application_physical_cores >= 3) {
        const auto& group = groups[options.reserved_physical_cores];
        plan.modulation = {group.front()};
        plan.background.clear();
        for (int cpu : plan.application)
            if (!std::binary_search(group.begin(), group.end(), cpu)) plan.background.push_back(cpu);
    }
    return plan;
}

inline CpuList current_affinity() {
#if defined(__linux__)
    // sched_getaffinity requires space for the kernel mask, which may exceed
    // CPU_SETSIZE even when only a few CPUs are allowed to this process.
    for (size_t words = 16; words <= 16384; words *= 2) {
        std::vector<unsigned long> storage(words, 0);
        const size_t bytes = storage.size() * sizeof(unsigned long);
        auto* mask = reinterpret_cast<cpu_set_t*>(storage.data());
        if (::sched_getaffinity(0, bytes, mask) == 0) {
            CpuList cpus;
            for (size_t i = 0; i < bytes * 8; ++i) {
                if (CPU_ISSET_S(i, bytes, mask)) cpus.push_back(static_cast<int>(i));
            }
            if (cpus.empty()) throw std::runtime_error("Empty Linux CPU affinity");
            return cpus;
        }
        if (errno != EINVAL) throw std::runtime_error("sched_getaffinity: " + std::string(std::strerror(errno)));
    }
    throw std::runtime_error("Linux CPU affinity mask exceeds supported size");
#else
    throw std::runtime_error("Automatic CPU affinity requires Linux");
#endif
}

inline void set_affinity(const CpuList& cpus) {
#if defined(__linux__)
    if (cpus.empty() || cpus.front() < 0) throw std::runtime_error("Cannot apply empty/invalid CPU affinity");
    const int largest = *std::max_element(cpus.begin(), cpus.end());
    const size_t bits_per_word = sizeof(unsigned long) * 8;
    std::vector<unsigned long> storage(static_cast<size_t>(largest) / bits_per_word + 1, 0);
    const size_t bytes = storage.size() * sizeof(unsigned long);
    auto* mask = reinterpret_cast<cpu_set_t*>(storage.data());
    for (int cpu : cpus) {
        if (cpu < 0) throw std::runtime_error("Negative CPU ID");
        CPU_SET_S(cpu, bytes, mask);
    }
    if (::sched_setaffinity(0, bytes, mask) != 0) {
        throw std::runtime_error("sched_setaffinity(" + format(cpus) + "): " + std::strerror(errno));
    }
    if (current_affinity() != cpus) throw std::runtime_error("CPU affinity readback differs from requested mask");
#else
    (void)cpus;
    throw std::runtime_error("Automatic CPU affinity requires Linux");
#endif
}

inline std::vector<CpuList> discover_topology(const CpuList& allowed,
    const std::string& root = "/sys/devices/system/cpu") {
    // thread_siblings_list identifies actual SMT groups, including systems
    // where core_id alone is not unique across sockets/dies.
    std::map<CpuList, bool> unique;
    for (int cpu : allowed) {
        const auto path = root + "/cpu" + std::to_string(cpu) + "/topology/thread_siblings_list";
        std::ifstream input(path);
        std::string line;
        if (!input || !std::getline(input, line)) throw std::runtime_error("Cannot read physical CPU topology: " + path);
        auto siblings = parse_cpu_list(line);
        if (!std::binary_search(siblings.begin(), siblings.end(), cpu)) throw std::runtime_error("Inconsistent physical CPU topology: " + path);
        unique.emplace(std::move(siblings), true);
    }
    std::vector<CpuList> groups;
    for (const auto& entry : unique) groups.push_back(entry.first);
    return groups;
}

struct Runtime {
    bool initialized = false;
    Plan plan;
};

inline Runtime& runtime() {
    static Runtime instance;
    return instance;
}

inline void initialize(Options options) {
#if !defined(__linux__)
    if (options.mode == Mode::Manual) {
        // Retain the existing UHD affinity implementation on platforms without
        // Linux topology/affinity APIs. Automatic reservation is Linux-only.
        std::cerr << "[CPU affinity] mode=manual using platform UHD affinity\n";
        return;
    }
#endif
    auto& state = runtime();
    if (state.initialized) throw std::runtime_error("CPU affinity already initialized");
    const auto allowed = current_affinity();
    auto plan = make_plan(allowed, options.mode == Mode::Auto ? discover_topology(allowed)
                                                           : std::vector<CpuList>{}, options);
    // Libraries create workers before application thread binding; ensure they
    // inherit the background mask rather than competing with BS modulation.
    set_affinity(plan.background);
    state.plan = std::move(plan);
    state.initialized = true;
    std::cerr << "[CPU affinity] mode=" << (options.mode == Mode::Auto ? "auto" : "manual")
              << " allowed=" << format(allowed)
              << " reserved=" << format(state.plan.reserved)
              << " application=" << format(state.plan.application)
              << " actual=" << format(current_affinity());
    if (options.mode == Mode::Auto) {
        std::cerr << " reserved_physical_cores=" << options.reserved_physical_cores
                  << " application_physical_cores=" << state.plan.application_physical_cores;
        std::cerr << " modulation=" << format(state.plan.modulation)
                  << " background=" << format(state.plan.background);
    }
    std::cerr << '\n';
}

inline bool automatic() {
    return runtime().initialized && runtime().plan.options.mode == Mode::Auto;
}

// false means no dedicated single-core pin, not that the inherited mask was
// left untouched. Unbound workers MUST restore the startup/application mask.
inline bool bind(std::optional<size_t> core, const char* role) {
    const auto& state = runtime();
    if (!state.initialized) throw std::runtime_error("CPU affinity must be initialized before binding threads");
    const bool pin = !automatic() && core.has_value();
    const auto& default_mask = automatic() ? state.plan.background : state.plan.application;
    CpuList requested = default_mask;
    if (automatic() && role && std::strcmp(role, "bs_modulation") == 0 && !state.plan.modulation.empty())
        requested = state.plan.modulation;
    std::string warning;
    if (pin) {
        if (*core > static_cast<size_t>(state.plan.allowed.back()) ||
            !std::binary_search(state.plan.allowed.begin(), state.plan.allowed.end(), static_cast<int>(*core))) {
            warning = " configured CPU " + std::to_string(*core) + " is outside startup affinity; using application mask";
        } else {
            requested = {static_cast<int>(*core)};
        }
    }
    try {
        set_affinity(requested);
    } catch (const std::exception& error) {
        warning = std::string(" ") + error.what() + "; restoring application mask";
        set_affinity(default_mask); // fail closed if even the fallback is unavailable
    }
    if (!state.plan.options.log_default_thread_bindings &&
        !pin && warning.empty() && requested == default_mask) {
        return false;
    }
    static std::mutex log_mutex;
    std::lock_guard<std::mutex> lock(log_mutex);
    std::cerr << "[CPU affinity] role=" << role;
#if defined(__linux__)
    std::cerr << " tid=" << ::syscall(SYS_gettid);
#endif
    std::cerr << " actual=" << format(current_affinity());
    if (!warning.empty()) std::cerr << " WARNING:" << warning;
    std::cerr << '\n';
    return pin && warning.empty();
}

} // namespace openisac::cpu
#endif
