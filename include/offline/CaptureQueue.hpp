#pragma once

#include <atomic>
#include <cstddef>
#include <optional>
#include <stdexcept>
#include <utility>
#include <vector>

namespace openisac::offline {

/**
 * Fixed-capacity single-producer/single-consumer queue.
 *
 * Storage is allocated by the constructor. try_push() and try_pop() never
 * block and never grow the queue. The producer and consumer must each remain
 * single-threaded.
 */
template <typename T>
class CaptureQueue final {
public:
    explicit CaptureQueue(std::size_t capacity)
        : slots_(checked_storage_size(capacity)), capacity_(capacity) {}

    bool try_push(T&& value) noexcept {
        const std::size_t write = write_index_.load(std::memory_order_relaxed);
        const std::size_t next = increment(write);
        if (next == read_index_.load(std::memory_order_acquire)) {
            return false;
        }
        slots_[write].emplace(std::move(value));
        write_index_.store(next, std::memory_order_release);
        return true;
    }

    bool try_pop(T& value) noexcept {
        const std::size_t read = read_index_.load(std::memory_order_relaxed);
        if (read == write_index_.load(std::memory_order_acquire)) {
            return false;
        }
        value = std::move(*slots_[read]);
        slots_[read].reset();
        read_index_.store(increment(read), std::memory_order_release);
        return true;
    }

    bool empty() const noexcept {
        return read_index_.load(std::memory_order_acquire) ==
               write_index_.load(std::memory_order_acquire);
    }

    std::size_t size() const noexcept {
        const std::size_t read = read_index_.load(std::memory_order_acquire);
        const std::size_t write = write_index_.load(std::memory_order_acquire);
        return write >= read ? write - read : slots_.size() - read + write;
    }

    std::size_t capacity() const noexcept {
        return capacity_;
    }

    CaptureQueue(const CaptureQueue&) = delete;
    CaptureQueue& operator=(const CaptureQueue&) = delete;

private:
    static std::size_t checked_storage_size(std::size_t capacity) {
        if (capacity == 0) {
            throw std::invalid_argument("CaptureQueue capacity must be >= 1");
        }
        return capacity + 1;
    }

    std::size_t increment(std::size_t value) const noexcept {
        ++value;
        return value == slots_.size() ? 0 : value;
    }

    std::vector<std::optional<T>> slots_;
    const std::size_t capacity_;
    alignas(64) std::atomic<std::size_t> write_index_{0};
    alignas(64) std::atomic<std::size_t> read_index_{0};
};

}  // namespace openisac::offline
