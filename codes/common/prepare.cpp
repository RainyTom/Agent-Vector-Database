#include "common.hpp"

namespace {
using namespace dsq;
struct PathReader : nlohmann::json_sax<Json> {
    struct Frame { std::string key, path; int64_t id = -1; bool has_path = false; };
    std::vector<Frame> stack;
    std::vector<std::string>& paths;
    std::vector<uint8_t> seen;
    std::string error;
    explicit PathReader(std::vector<std::string>& p) : paths(p), seen(p.size()) {}
    bool null() override { return true; }
    bool boolean(bool) override { return true; }
    bool number_integer(number_integer_t x) override { if (!stack.empty() && stack.back().key == "id") stack.back().id = x; return true; }
    bool number_unsigned(number_unsigned_t x) override { if (x > uint64_t(INT64_MAX)) return false; return number_integer(int64_t(x)); }
    bool number_float(number_float_t, const string_t&) override { return true; }
    bool string(string_t& s) override { if (!stack.empty() && stack.back().key == "path") { stack.back().path = s; stack.back().has_path = true; } return true; }
    bool binary(binary_t&) override { return false; }
    bool start_object(std::size_t) override { stack.emplace_back(); return true; }
    bool key(string_t& s) override { stack.back().key = s; return true; }
    bool end_object() override {
        auto f = std::move(stack.back()); stack.pop_back();
        if (!f.has_path) return true;
        if (f.id < 0 || uint64_t(f.id) >= paths.size() || seen[size_t(f.id)]) {
            error = "Duplicate, negative or out-of-range path id"; return false;
        }
        paths[size_t(f.id)] = std::move(f.path); seen[size_t(f.id)] = 1; return true;
    }
    bool start_array(std::size_t) override { return true; }
    bool end_array() override { return true; }
    bool parse_error(std::size_t, const std::string&, const nlohmann::detail::exception& e) override { error = e.what(); return false; }
};
std::string normalize_path(std::string p) {
    if (p.empty() || p.front() != '/') p.insert(p.begin(), '/');
    if (p.back() != '/') p.push_back('/');
    if (p.find("//") != std::string::npos || p.find("/../") != std::string::npos || p.find("/./") != std::string::npos)
        throw std::runtime_error("Paths must be canonical: " + p);
    return p;
}
struct Node {
    std::map<std::string, uint32_t, std::less<>> children;
    std::vector<uint32_t> local;
    uint32_t l = 1, r = 0;
};
uint32_t directory(std::vector<Node>& nodes, const std::string& path, bool create) {
    uint32_t id = 0;
    for (size_t first = 1; first < path.size();) {
        const auto end = path.find('/', first);
        const std::string_view key(path.data() + first, end - first);
        auto it = nodes[id].children.find(key);
        if (it == nodes[id].children.end()) {
            if (!create) throw std::runtime_error("Unknown scope path: " + path);
            const auto child = uint32_t(nodes.size());
            nodes[id].children.emplace(std::string(key), child);
            nodes.emplace_back(); id = child;
        } else id = it->second;
        first = end + 1;
    }
    return id;
}
void normalize(Matrix& matrix) {
    std::atomic<bool> bad = false;
#pragma omp parallel for schedule(static)
    for (uint32_t i = 0; i < matrix.rows; ++i) {
        auto p = matrix.row(i); double norm = 0;
        for (uint32_t j = 0; j < matrix.dim; ++j) norm += double(p[j]) * p[j];
        if (!std::isfinite(norm) || norm == 0) { bad = true; continue; }
        const float scale = float(1.0 / std::sqrt(norm));
#pragma omp simd
        for (uint32_t j = 0; j < matrix.dim; ++j) p[j] *= scale;
    }
    if (bad) throw std::runtime_error("Cannot normalize nonfinite/zero vectors");
}
void permute(Matrix& data, const std::vector<uint32_t>& order) {
    std::vector<uint8_t> done(data.rows);
    std::vector<float> temp(data.dim);
    for (uint32_t first = 0; first < data.rows; ++first) {
        if (done[first]) continue;
        if (order[first] == first) { done[first] = 1; continue; }
        std::memcpy(temp.data(), data.row(first), size_t(data.dim) * sizeof(float));
        uint32_t cur = first;
        while (order[cur] != first) {
            const auto next = order[cur];
            std::memcpy(data.row(cur), data.row(next), size_t(data.dim) * sizeof(float));
            done[cur] = 1; cur = next;
        }
        std::memcpy(data.row(cur), temp.data(), size_t(data.dim) * sizeof(float)); done[cur] = 1;
    }
}
std::string lca(const std::vector<uint32_t>& ids, const std::vector<std::string>& paths) {
    if (ids.empty()) throw std::runtime_error("Empty anchor document list");
    std::string prefix = paths.at(ids.front());
    for (auto id : ids) {
        const auto& p = paths.at(id); size_t j = 0;
        while (j < prefix.size() && j < p.size() && prefix[j] == p[j]) ++j;
        prefix.resize(j);
    }
    auto last = prefix.rfind('/');
    return last == std::string::npos ? "/" : prefix.substr(0, last + 1);
}
}

