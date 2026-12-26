// sarix-frame — CLI for the OpenSarix native frame-analysis core.
// Reads PPM frames (P6/P3); OS screen capture is a separate layer.
#include <cstdio>
#include <cstring>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

#include "sarix/frame.hpp"

namespace {

const char* kVersion = "sarix-frame 0.1.0";

void print_help() {
    std::printf(
        "%s — screen-frame analysis core (PPM input)\n"
        "\n"
        "Usage:\n"
        "  sarix-frame info <frame.ppm> [--json]\n"
        "  sarix-frame hash <frame.ppm> [--json]\n"
        "  sarix-frame diff <a.ppm> <b.ppm> [--threshold N] [--tile N] [--json]\n"
        "  sarix-frame --help | --version\n"
        "\n"
        "Commands:\n"
        "  info   dimensions, exact frame hash (FNV-1a 64) and perceptual dHash\n"
        "  hash   same hashes, hash-focused output\n"
        "  diff   changed-region detection: changed pixels/%%, bounding box,\n"
        "         mean/max channel diff, changed tiles (default tile 16px)\n"
        "\n"
        "Options:\n"
        "  --threshold N   pixel counts as changed only if a channel differs\n"
        "                  by more than N (0..255, default 0)\n"
        "  --tile N        tile size in pixels for the changed-tile grid\n"
        "  --json          machine-readable JSON output\n"
        "\n"
        "Exit codes: 0 = ok (diff: frames identical within threshold),\n"
        "            1 = diff found changes, 2 = error.\n"
        "\n"
        "Note: this tool analyses frames; it does not capture the screen.\n"
        "Capture is OS-specific (X11/Wayland/Win32/macOS) and feeds PPM\n"
        "frames into this core.\n",
        kVersion);
}

struct Options {
    bool json = false;
    int threshold = 0;
    int tile = 16;
    std::vector<std::string> positional;
};

Options parse_options(int argc, char** argv, int start) {
    Options opt;
    for (int i = start; i < argc; ++i) {
        std::string arg = argv[i];
        if (arg == "--json") {
            opt.json = true;
        } else if (arg == "--threshold" || arg == "--tile") {
            if (i + 1 >= argc) throw std::runtime_error(arg + " needs a value");
            int value = std::stoi(argv[++i]);
            if (arg == "--threshold") opt.threshold = value; else opt.tile = value;
        } else if (arg.rfind("--", 0) == 0) {
            throw std::runtime_error("unknown option: " + arg);
        } else {
            opt.positional.push_back(arg);
        }
    }
    return opt;
}

int cmd_info_hash(const std::string& path, bool json) {
    sarix::Frame frame = sarix::load_ppm(path);
    std::string hash = sarix::to_hex64(sarix::frame_hash(frame));
    std::string dh = sarix::to_hex64(sarix::dhash(frame));
    if (json) {
        std::printf(
            "{\"file\":\"%s\",\"width\":%d,\"height\":%d,\"pixels\":%zu,"
            "\"frame_hash\":\"%s\",\"dhash\":\"%s\"}\n",
            path.c_str(), frame.width, frame.height, frame.pixel_count(),
            hash.c_str(), dh.c_str());
    } else {
        std::printf("file:       %s\n", path.c_str());
        std::printf("dimensions: %dx%d (%zu pixels)\n", frame.width, frame.height,
                    frame.pixel_count());
        std::printf("frame_hash: %s\n", hash.c_str());
        std::printf("dhash:      %s\n", dh.c_str());
    }
    return 0;
}

int cmd_diff(const std::string& path_a, const std::string& path_b, const Options& opt) {
    sarix::Frame a = sarix::load_ppm(path_a);
    sarix::Frame b = sarix::load_ppm(path_b);
    sarix::DiffResult d = sarix::diff_frames(a, b, opt.threshold, opt.tile);
    std::string hash_a = sarix::to_hex64(sarix::frame_hash(a));
    std::string hash_b = sarix::to_hex64(sarix::frame_hash(b));
    int dh_dist = sarix::hamming_distance(sarix::dhash(a), sarix::dhash(b));

    if (opt.json) {
        std::printf(
            "{\"width\":%d,\"height\":%d,\"threshold\":%d,\"identical\":%s,"
            "\"changed_pixels\":%zu,\"total_pixels\":%zu,\"changed_percent\":%.4f,"
            "\"mean_abs_diff\":%.4f,\"max_diff\":%d,\"frame_hash_a\":\"%s\","
            "\"frame_hash_b\":\"%s\",\"dhash_distance\":%d,\"bbox\":",
            a.width, a.height, opt.threshold, d.identical() ? "true" : "false",
            d.changed_pixels, d.total_pixels, d.changed_percent, d.mean_abs_diff,
            d.max_diff, hash_a.c_str(), hash_b.c_str(), dh_dist);
        if (d.bbox) {
            std::printf("{\"x_min\":%d,\"y_min\":%d,\"x_max\":%d,\"y_max\":%d}",
                        d.bbox->x_min, d.bbox->y_min, d.bbox->x_max, d.bbox->y_max);
        } else {
            std::printf("null");
        }
        std::printf(",\"tile_size\":%d,\"tiles_x\":%d,\"tiles_y\":%d,\"changed_tiles\":[",
                    d.tile_size, d.tiles_x, d.tiles_y);
        for (std::size_t i = 0; i < d.changed_tiles.size(); ++i) {
            if (i) std::printf(",");
            std::printf("[%d,%d]", d.changed_tiles[i].first, d.changed_tiles[i].second);
        }
        std::printf("]}\n");
    } else {
        std::printf("frames:         %s vs %s (%dx%d)\n", path_a.c_str(), path_b.c_str(),
                    a.width, a.height);
        std::printf("frame_hash:     %s -> %s\n", hash_a.c_str(), hash_b.c_str());
        std::printf("dhash_distance: %d/64\n", dh_dist);
        std::printf("threshold:      %d\n", opt.threshold);
        std::printf("changed_pixels: %zu/%zu (%.4f%%)\n", d.changed_pixels, d.total_pixels,
                    d.changed_percent);
        std::printf("mean_abs_diff:  %.4f\n", d.mean_abs_diff);
        std::printf("max_diff:       %d\n", d.max_diff);
        if (d.bbox) {
            std::printf("bbox:           x %d..%d, y %d..%d (%dx%d)\n", d.bbox->x_min,
                        d.bbox->x_max, d.bbox->y_min, d.bbox->y_max, d.bbox->width(),
                        d.bbox->height());
        } else {
            std::printf("bbox:           none (no changed region)\n");
        }
        std::printf("changed_tiles:  %zu of %dx%d grid (tile %dpx)",
                    d.changed_tiles.size(), d.tiles_x, d.tiles_y, d.tile_size);
        for (auto& t : d.changed_tiles) std::printf(" (%d,%d)", t.first, t.second);
        std::printf("\nresult:         %s\n", d.identical() ? "IDENTICAL" : "CHANGED");
    }
    return d.identical() ? 0 : 1;
}

}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc < 2) {
            print_help();
            return 2;
        }
        std::string cmd = argv[1];
        if (cmd == "--help" || cmd == "-h" || cmd == "help") {
            print_help();
            return 0;
        }
        if (cmd == "--version" || cmd == "-V") {
            std::printf("%s\n", kVersion);
            return 0;
        }
        if (cmd == "info" || cmd == "hash") {
            Options opt = parse_options(argc, argv, 2);
            if (opt.positional.size() != 1)
                throw std::runtime_error(cmd + " needs exactly one PPM file");
            return cmd_info_hash(opt.positional[0], opt.json);
        }
        if (cmd == "diff") {
            Options opt = parse_options(argc, argv, 2);
            if (opt.positional.size() != 2)
                throw std::runtime_error("diff needs exactly two PPM files");
            return cmd_diff(opt.positional[0], opt.positional[1], opt);
        }
        std::fprintf(stderr, "error: unknown command '%s' (try --help)\n", cmd.c_str());
        return 2;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "error: %s\n", e.what());
        return 2;
    }
}
