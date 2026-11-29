#pragma once

#include <algorithm>
#include <array>
#include <atomic>
#include <bit>
#include <chrono>
#include <cctype>
#include <string_view>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <functional>
#include <iomanip>
#include <iostream>
#include <limits>
#include <map>
#include <memory>
#include <mutex>
#include <numeric>
#include <queue>
#include <random>
#include <set>
#include <span>
#include <sstream>
#include <stdexcept>
#include <string>
#include <thread>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>
#include <nlohmann/json.hpp>
#include <omp.h>
#ifndef _WIN32
#include <sys/resource.h>
#endif

namespace dsq {
using Json = nlohmann::json;
namespace fs = std::filesystem;

struct Matrix {
    uint32_t rows = 0, dim = 0;
    std::vector<float> values;
    const float* row(uint32_t i) const { return values.data() + size_t(i) * dim; }
    float* row(uint32_t i) { return values.data() + size_t(i) * dim; }
};
struct WorkItem {
    uint32_t query_id = 0;
    int depth = -1;
    std::string path;
    uint32_t l = 1, r = 0;
    std::vector<int32_t> gt;
};
struct Input {
    Matrix data, queries;
    std::vector<std::string> paths;
    std::vector<WorkItem> work;
};

// Dataset conversion only; all reference search remains in author code.
struct ScopeRange { uint32_t l = 1, r = 0; };
class DirectoryRanges {
    struct Entry { ScopeRange recursive, local; };
    std::map<std::string, Entry, std::less<>> entries_;
public:
    explicit DirectoryRanges(const std::vector<std::string>& paths) {
        for (uint32_t first = 0; first < paths.size();) {
            uint32_t end = first + 1;
            while (end < paths.size() && paths[end] == paths[first]) ++end;
            const auto& path = paths[first];
            for (size_t pos = 0; pos < path.size(); ++pos) if (path[pos] == '/') {
                auto& e = entries_[path.substr(0, pos + 1)];
                if (e.recursive.l > e.recursive.r) e.recursive.l = first;
                else if (e.recursive.r + 1 != first) throw std::runtime_error("Noncontiguous prepared directory scope");
                e.recursive.r = end - 1;
                if (pos + 1 == path.size()) e.local = {first, end - 1};
            }
            first = end;
        }
    }
    ScopeRange resolve(const std::string& path, int depth) const {
        const auto it = entries_.find(path);
        return it == entries_.end() ? ScopeRange{} : (depth == 0 ? it->second.local : it->second.recursive);
    }
    void validate(const std::vector<WorkItem>& work) const {
        for (const auto& w : work) {
            const auto scope = resolve(w.path, w.depth);
            if (scope.l != w.l || scope.r != w.r) throw std::runtime_error("Directory/rank input mismatch");
        }
    }
};

inline fs::path results_path(const fs::path& requested) {
    const auto root = fs::weakly_canonical(fs::path(DSQ_RESULTS_ROOT));
    const auto path = fs::weakly_canonical(requested.is_absolute() ? requested : root / requested);
    const auto relative = path.lexically_relative(root);
    if (relative.empty() || (!relative.empty() && *relative.begin() == ".."))
        throw std::runtime_error("Experimental outputs must be inside repository/results");
    return path;
}
struct Options {
    std::string data, queries, workload, output, index, mode = "all";
    unsigned m = 0, ef_construction = 0, threads = 0, k = 10, seed = 0;
    unsigned warmup = 1, repeats = 1;
    std::vector<unsigned> efs{100, 200, 400};
    Json extra = Json::object();
};
struct QueryResult {
    std::span<const uint32_t> ids;
    double resolve_ms = 0;
    bool exact = false;
};

inline double now_ms() {
    return std::chrono::duration<double, std::milli>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
}
inline double peak_rss_gib() {
#ifndef _WIN32
    rusage usage{};
    if (getrusage(RUSAGE_SELF, &usage) != 0) throw std::runtime_error("getrusage failed");
    return double(usage.ru_maxrss) / (1024.0 * 1024.0);
#else
    throw std::runtime_error("RSS measurements require the Linux benchmark build");
#endif
}
inline void setup_threads(unsigned threads) {
    omp_set_dynamic(0);
    omp_set_num_threads(int(threads ? threads : std::max(1u, std::thread::hardware_concurrency())));
}
inline void make_parent(const fs::path& p) {
    if (!p.parent_path().empty()) fs::create_directories(p.parent_path());
}
inline Json load_json(const fs::path& p) {
    std::ifstream f(p);
    if (!f) throw std::runtime_error("Cannot open JSON: " + p.string());
    Json j; f >> j; return j;
}
inline void save_json(const fs::path& p, const Json& j) {
    make_parent(p);
    std::ofstream f(p);
    f.exceptions(std::ios::failbit | std::ios::badbit);
    f << j.dump(2) << '\n';
}
inline unsigned positive_unsigned(const std::string& s, bool zero = false) {
    size_t end = 0;
    if (s.empty() || s.front() == '-') throw std::runtime_error("Expected unsigned integer: " + s);
    auto v = std::stoull(s, &end);
    if (end != s.size() || v > std::numeric_limits<unsigned>::max() || (!zero && v == 0))
        throw std::runtime_error("Invalid unsigned integer: " + s);
    return unsigned(v);
}
inline Options parse_options(int argc, char** argv) {
    Json c = Json::object();
    for (int i = 1; i < argc; ++i) {
        if (std::string(argv[i]) == "--config") {
            if (++i == argc) throw std::runtime_error("--config requires a file");
            c = load_json(argv[i]);
        }
    }
    Options o;
    o.extra = c;
    o.data = c.value("data", ""); o.queries = c.value("queries", "");
    o.workload = c.value("workload", ""); o.output = c.value("output", "");
    o.index = c.value("index", ""); o.mode = c.value("mode", "all");
    o.m = c.value("M", 0u); o.ef_construction = c.value("ef_construction", 0u);
    o.threads = c.value("threads", 0u); o.k = c.value("k", 10u);
    o.seed = c.value("seed", 0u); o.warmup = c.value("warmup", 1u);
    o.repeats = c.value("repeats", 1u);
    if (c.contains("search_efs")) o.efs = c.at("search_efs").get<std::vector<unsigned>>();
    for (int i = 1; i < argc; ++i) {
        std::string key = argv[i];
        if (key == "--help") {
            std::cout << "--config FILE --data BIN --queries BIN --workload JSON --output CSV "
                         "--index FILE --mode build|search|all --threads N --M N "
                         "--ef-construction N --efs 100,200,400 --k N --seed N "
                         "--warmup N --repeats N\n";
            std::exit(0);
        }
        if (i + 1 == argc) throw std::runtime_error("Missing value for " + key);
        std::string value = argv[++i];
        if (key == "--config") continue;
        if (key == "--data") o.data = value;
        else if (key == "--queries") o.queries = value;
        else if (key == "--workload") o.workload = value;
        else if (key == "--output") o.output = value;
        else if (key == "--index") o.index = value;
        else if (key == "--mode") o.mode = value;
        else if (key == "--M") o.m = positive_unsigned(value);
        else if (key == "--ef-construction") o.ef_construction = positive_unsigned(value);
        else if (key == "--threads") o.threads = positive_unsigned(value, true);
        else if (key == "--k") o.k = positive_unsigned(value);
        else if (key == "--seed") o.seed = positive_unsigned(value, true);
        else if (key == "--warmup") o.warmup = positive_unsigned(value, true);
        else if (key == "--repeats") o.repeats = positive_unsigned(value);
        else if (key == "--efs") {
            o.efs.clear(); std::istringstream ss(value); std::string token;
            while (std::getline(ss, token, ',')) o.efs.push_back(positive_unsigned(token));
        } else throw std::runtime_error("Unknown option: " + key);
    }
    if (o.data.empty() || o.workload.empty() || o.output.empty())
        throw std::runtime_error("--data, --workload and --output are required");
    if (o.mode != "build" && o.mode != "search" && o.mode != "all")
        throw std::runtime_error("--mode must be build, search or all");
    if (o.queries.empty() && o.mode != "build") throw std::runtime_error("--queries is required");
    if (o.index.empty()) throw std::runtime_error("--index is required");
    o.output = results_path(o.output).string();
    o.index = results_path(o.index).string();
    if (!o.k || !o.repeats || o.efs.empty() ||
        std::any_of(o.efs.begin(), o.efs.end(), [&](auto ef) { return ef < o.k; }))
        throw std::runtime_error("k/repeats must be positive and search ef must be >= k");
    o.threads = o.threads ? o.threads : std::max(1u, std::thread::hardware_concurrency());
    setup_threads(o.threads);
    return o;
}

inline Matrix load_matrix(const fs::path& path) {
    if constexpr (std::endian::native != std::endian::little)
        throw std::runtime_error("Little-endian vectors required");
    std::ifstream f(path, std::ios::binary);
    if (!f) throw std::runtime_error("Cannot open vectors: " + path.string());
    const auto bytes = fs::file_size(path);
    Matrix m;
    f.read(reinterpret_cast<char*>(&m.rows), 4);
    const bool fvecs = path.extension() == ".fvecs";
    if (fvecs) {
        m.dim = m.rows;
        if (!m.dim || bytes % (4ull + 4ull * m.dim)) throw std::runtime_error("Invalid fvecs size");
        const auto rows = bytes / (4ull + 4ull * m.dim);
        if (!rows || rows > uint64_t(INT32_MAX)) throw std::runtime_error("Invalid vector count");
        m.rows = uint32_t(rows);
    } else {
        f.read(reinterpret_cast<char*>(&m.dim), 4);
        if (!m.rows || !m.dim || m.rows > uint32_t(INT32_MAX) ||
            bytes != 8ull + 4ull * m.rows * m.dim) throw std::runtime_error("Invalid bin matrix size");
    }
    if (size_t(m.rows) > std::numeric_limits<size_t>::max() / m.dim)
        throw std::runtime_error("Matrix size overflow");
    m.values.resize(size_t(m.rows) * m.dim);
    if (fvecs) {
        f.seekg(0);
        for (uint32_t i = 0; i < m.rows; ++i) {
            uint32_t dim = 0; f.read(reinterpret_cast<char*>(&dim), 4);
            if (dim != m.dim) throw std::runtime_error("Inconsistent fvecs dimension");
            f.read(reinterpret_cast<char*>(m.row(i)), std::streamsize(m.dim) * 4);
        }
    } else f.read(reinterpret_cast<char*>(m.values.data()), std::streamsize(m.values.size()) * 4);
    if (!f) throw std::runtime_error("Truncated vectors: " + path.string());
    return m;
}
inline void save_matrix(const fs::path& path, const Matrix& m) {
    make_parent(path); std::ofstream f(path, std::ios::binary);
    f.exceptions(std::ios::failbit | std::ios::badbit);
    f.write(reinterpret_cast<const char*>(&m.rows), 4);
    f.write(reinterpret_cast<const char*>(&m.dim), 4);
    f.write(reinterpret_cast<const char*>(m.values.data()), std::streamsize(m.values.size()) * 4);
}
inline void apply_scale(Options& o, uint32_t n) {
    Json tiers = o.extra.value("tiers", Json::array({
        {{"max_rows", 100000}, {"M", 16}, {"ef_construction", 100}},
        {{"max_rows", 1000000}, {"M", 32}, {"ef_construction", 200}},
        {{"max_rows", uint64_t(INT32_MAX)}, {"M", 64}, {"ef_construction", 400}}}));
    uint64_t last = 0; bool found = false;
    for (const auto& t : tiers) {
        const auto limit = t.at("max_rows").get<uint64_t>();
        if (limit <= last) throw std::runtime_error("tiers.max_rows must increase");
        last = limit;
        if (!found && n <= limit) {
            if (!o.m) o.m = t.at("M").get<unsigned>();
            if (!o.ef_construction) o.ef_construction = t.at("ef_construction").get<unsigned>();
            found = true;
        }
    }
    if (!found || !o.m || o.ef_construction < o.m) throw std::runtime_error("Invalid construction tier/budget");
    o.extra["data_rows"] = n;
}
inline Input load_input(Options& o) {
    Input in; in.data = load_matrix(o.data); apply_scale(o, in.data.rows);
    if (!o.queries.empty()) {
        in.queries = load_matrix(o.queries);
        if (in.data.dim != in.queries.dim) throw std::runtime_error("Query dimension mismatch");
    }
    auto j = load_json(o.workload);
    auto& paths = j.at("paths");
    if (paths.size() != in.data.rows) throw std::runtime_error("Path count mismatch");
    in.paths.reserve(paths.size());
    for (auto& p : paths) in.paths.push_back(std::move(p.get_ref<std::string&>()));
    for (const auto& r : j.at("rows")) {
        WorkItem w;
        w.query_id = r.at("qid").get<uint32_t>(); w.depth = r.at("depth").get<int>();
        w.path = r.at("path").get<std::string>();
        w.l = r.at("l").get<uint32_t>(); w.r = r.at("r").get<uint32_t>();
        w.gt = r.value("gt", std::vector<int32_t>{});
        if (w.depth != -1 && w.depth != 0) throw std::runtime_error("Depth must be -1 or 0");
        if (w.l <= w.r && w.r >= in.data.rows) throw std::runtime_error("Scope out of bounds");
        if (o.mode != "build" && (w.query_id >= in.queries.rows || w.gt.size() != o.k))
            throw std::runtime_error("Invalid query id or GT width (k must match preparation)");
        for (auto id : w.gt) if (id >= 0 && (w.l > w.r || uint32_t(id) < w.l || uint32_t(id) > w.r))
            throw std::runtime_error("GT id outside scope");
        in.work.push_back(std::move(w));
    }
    if (in.work.empty()) throw std::runtime_error("Empty workload");
    return in;
}
inline uint32_t scope_size(const WorkItem& w) { return w.l <= w.r ? w.r - w.l + 1 : 0; }
inline float squared_l2(const float* a, const float* b, uint32_t dim) {
    float sum = 0;
#pragma omp simd reduction(+:sum)
    for (uint32_t d = 0; d < dim; ++d) { const float x = a[d] - b[d]; sum += x * x; }
    return sum;
}
inline void exact_topk(const Matrix& data, const float* q, uint32_t l, uint32_t r,
                       unsigned k, std::vector<uint32_t>& out) {
    out.clear();
    if (l > r || k == 0) return;
    if (r >= data.rows) throw std::runtime_error("Exact scope out of bounds");
    using Pair = std::pair<float, uint32_t>;
    thread_local std::vector<Pair> heap;
    heap.clear(); heap.reserve(k); out.reserve(k);
    for (uint32_t id = l; id <= r; ++id) {
        Pair item{squared_l2(data.row(id), q, data.dim), id};
        if (heap.size() < k) { heap.push_back(item); std::push_heap(heap.begin(), heap.end()); }
        else if (item < heap.front()) {
            std::pop_heap(heap.begin(), heap.end()); heap.back() = item;
            std::push_heap(heap.begin(), heap.end());
        }
    }
    std::sort_heap(heap.begin(), heap.end());
    for (const auto& p : heap) out.push_back(p.second);
}
inline void write_build_metrics(const Options& o, double seconds) {
    Json j = o.extra;
    j["build_s"] = seconds; j["peak_rss_gib"] = peak_rss_gib();
    j["memory_stage"] = "process_peak_after_build";
    j["M"] = o.m; j["ef_construction"] = o.ef_construction;
    j["seed"] = o.seed; j["build_threads"] = o.threads;
    j["query_threads"] = 1; j["metric"] = "squared_l2";
    j["compiler"] = __VERSION__;
#ifdef DSQ_COMPILER_FLAGS
    j["compiler_flags"] = DSQ_COMPILER_FLAGS;
#endif
    save_json(o.output + ".build.json", j);
}

template<class Query>
void benchmark(const Options& o, const Input& in, Query&& query, double build_seconds) {
    // Query drivers are serial. Parallelism is reserved for construction and GT.
    omp_set_num_threads(1);
    make_parent(o.output); std::ofstream csv(o.output);
    csv.exceptions(std::ios::failbit | std::ios::badbit);
    csv << "arm,row,qid,depth,ef,k,scope_size,exact,recall_fixed_k,recall_available,resolve_ms,search_ms,total_ms,build_s,peak_rss_gib,seed,build_threads,M,ef_construction,repeat,timing_scope,aggregate_mean_ms\n";
    csv << std::setprecision(12);
    const auto arm = o.extra.value("arm", std::string("unknown"));
    for (auto ef : o.efs) {
        for (unsigned pass = 0; pass < o.warmup; ++pass)
            for (const auto& w : in.work) (void)query(w, ef);
        for (unsigned repeat = 0; repeat < o.repeats; ++repeat) {
            for (size_t row = 0; row < in.work.size(); ++row) {
                const auto& w = in.work[row];
                const double start = now_ms();
                QueryResult result = query(w, ef);
                const double total = now_ms() - start;
                if (result.ids.size() > o.k) throw std::runtime_error("More than k results");
                unsigned hit = 0;
                for (size_t i = 0; i < result.ids.size(); ++i) {
                    const auto id = result.ids[i];
                    if (id < w.l || id > w.r || w.l > w.r) throw std::runtime_error("Result outside scope");
                    if (std::find(result.ids.begin(), result.ids.begin() + i, id) != result.ids.begin() + i)
                        throw std::runtime_error("Duplicate result id");
                    if (std::find(w.gt.begin(), w.gt.end(), int32_t(id)) != w.gt.end()) ++hit;
                }
                const auto available = std::min(o.k, scope_size(w));
                csv << arm << ',' << row << ',' << w.query_id << ',' << w.depth << ',' << ef << ',' << o.k << ','
                    << scope_size(w) << ',' << int(result.exact) << ',' << double(hit) / o.k << ','
                    << (available ? double(hit) / available : 1.0) << ',' << result.resolve_ms << ','
                    << std::max(0.0, total - result.resolve_ms) << ',' << total << ',' << build_seconds << ','
                    << peak_rss_gib() << ',' << o.seed << ',' << o.threads << ',' << o.m << ','
                    << o.ef_construction << ',' << repeat << ",per_query,\n";
            }
        }
    }
}
} // namespace dsq
