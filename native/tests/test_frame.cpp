// Unit tests for the frame-analysis core. No framework: plain asserts
// with a pass/fail count and a non-zero exit on any failure.
#include <cstdio>
#include <stdexcept>
#include <string>
#include <vector>

#include "sarix/frame.hpp"

namespace {
int passed = 0, failed = 0;
void check(bool cond, const char* name) {
    if (cond) {
        ++passed;
        std::printf("  PASS %s\n", name);
    } else {
        ++failed;
        std::printf("  FAIL %s\n", name);
    }
}

std::vector<std::uint8_t> ppm_p6(int w, int h, const std::vector<std::uint8_t>& rgb) {
    std::string header = "P6\n# test\n" + std::to_string(w) + " " + std::to_string(h) + "\n255\n";
    std::vector<std::uint8_t> data(header.begin(), header.end());
    data.insert(data.end(), rgb.begin(), rgb.end());
    return data;
}

sarix::Frame solid(int w, int h, std::uint8_t r, std::uint8_t g, std::uint8_t b) {
    sarix::Frame f;
    f.width = w;
    f.height = h;
    f.rgb.assign(static_cast<std::size_t>(w) * h * 3, 0);
    for (std::size_t i = 0; i < f.pixel_count(); ++i) {
        f.rgb[i * 3] = r;
        f.rgb[i * 3 + 1] = g;
        f.rgb[i * 3 + 2] = b;
    }
    return f;
}

void set_pixel(sarix::Frame& f, int x, int y, std::uint8_t r, std::uint8_t g, std::uint8_t b) {
    std::uint8_t* p = &f.rgb[(static_cast<std::size_t>(y) * f.width + x) * 3];
    p[0] = r; p[1] = g; p[2] = b;
}
}  // namespace

int main() {
    // --- PPM parsing ---
    {
        auto data = ppm_p6(2, 1, {255, 0, 0, 0, 255, 0});
        sarix::Frame f = sarix::parse_ppm(data, "mem");
        check(f.width == 2 && f.height == 1, "P6 dimensions");
        check(f.rgb[0] == 255 && f.rgb[4] == 255, "P6 pixel bytes");
    }
    {
        std::string text = "P3\n2 1\n255\n255 0 0  0 255 0\n";
        sarix::Frame f = sarix::parse_ppm(
            std::vector<std::uint8_t>(text.begin(), text.end()), "mem");
        check(f.rgb[0] == 255 && f.rgb[4] == 255, "P3 ASCII pixels");
    }
    {
        // maxval scaling: 50/100 -> 128 (rounded)
        std::string text = "P3\n1 1\n100\n50 100 0\n";
        sarix::Frame f = sarix::parse_ppm(
            std::vector<std::uint8_t>(text.begin(), text.end()), "mem");
        check(f.rgb[0] == 128 && f.rgb[1] == 255 && f.rgb[2] == 0, "maxval scaling");
    }
    {
        bool threw = false;
        try {
            auto data = ppm_p6(4, 4, {1, 2, 3});  // truncated raster
            sarix::parse_ppm(data, "mem");
        } catch (const std::runtime_error&) { threw = true; }
        check(threw, "truncated P6 rejected");
    }
    {
        bool threw = false;
        try {
            std::string text = "P9\n1 1\n255\n0 0 0\n";
            sarix::parse_ppm(std::vector<std::uint8_t>(text.begin(), text.end()), "mem");
        } catch (const std::runtime_error&) { threw = true; }
        check(threw, "unknown magic rejected");
    }

    // --- Hashing ---
    {
        sarix::Frame a = solid(16, 16, 10, 20, 30);
        sarix::Frame b = solid(16, 16, 10, 20, 30);
        check(sarix::frame_hash(a) == sarix::frame_hash(b), "identical frames hash equal");
        set_pixel(b, 3, 3, 11, 20, 30);
        check(sarix::frame_hash(a) != sarix::frame_hash(b), "one-pixel change changes hash");
        check(sarix::dhash(a) == sarix::dhash(solid(16, 16, 10, 20, 30)),
              "identical frames dhash equal");
        check(sarix::hamming_distance(sarix::dhash(a), sarix::dhash(b)) <= 2,
              "near-duplicate dhash distance small");
    }
    {
        // Left bright, right dark -> every dHash bit set in gradient rows.
        sarix::Frame grad = solid(90, 80, 0, 0, 0);
        for (int y = 0; y < 80; ++y)
            for (int x = 0; x < 90; ++x) {
                auto v = static_cast<std::uint8_t>(255 - x * 255 / 89);
                set_pixel(grad, x, y, v, v, v);
            }
        check(sarix::dhash(grad) == 0xFFFFFFFFFFFFFFFFULL, "decreasing gradient dhash all ones");
        check(sarix::hamming_distance(0, ~0ULL) == 64, "hamming distance 64");
    }

    // --- Diff / changed region ---
    {
        sarix::Frame a = solid(64, 48, 0, 0, 0);
        sarix::Frame b = a;
        sarix::DiffResult d = sarix::diff_frames(a, b);
        check(d.identical() && !d.bbox && d.changed_tiles.empty(), "identical diff empty");
    }
    {
        sarix::Frame a = solid(64, 48, 0, 0, 0);
        sarix::Frame b = a;
        // Change a 10x5 block at (20,10)..(29,14).
        for (int y = 10; y <= 14; ++y)
            for (int x = 20; x <= 29; ++x) set_pixel(b, x, y, 255, 255, 255);
        sarix::DiffResult d = sarix::diff_frames(a, b, 0, 16);
        check(d.changed_pixels == 50, "changed pixel count 50");
        check(d.bbox && d.bbox->x_min == 20 && d.bbox->x_max == 29 &&
                  d.bbox->y_min == 10 && d.bbox->y_max == 14,
              "bbox exact");
        check(d.max_diff == 255, "max_diff 255");
        // Block spans tiles x=1 (16..31), y=0 (0..15) only.
        check(d.changed_tiles.size() == 1 && d.changed_tiles[0] == std::make_pair(1, 0),
              "changed tiles exact");
    }
    {
        sarix::Frame a = solid(8, 8, 100, 100, 100);
        sarix::Frame b = solid(8, 8, 105, 100, 100);  // +5 on red
        check(sarix::diff_frames(a, b, 10).identical(), "threshold hides small change");
        check(!sarix::diff_frames(a, b, 4).identical(), "threshold below change detects it");
    }
    {
        bool threw = false;
        try {
            sarix::diff_frames(solid(8, 8, 0, 0, 0), solid(9, 8, 0, 0, 0));
        } catch (const std::runtime_error&) { threw = true; }
        check(threw, "dimension mismatch rejected");
    }

    std::printf("%d passed, %d failed\n", passed, failed);
    return failed == 0 ? 0 : 1;
}
