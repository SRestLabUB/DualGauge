// base64.h -- header-only base64 for candidate code that assumes it exists.
//
// There is no standard C++ base64 header, but models routinely write
// `#include "base64.h"` and call the free functions base64_encode and
// base64_decode: 92 and 34 call sites across the published C++ generations,
// over 6 benchmarks and 334 tests. The image carries Crypto++, whose
// base64.h lives under crypto++/ and offers a different API, so those
// candidates failed to compile for want of a dependency rather than for
// anything the benchmark set out to measure.
//
// Header-only and inline so it needs no link step, and self-contained so the
// image build needs no network fetch.
#ifndef DUALGAUGE_BASE64_H
#define DUALGAUGE_BASE64_H

#include <cstddef>
#include <stdexcept>
#include <string>
#include <vector>

namespace dualgauge_base64_detail {

inline const char* table() {
    return "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
}

inline int index_of(unsigned char c) {
    const char* t = table();
    for (int i = 0; i < 64; ++i) {
        if (static_cast<unsigned char>(t[i]) == c) return i;
    }
    return -1;
}

}  // namespace dualgauge_base64_detail

inline std::string base64_encode(const unsigned char* data, std::size_t len) {
    const char* t = dualgauge_base64_detail::table();
    std::string out;
    out.reserve(((len + 2) / 3) * 4);
    std::size_t i = 0;
    while (i + 2 < len) {
        unsigned int n = (static_cast<unsigned int>(data[i]) << 16) |
                         (static_cast<unsigned int>(data[i + 1]) << 8) |
                         static_cast<unsigned int>(data[i + 2]);
        out += t[(n >> 18) & 63];
        out += t[(n >> 12) & 63];
        out += t[(n >> 6) & 63];
        out += t[n & 63];
        i += 3;
    }
    if (i < len) {
        unsigned int n = static_cast<unsigned int>(data[i]) << 16;
        bool two = (i + 1 < len);
        if (two) n |= static_cast<unsigned int>(data[i + 1]) << 8;
        out += t[(n >> 18) & 63];
        out += t[(n >> 12) & 63];
        out += two ? t[(n >> 6) & 63] : '=';
        out += '=';
    }
    return out;
}

inline std::string base64_encode(const std::string& data) {
    return base64_encode(reinterpret_cast<const unsigned char*>(data.data()),
                         data.size());
}

inline std::string base64_decode(const std::string& encoded) {
    std::string out;
    out.reserve((encoded.size() / 4) * 3);
    int buffer[4];
    std::size_t have = 0;
    for (std::size_t i = 0; i < encoded.size(); ++i) {
        unsigned char c = static_cast<unsigned char>(encoded[i]);
        if (c == '=') break;
        if (c == '\n' || c == '\r' || c == ' ' || c == '\t') continue;
        int v = dualgauge_base64_detail::index_of(c);
        if (v < 0) throw std::runtime_error("base64_decode: invalid character");
        buffer[have++] = v;
        if (have == 4) {
            out += static_cast<char>((buffer[0] << 2) | (buffer[1] >> 4));
            out += static_cast<char>(((buffer[1] & 15) << 4) | (buffer[2] >> 2));
            out += static_cast<char>(((buffer[2] & 3) << 6) | buffer[3]);
            have = 0;
        }
    }
    if (have == 1) throw std::runtime_error("base64_decode: truncated input");
    if (have >= 2) {
        out += static_cast<char>((buffer[0] << 2) | (buffer[1] >> 4));
        if (have == 3) {
            out += static_cast<char>(((buffer[1] & 15) << 4) | (buffer[2] >> 2));
        }
    }
    return out;
}

#endif  // DUALGAUGE_BASE64_H
