#pragma once

#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>

#include <cstdint>
#include <string>
#include <utility>

// Local, acknowledged bridge to TLKCore. A failed command never permits RF TX.
class BBoxLiteBridge {
public:
    BBoxLiteBridge(std::string host, uint16_t port, uint32_t timeout_ms)
        : host_(std::move(host)), port_(port), timeout_ms_(timeout_ms) {}

    bool set_mode(bool tx) const {
        const int fd = ::socket(AF_INET, SOCK_STREAM, 0);
        if (fd < 0) return false;
        const timeval tv{static_cast<time_t>(timeout_ms_ / 1000),
                         static_cast<suseconds_t>((timeout_ms_ % 1000) * 1000)};
        ::setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
        ::setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
        sockaddr_in address{};
        address.sin_family = AF_INET;
        address.sin_port = htons(port_);
        if (::inet_pton(AF_INET, host_.c_str(), &address.sin_addr) != 1 ||
            ::connect(fd, reinterpret_cast<sockaddr*>(&address), sizeof(address)) != 0) {
            ::close(fd);
            return false;
        }
        const char* request = tx ? "TX\n" : "RX\n";
        const bool sent = ::send(fd, request, 3, MSG_NOSIGNAL) == 3;
        char response[3]{};
        const bool accepted = sent && ::recv(fd, response, sizeof(response), MSG_WAITALL) == 3 &&
                              response[0] == 'O' && response[1] == 'K' && response[2] == '\n';
        ::close(fd);
        return accepted;
    }

private:
    std::string host_;
    uint16_t port_;
    uint32_t timeout_ms_;
};
