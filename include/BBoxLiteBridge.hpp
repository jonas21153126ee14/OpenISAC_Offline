#pragma once

#include <arpa/inet.h>
#include <netinet/in.h>
#include <poll.h>
#include <sys/socket.h>
#include <unistd.h>

#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cstdint>
#include <string>
#include <utility>

// Local, acknowledged bridge to TLKCore. A failed command never permits RF TX.
class BBoxLiteBridge {
public:
    using Clock = std::chrono::steady_clock;

    BBoxLiteBridge(std::string host, uint16_t port, uint32_t timeout_ms)
        : host_(std::move(host)), port_(port), timeout_(timeout_ms) {}

    bool set_mode_with_retry(bool tx) const {
        return set_mode_with_retry(tx, 2 * timeout_);
    }

    bool set_mode_with_retry(bool tx, Clock::duration budget) const {
        const auto deadline = Clock::now() + budget;
        for (int attempt = 0; attempt < 2; ++attempt) {
            const auto now = Clock::now();
            if (now >= deadline) return false;
            if (set_mode_until(tx, std::min(deadline, now + timeout_))) return true;
        }
        return false;
    }

    // Simulated radio time can advance much slower than host time.
    // Keep the RF deadline on its own clock; bound stalled TCP separately.
    template<class RadioSeconds>
    bool set_mode_simulated(bool tx, RadioSeconds now, double budget_s) const {
        const double limit = now() + budget_s;
        const double attempt_s = std::chrono::duration<double>(timeout_).count();
        for (int i = 0; i < 2; ++i) {
            const double start = now();
            if (start >= limit) break;
            const double deadline = std::min(start + attempt_s, limit);
            const bool acknowledged = set_mode_until(tx, Clock::now() + std::chrono::milliseconds(100));
            if (acknowledged && now() < deadline) return true;
        }
        return false;
    }

private:
    bool set_mode_until(bool tx, Clock::time_point deadline) const {
        const int fd = ::socket(AF_INET, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
        if (fd < 0) return false;
        const bool accepted = exchange(fd, tx, deadline);
        ::close(fd);
        return accepted;
    }

    static bool wait_for_socket(int fd, short events, Clock::time_point deadline) {
        pollfd socket{fd, events, 0};
        for (;;) {
            const auto remaining = deadline - Clock::now();
            if (remaining <= Clock::duration::zero()) return false;
            const auto seconds = std::chrono::duration_cast<std::chrono::seconds>(remaining);
            const auto nanos = std::chrono::duration_cast<std::chrono::nanoseconds>(remaining - seconds);
            const timespec timeout{static_cast<time_t>(seconds.count()), static_cast<long>(nanos.count())};
            const int ready = ::ppoll(&socket, 1, &timeout, nullptr);
            if (ready >= 0) return ready > 0 && (socket.revents & events) && Clock::now() < deadline;
            if (errno != EINTR) return false;
        }
        return false;
    }

    bool exchange(int fd, bool tx, Clock::time_point deadline) const {
        sockaddr_in address{};
        address.sin_family = AF_INET;
        address.sin_port = htons(port_);
        if (::inet_pton(AF_INET, host_.c_str(), &address.sin_addr) != 1) return false;
        if (::connect(fd, reinterpret_cast<sockaddr*>(&address), sizeof(address)) != 0) {
            if (errno != EINPROGRESS || !wait_for_socket(fd, POLLOUT, deadline)) return false;
            int error = 0;
            socklen_t length = sizeof(error);
            if (::getsockopt(fd, SOL_SOCKET, SO_ERROR, &error, &length) != 0 || error != 0)
                return false;
        }

        const char* request = tx ? "TX\n" : "RX\n";
        if (Clock::now() >= deadline || ::send(fd, request, 3, MSG_NOSIGNAL) != 3) return false;
        char response[3]{};
        size_t received = 0;
        while (received < sizeof(response)) {
            if (!wait_for_socket(fd, POLLIN, deadline)) return false;
            const auto count = ::recv(fd, response + received, sizeof(response) - received, 0);
            if (count <= 0) return false;
            received += static_cast<size_t>(count);
        }
        return Clock::now() < deadline &&
            response[0] == 'O' && response[1] == 'K' && response[2] == '\n';
    }

    std::string host_;
    uint16_t port_;
    std::chrono::milliseconds timeout_;
};
