// OpenSarix native frame-analysis core.
//
// Scope (honest label): this is the frame *analysis* core only.
// It reads PPM frames (P6 binary / P3 ASCII) that a capture layer
// produces, and computes frame hashes + changed-region detection.
// OS-specific screen capture itself (X11 / Wayland / Win32 / macOS)
// is NOT implemented here and remains separate future work.
#pragma once

#include <cstdint>
#include <optional>
#include <string>
#include <utility>
#include <vector>

namespace sarix {

struct Frame {
    int width = 0;
    int height = 0;
    // RGB, row-major, 3 bytes per pixel, values scaled to 0..255.
    std::vector<std::uint8_t> rgb;

    std::size_t pixel_count() const {
        return static_cast<std::size_t>(width) * static_cast<std::size_t>(height);
    }
    const std::uint8_t* pixel(int x, int y) const {
        return &rgb[(static_cast<std::size_t>(y) * width + x) * 3];
    }
};

// Throws std::runtime_error with a human-readable message on any
// malformed / unsupported input.
Frame load_ppm(const std::string& path);
Frame parse_ppm(const std::vector<std::uint8_t>& data, const std::string& source_name);

// FNV-1a 64-bit over (width, height, RGB bytes). Exact-content hash:
// identical frames always hash equal; any pixel change changes it
// (with overwhelming probability).
std::uint64_t frame_hash(const Frame& frame);

// 64-bit difference hash (dHash): grayscale box-resampled to 9x8,
// each bit = left pixel brighter than right neighbour. Near-duplicate
// frames produce near-identical hashes (small Hamming distance).
std::uint64_t dhash(const Frame& frame);
int hamming_distance(std::uint64_t a, std::uint64_t b);

struct BoundingBox {
    int x_min, y_min, x_max, y_max;  // inclusive
    int width() const { return x_max - x_min + 1; }
    int height() const { return y_max - y_min + 1; }
};

struct DiffResult {
    std::size_t changed_pixels = 0;
    std::size_t total_pixels = 0;
    double changed_percent = 0.0;
    double mean_abs_diff = 0.0;  // mean per-channel absolute difference, 0..255
    int max_diff = 0;            // max per-channel absolute difference, 0..255
    std::optional<BoundingBox> bbox;  // nullopt when nothing changed
    int tile_size = 16;
    int tiles_x = 0;
    int tiles_y = 0;
    // (tile_x, tile_y) of every tile containing >=1 changed pixel, row-major.
    std::vector<std::pair<int, int>> changed_tiles;
    bool identical() const { return changed_pixels == 0; }
};

// A pixel counts as changed when any channel differs by > threshold
// (threshold 0 = any difference at all). Throws if dimensions differ.
DiffResult diff_frames(const Frame& a, const Frame& b, int threshold = 0, int tile_size = 16);

std::string to_hex64(std::uint64_t value);

}  // namespace sarix
