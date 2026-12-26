#include "sarix/frame.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdio>
#include <fstream>
#include <limits>
#include <stdexcept>

namespace sarix {
namespace {

[[noreturn]] void fail(const std::string& source, const std::string& msg) {
    throw std::runtime_error(source + ": " + msg);
}

struct Cursor {
    const std::vector<std::uint8_t>& data;
    std::size_t pos = 0;

    // Skip whitespace and '#' comments (PPM spec allows comments
    // wherever whitespace is allowed in the header / P3 body).
    void skip_space_and_comments() {
        while (pos < data.size()) {
            std::uint8_t c = data[pos];
            if (c == '#') {
                while (pos < data.size() && data[pos] != '\n') ++pos;
            } else if (std::isspace(c)) {
                ++pos;
            } else {
                break;
            }
        }
    }

    std::string next_token(const std::string& source, const char* what) {
        skip_space_and_comments();
        if (pos >= data.size()) fail(source, std::string("unexpected end of file reading ") + what);
        std::size_t start = pos;
        while (pos < data.size() && !std::isspace(data[pos]) && data[pos] != '#') ++pos;
        return std::string(reinterpret_cast<const char*>(&data[start]), pos - start);
    }

    long next_long(const std::string& source, const char* what) {
        std::string tok = next_token(source, what);
        try {
            std::size_t used = 0;
            long v = std::stol(tok, &used);
            if (used != tok.size()) fail(source, std::string("invalid number for ") + what + ": '" + tok + "'");
            return v;
        } catch (const std::invalid_argument&) {
            fail(source, std::string("invalid number for ") + what + ": '" + tok + "'");
        } catch (const std::out_of_range&) {
            fail(source, std::string("number out of range for ") + what + ": '" + tok + "'");
        }
    }
};

}  // namespace

Frame parse_ppm(const std::vector<std::uint8_t>& data, const std::string& source) {
    Cursor cur{data, 0};
    std::string magic = cur.next_token(source, "magic number");
    bool binary;
    if (magic == "P6") {
        binary = true;
    } else if (magic == "P3") {
        binary = false;
    } else {
        fail(source, "unsupported format '" + magic + "' (expected PPM P6 or P3)");
    }

    long w = cur.next_long(source, "width");
    long h = cur.next_long(source, "height");
    long maxval = cur.next_long(source, "maxval");

    if (w <= 0 || h <= 0) fail(source, "width/height must be positive");
    if (w > 32768 || h > 32768) fail(source, "width/height unreasonably large (>32768)");
    if (maxval <= 0 || maxval > 65535) fail(source, "maxval must be in 1..65535");
    // Only 8-bit samples are supported; 16-bit PPM (maxval > 255) is
    // rejected explicitly instead of being silently misread.
    if (maxval > 255) fail(source, "16-bit PPM (maxval > 255) not supported; convert to 8-bit first");

    Frame frame;
    frame.width = static_cast<int>(w);
    frame.height = static_cast<int>(h);
    std::size_t samples = frame.pixel_count() * 3;
    frame.rgb.resize(samples);

    auto scale = [maxval](long v) -> std::uint8_t {
        if (maxval == 255) return static_cast<std::uint8_t>(v);
        return static_cast<std::uint8_t>(std::lround(v * 255.0 / static_cast<double>(maxval)));
    };

    if (binary) {
        // Per spec, exactly one whitespace byte separates header from raster.
        if (cur.pos >= data.size() || !std::isspace(data[cur.pos]))
            fail(source, "missing whitespace before binary raster");
        ++cur.pos;
        if (data.size() - cur.pos < samples)
            fail(source, "truncated binary raster: expected " + std::to_string(samples) +
                             " bytes, got " + std::to_string(data.size() - cur.pos));
        for (std::size_t i = 0; i < samples; ++i) {
            long v = data[cur.pos + i];
            if (v > maxval) fail(source, "sample value exceeds maxval");
            frame.rgb[i] = scale(v);
        }
    } else {
        for (std::size_t i = 0; i < samples; ++i) {
            long v = cur.next_long(source, "pixel sample");
            if (v < 0 || v > maxval) fail(source, "sample value out of range 0..maxval");
            frame.rgb[i] = scale(v);
        }
    }
    return frame;
}

Frame load_ppm(const std::string& path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) throw std::runtime_error(path + ": cannot open file");
    std::vector<std::uint8_t> data((std::istreambuf_iterator<char>(in)),
                                    std::istreambuf_iterator<char>());
    if (data.empty()) throw std::runtime_error(path + ": empty file");
    return parse_ppm(data, path);
}

