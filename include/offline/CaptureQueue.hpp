#pragma once

#include <atomic>
#include <algorithm>
#include <cstddef>
#include <limits>
#include <optional>
#include <stdexcept>
#include <utility>
#include <vector>

namespace openisac::offline {

/**
 * Fixed-capacity multi-producer/single-consumer queue.
 *
 * Storage is allocated by the constructor. try_push() and try_pop() never
 * wait for another producer and never grow the queue. Producers reserve
 * distinct slots with CAS, then publish each slot independently. Only the
 * consumer must remain single-threaded. A reserved, unpublished head makes
 * try_pop() return false; it does not prevent other producers from pushing.
 */
template <typename T>
class CaptureQueue final {
public:
    explicit CaptureQueue(std::size_t capacity)
        : slots_(checked_storage_size(capacity)), capacity_(capacity) {
        for (std::size_t i = 0; i < slots_.size(); ++i) {
            slots_[i].sequence.store(i, std::memory_order_relaxed);
        }
    }

    bool try_push(T&& value) noexcept {
        std::size_t write = write_index_.load(std::memory_order_relaxed);
        for (;;) {
            // Count reservations as occupied slots, including a producer
            // descheduled before publishing. Failure means actual capacity
            // exhaustion, never failure to acquire a producer spin lock.
            const std::size_t read = read_index_.load(std::memory_order_acquire);
            if (write - read >= capacity_) {
                // A competing producer/consumer may have advanced past the
                // cached ticket. Refresh before deciding the queue is full.
                const auto latest = write_index_.load(std::memory_order_relaxed);
                if (latest != write) { write = latest; continue; }
                return false;
            }
            auto& slot = slots_[write % slots_.size()];
            if (slot.sequence.load(std::memory_order_acquire) != write) {
                write = write_index_.load(std::memory_order_relaxed);
                continue;
            }
            if (write_index_.compare_exchange_weak(
                    write, write + 1, std::memory_order_relaxed)) {
                slot.value.emplace(std::move(value));
                slot.sequence.store(write + 1, std::memory_order_release);
                return true;
            }
        }
    }

    bool try_pop(T& value) noexcept {
        const std::size_t read = read_index_.load(std::memory_order_relaxed);
        auto& slot = slots_[read % slots_.size()];
        if (slot.sequence.load(std::memory_order_acquire) != read + 1) {
            return false;
        }
        value = std::move(*slot.value);
        slot.value.reset();
        slot.sequence.store(read + slots_.size(), std::memory_order_release);
        read_index_.store(read + 1, std::memory_order_release);
        return true;
    }

    bool empty() const noexcept {
        return read_index_.load(std::memory_order_acquire) ==
               write_index_.load(std::memory_order_acquire);
    }

    std::size_t size() const noexcept {
        const std::size_t read = read_index_.load(std::memory_order_acquire);
        const std::size_t write = write_index_.load(std::memory_order_acquire);
        return std::min(write - read, capacity_);
    }

    std::size_t capacity() const noexcept {
        return capacity_;
    }

    CaptureQueue(const CaptureQueue&) = delete;
    CaptureQueue& operator=(const CaptureQueue&) = delete;

private:
    static std::size_t checked_storage_size(std::size_t capacity) {
        if (capacity == 0 || capacity == std::numeric_limits<std::size_t>::max()) {
            throw std::invalid_argument("CaptureQueue capacity must be >= 1 and < SIZE_MAX");
        }
        return capacity + 1;
    }

    struct Slot {
        std::atomic<std::size_t> sequence{0};
        std::optional<T> value;
    };
    std::vector<Slot> slots_;
    const std::size_t capacity_;
    alignas(64) std::atomic<std::size_t> write_index_{0};
    alignas(64) std::atomic<std::size_t> read_index_{0};
};

}  // namespace openisac::offline
