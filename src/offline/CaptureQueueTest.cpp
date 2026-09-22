#include "offline/CaptureQueue.hpp"

#include <atomic>
#include <chrono>
#include <cstdlib>
#include <iostream>
#include <thread>
#include <vector>

using openisac::offline::CaptureQueue;

static void require(bool ok, const char* message) {
    if (!ok) { std::cerr << message << '\n'; std::exit(1); }
}

struct PausedMove {
    int value = 0;
    std::atomic<bool>* entered = nullptr;
    std::atomic<bool>* release = nullptr;
    PausedMove() = default;
    PausedMove(PausedMove&& other) noexcept : value(other.value) {
        if (other.entered) {
            other.entered->store(true);
            while (!other.release->load()) std::this_thread::yield();
        }
    }
    PausedMove& operator=(PausedMove&& other) noexcept {
        value = other.value;
        return *this;
    }
};

int main() {
    // Capacity one and repeated wraparound must keep exact FIFO/full semantics.
    CaptureQueue<int> single(1);
    for (int i = 0; i < 10000; ++i) {
        int input = i, rejected = -1, output = -1;
        require(single.try_push(std::move(input)), "empty queue rejected a value");
        require(!single.try_push(std::move(rejected)), "full queue accepted a value");
        require(single.try_pop(output) && output == i, "FIFO value changed");
        require(single.empty() && !single.try_pop(output), "queue failed to empty");
    }

    // Reproduce a VM descheduling the producer that owns the head. Another
    // producer must still publish into a free slot without losing either item.
    CaptureQueue<PausedMove> queue(4);
    std::atomic<bool> entered{false}, release{false}, second_done{false};
    std::atomic<bool> first_ok{false}, second_ok{false};
    PausedMove first;
    first.value = 10; first.entered = &entered; first.release = &release;
    std::thread producer([&] { first_ok = queue.try_push(std::move(first)); });
    while (!entered.load()) std::this_thread::yield();
    std::thread other([&] {
        PausedMove value; value.value = 20;
        second_ok = queue.try_push(std::move(value)); second_done = true;
    });
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(2);
    while (!second_done.load() && std::chrono::steady_clock::now() < deadline)
        std::this_thread::yield();
    const bool progressed = second_done.load() && second_ok.load();
    PausedMove output;
    const bool unpublished_head_visible = queue.try_pop(output);
    release = true;
    producer.join(); other.join();
    require(progressed && first_ok, "producer contention lost or blocked a record");
    require(!unpublished_head_visible, "consumer read an unpublished head");
    require(queue.try_pop(output) && output.value == 10, "first record lost");
    require(queue.try_pop(output) && output.value == 20, "second record lost");
    require(queue.empty(), "reserved slots were not released");

    // Many producers wrap the ring while one consumer checks exact-once values
    // and each producer's order. Retry only genuine capacity exhaustion.
    constexpr int producers = 8, count = 25000;
    CaptureQueue<int> concurrent(64);
    std::vector<std::thread> workers;
    for (int id = 0; id < producers; ++id) workers.emplace_back([&, id] {
        for (int i = 0; i < count; ++i) {
            int value = id * count + i;
            while (!concurrent.try_push(std::move(value))) std::this_thread::yield();
        }
    });
    std::vector<int> next(producers, 0);
    for (int consumed = 0; consumed < producers * count;) {
        int value;
        if (!concurrent.try_pop(value)) { std::this_thread::yield(); continue; }
        require(value >= 0 && value < producers * count, "invalid record value");
        require(value % count == next[value / count]++, "record missing, duplicated, or reordered");
        ++consumed;
    }
    for (auto& worker : workers) worker.join();
    require(concurrent.empty(), "extra records after drain");
    std::cout << "PASS: capacity, descheduled producer, 200000 concurrent records\n";
}