std::uint64_t frame_hash(const Frame& frame) {
    // FNV-1a 64-bit.
    std::uint64_t hash = 14695981039346656037ULL;
    auto mix = [&hash](std::uint8_t byte) {
        hash ^= byte;
        hash *= 1099511628211ULL;
    };
    for (int shift = 0; shift < 32; shift += 8) mix(static_cast<std::uint8_t>(frame.width >> shift));
    for (int shift = 0; shift < 32; shift += 8) mix(static_cast<std::uint8_t>(frame.height >> shift));
    for (std::uint8_t byte : frame.rgb) mix(byte);
    return hash;
}

std::uint64_t dhash(const Frame& frame) {
    // Box-average grayscale down to 9x8, then compare horizontal neighbours.
    double gray[8][9];
    for (int oy = 0; oy < 8; ++oy) {
        int y0 = oy * frame.height / 8;
        int y1 = std::max(y0 + 1, (oy + 1) * frame.height / 8);
        for (int ox = 0; ox < 9; ++ox) {
            int x0 = ox * frame.width / 9;
            int x1 = std::max(x0 + 1, (ox + 1) * frame.width / 9);
            double sum = 0.0;
            long count = 0;
            for (int y = y0; y < std::min(y1, frame.height); ++y) {
                for (int x = x0; x < std::min(x1, frame.width); ++x) {
                    const std::uint8_t* p = frame.pixel(x, y);
                    sum += 0.299 * p[0] + 0.587 * p[1] + 0.114 * p[2];
                    ++count;
                }
            }
            gray[oy][ox] = count ? sum / count : 0.0;
        }
    }
    std::uint64_t hash = 0;
    for (int y = 0; y < 8; ++y)
        for (int x = 0; x < 8; ++x) {
            hash <<= 1;
            if (gray[y][x] > gray[y][x + 1]) hash |= 1ULL;
        }
    return hash;
}

int hamming_distance(std::uint64_t a, std::uint64_t b) {
    return __builtin_popcountll(a ^ b);
}

DiffResult diff_frames(const Frame& a, const Frame& b, int threshold, int tile_size) {
    if (a.width != b.width || a.height != b.height)
        throw std::runtime_error("frame dimensions differ: " + std::to_string(a.width) + "x" +
                                 std::to_string(a.height) + " vs " + std::to_string(b.width) +
                                 "x" + std::to_string(b.height));
    if (threshold < 0 || threshold > 255)
        throw std::runtime_error("threshold must be in 0..255");
    if (tile_size <= 0) throw std::runtime_error("tile size must be positive");

    DiffResult result;
    result.total_pixels = a.pixel_count();
    result.tile_size = tile_size;
    result.tiles_x = (a.width + tile_size - 1) / tile_size;
    result.tiles_y = (a.height + tile_size - 1) / tile_size;
    std::vector<bool> tile_changed(static_cast<std::size_t>(result.tiles_x) * result.tiles_y, false);

    long double abs_sum = 0;
    int x_min = a.width, y_min = a.height, x_max = -1, y_max = -1;

    for (int y = 0; y < a.height; ++y) {
        for (int x = 0; x < a.width; ++x) {
            const std::uint8_t* pa = a.pixel(x, y);
            const std::uint8_t* pb = b.pixel(x, y);
            int pixel_max = 0;
            for (int c = 0; c < 3; ++c) {
                int d = std::abs(static_cast<int>(pa[c]) - static_cast<int>(pb[c]));
                abs_sum += d;
                pixel_max = std::max(pixel_max, d);
            }
            result.max_diff = std::max(result.max_diff, pixel_max);
            if (pixel_max > threshold) {
                ++result.changed_pixels;
                x_min = std::min(x_min, x);
                y_min = std::min(y_min, y);
                x_max = std::max(x_max, x);
                y_max = std::max(y_max, y);
                tile_changed[static_cast<std::size_t>(y / tile_size) * result.tiles_x +
                             (x / tile_size)] = true;
            }
        }
    }

    if (result.total_pixels > 0) {
        result.changed_percent =
            100.0 * static_cast<double>(result.changed_pixels) / result.total_pixels;
        result.mean_abs_diff =
            static_cast<double>(abs_sum / (static_cast<long double>(result.total_pixels) * 3));
    }
    if (result.changed_pixels > 0) result.bbox = BoundingBox{x_min, y_min, x_max, y_max};
    for (int ty = 0; ty < result.tiles_y; ++ty)
        for (int tx = 0; tx < result.tiles_x; ++tx)
            if (tile_changed[static_cast<std::size_t>(ty) * result.tiles_x + tx])
                result.changed_tiles.emplace_back(tx, ty);
    return result;
}

std::string to_hex64(std::uint64_t value) {
    char buf[17];
    std::snprintf(buf, sizeof(buf), "%016llx", static_cast<unsigned long long>(value));
    return buf;
}

}  // namespace sarix