int main(int argc, char** argv) {
    try {
        std::map<std::string, std::string> args;
        for (int i = 1; i < argc; ++i) {
            const std::string key = argv[i];
            if (key == "--help") {
                std::cout << "--base FVEC|BIN --queries FVEC|BIN --paths JSON (--anchors TSV | --scopes JSON) --output DIR [--k 10 --threads 0 --normalize 1]\n"; return 0;
            }
            const std::set<std::string> allowed{"--base","--queries","--paths","--anchors","--scopes","--output","--k","--threads","--normalize"};
            if (!allowed.contains(key) || i + 1 == argc) throw std::runtime_error("Invalid prepare option: " + key);
            args[key] = argv[++i];
        }
        for (const auto* key : {"--base", "--queries", "--paths", "--output"})
            if (!args.contains(key)) throw std::runtime_error(std::string("Missing ") + key);
        if (args.contains("--anchors") == args.contains("--scopes")) throw std::runtime_error("Choose exactly one of --anchors or --scopes");
        const auto k = args.contains("--k") ? positive_unsigned(args["--k"]) : 10u;
        const auto threads = args.contains("--threads") ? positive_unsigned(args["--threads"], true) : 0u;
        setup_threads(threads);
        const bool unit = !args.contains("--normalize") || positive_unsigned(args["--normalize"], true) != 0;
        const fs::path out = results_path(args["--output"]);
        if (fs::exists(out) && !fs::is_empty(out)) throw std::runtime_error("Preparation output must be absent or empty (preserving existing datasets)");
        fs::create_directories(out);
        Matrix data = load_matrix(args["--base"]), queries = load_matrix(args["--queries"]);
        if (data.dim != queries.dim) throw std::runtime_error("Base/query dimension mismatch");
        std::vector<std::string> paths(data.rows);
        PathReader sax(paths); std::ifstream path_file(args["--paths"]);
        if (!path_file || !Json::sax_parse(path_file, &sax)) throw std::runtime_error("Invalid paths JSON: " + sax.error);
        if (std::find(sax.seen.begin(), sax.seen.end(), 0) != sax.seen.end()) throw std::runtime_error("Missing vector path ids");
        std::vector<Node> nodes(1);
        for (uint32_t i = 0; i < data.rows; ++i) {
            paths[i] = normalize_path(std::move(paths[i]));
            auto id = directory(nodes, paths[i], true); nodes[id].local.push_back(i);
        }
        std::vector<uint32_t> order; order.reserve(data.rows);
        std::vector<std::pair<uint32_t, bool>> stack{{0, false}};
        while (!stack.empty()) {
            auto [id, exit] = stack.back(); stack.pop_back();
            if (exit) { nodes[id].r = uint32_t(order.size() - 1); continue; }
            nodes[id].l = uint32_t(order.size());
            order.insert(order.end(), nodes[id].local.begin(), nodes[id].local.end());
            stack.emplace_back(id, true);
            for (auto it = nodes[id].children.rbegin(); it != nodes[id].children.rend(); ++it) stack.emplace_back(it->second, false);
        }
        std::vector<WorkItem> work;
        auto add = [&](uint32_t qid, int depth, std::string path) {
            if (qid >= queries.rows || (depth != -1 && depth != 0)) throw std::runtime_error("Invalid scope qid/depth");
            path = normalize_path(std::move(path)); const auto id = directory(nodes, path, false);
            WorkItem w; w.query_id = qid; w.depth = depth; w.path = std::move(path);
            w.l = nodes[id].l; w.r = nodes[id].r;
            if (depth == 0) {
                if (nodes[id].local.empty()) { w.l = 1; w.r = 0; }
                else w.r = w.l + uint32_t(nodes[id].local.size()) - 1;
            }
            work.push_back(std::move(w));
        };
        if (args.contains("--scopes")) {
            const auto scopes = load_json(args["--scopes"]);
            for (const auto& s : scopes) add(s.at("qid").get<uint32_t>(), s.at("depth").get<int>(), s.at("path").get<std::string>());
        } else {
            std::ifstream file(args["--anchors"]); if (!file) throw std::runtime_error("Cannot read anchor TSV");
            std::map<uint32_t, std::vector<uint32_t>> anchors;
            std::string line; bool first = true;
            while (std::getline(file, line)) {
                if (line.empty()) continue;
                std::istringstream row(line); std::string q, d;
                if (!std::getline(row, q, '\t') || !std::getline(row, d, '\t')) throw std::runtime_error("Malformed anchor TSV");
                if (first && !std::isdigit(static_cast<unsigned char>(q.front()))) { first = false; continue; }
                first = false;
                const auto qid = positive_unsigned(q, true), id = positive_unsigned(d, true);
                if (id >= data.rows) throw std::runtime_error("Anchor vector id out of bounds");
                anchors[qid].push_back(id);
            }
            for (const auto& [qid, ids] : anchors) {
                const auto path = lca(ids, paths); add(qid, -1, path);
                const auto node = directory(nodes, path, false);
                if (!nodes[node].local.empty()) add(qid, 0, path);
            }
        }
        if (work.empty()) throw std::runtime_error("No scope rows");
        if (unit) { normalize(data); normalize(queries); }
        permute(data, order);
#pragma omp parallel
        {
            std::vector<uint32_t> top; top.reserve(k);
#pragma omp for schedule(dynamic, 1)
            for (size_t i = 0; i < work.size(); ++i) {
                auto& w = work[i]; exact_topk(data, queries.row(w.query_id), w.l, w.r, k, top);
                w.gt.assign(k, -1);
                std::copy(top.begin(), top.end(), w.gt.begin());
            }
        }
        save_matrix(out / "base.bin", data); save_matrix(out / "queries.bin", queries);
        std::ofstream json(out / "workload.json"); json.exceptions(std::ios::failbit | std::ios::badbit);
        json << "{\"paths\":[";
        for (size_t i = 0; i < order.size(); ++i) { if (i) json << ','; json << Json(paths[order[i]]).dump(); }
        json << "],\"rows\":[";
        for (size_t i = 0; i < work.size(); ++i) {
            if (i) json << ',';
            const auto& w = work[i];
            json << Json{{"qid",w.query_id},{"depth",w.depth},{"path",w.path},{"l",w.l},{"r",w.r},{"gt",w.gt}}.dump();
        }
        json << "]}\n";
        std::ofstream mapping(out / "order.u32", std::ios::binary);
        mapping.exceptions(std::ios::failbit | std::ios::badbit);
        mapping.write(reinterpret_cast<const char*>(order.data()), std::streamsize(order.size()) * 4);
        save_json(out / "dataset.json", {{"rows",data.rows},{"dim",data.dim},{"queries",queries.rows},
            {"scope_rows",work.size()},{"directories",nodes.size()},{"metric","squared_l2"},
            {"normalized",unit},{"k",k},{"scope_source",args.contains("--anchors") ? "relevance_LCA" : "explicit_scopes"},
            {"base_source",args["--base"]},{"query_source",args["--queries"]},
            {"gt_threads",omp_get_max_threads()}});
        std::cout << "Prepared " << work.size() << " scope rows at " << out << '\n';
    } catch (const std::exception& e) { std::cerr << "prepare: " << e.what() << '\n'; return 1; }
}
