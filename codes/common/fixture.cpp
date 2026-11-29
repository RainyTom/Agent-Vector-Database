#include "common.hpp"

namespace {
using namespace dsq;
std::vector<std::string> split(const std::string& s) {
    std::vector<std::string> out; std::istringstream stream(s); std::string cell;
    while (std::getline(stream, cell, ',')) out.push_back(cell);
    if (!s.empty() && s.back() == ',') out.emplace_back();
    return out;
}
void check(const fs::path& root) {
    const auto prepared = load_json(root / "prepared/workload.json");
    const auto& rows = prepared.at("rows");
    bool saw_empty = false, saw_short = false, saw_full = false;
    for (const auto& row : rows) {
        const unsigned l = row.at("l"), r = row.at("r");
        saw_empty |= l > r; saw_short |= l <= r && r - l + 1 < 5;
        saw_full |= l == 0 && r == 255;
    }
    if (!saw_empty || !saw_short || !saw_full) throw std::runtime_error("Fixture lost scope edge cases");
    for (const std::string arm : {"triehi", "irangegraph", "rnsg"}) {
        std::vector<std::vector<std::string>> reference;
        for (const std::string mode : {"all", "search"}) {
            std::ifstream f(root / (arm + "_" + mode + ".csv"));
            if (!f) throw std::runtime_error("Missing " + arm + " " + mode + " output");
            std::string line; std::getline(f, line); auto head = split(line);
            std::map<std::string, size_t> columns;
            for (size_t i = 0; i < head.size(); ++i) columns[head[i]] = i;
            size_t count = 0; bool exact = false, ann = false; double ann_hit = 0;
            while (std::getline(f, line)) {
                auto values = split(line);
                if (values.size() != head.size()) throw std::runtime_error("Malformed native result CSV");
                auto val = [&](const std::string& key) -> const std::string& { return values.at(columns.at(key)); };
                const bool is_exact = val("exact") == "1";
                exact |= is_exact; ann |= !is_exact;
                if (arm == "triehi" && std::stod(val("recall_available")) != 1.0)
                    throw std::runtime_error("Exact scope lost a true neighbor: " + arm);
                if (!is_exact) ann_hit += std::stod(val("recall_fixed_k"));
                if (!val("total_ms").empty() && std::stod(val("total_ms")) < std::stod(val("resolve_ms")))
                    throw std::runtime_error("Resolve timing outside total timer");
                const std::vector<std::string> stable{val("row"),val("qid"),val("depth"),val("ef"),val("exact"),val("recall_fixed_k"),val("recall_available")};
                if (mode == "all") reference.push_back(stable);
                else if (arm == "triehi" && (count >= reference.size() || stable != reference[count]))
                    throw std::runtime_error("Original exact index reload changed results");
                ++count;
            }
            const auto expected = rows.size() * (arm == "triehi" ? 1 : 2);
            if (count != expected || (arm == "triehi" ? !exact : ann_hit <= 0))
                throw std::runtime_error("Missing original-implementation output rows: " + arm);
        }
        const auto meta = load_json(root / (arm + "_all.csv.build.json"));
        if (meta.at("query_threads") != 1)
            throw std::runtime_error("Query thread metadata contract violated: " + arm);
    }
    std::cout << "PASS original OpenViking extraction, author iRangeGraph/RNSG APIs and root-results pipeline\n";
}
}
int main(int argc, char** argv) {
    try {
        if (argc != 3) throw std::runtime_error("Usage: dsq_fixture create|check DIRECTORY");
        const fs::path root = results_path(argv[2]);
        if (std::string(argv[1]) == "check") { check(root); return 0; }
        if (std::string(argv[1]) != "create") throw std::runtime_error("Unknown fixture action");
        if (fs::exists(root)) throw std::runtime_error("Fixture directory must not already exist");
        fs::create_directories(root);
        Matrix data; data.rows = 256; data.dim = 16; data.values.resize(size_t(data.rows) * data.dim);
        std::mt19937 random(29); std::uniform_real_distribution<float> noise(-.2f, .2f);
        Json paths = Json::array();
        for (uint32_t i = 0; i < data.rows; ++i) {
            for (uint32_t d = 0; d < data.dim; ++d) data.row(i)[d] = float((i % 4) * 2) + noise(random);
            std::string path = i < 3 ? "/small/" : (i % 2 ? "/a/deep/" : "/b/");
            paths.push_back({{"id",i},{"path",path}});
        }
        Matrix queries; queries.rows = 3; queries.dim = data.dim;
        queries.values.resize(size_t(queries.rows) * queries.dim);
        for (uint32_t i = 0; i < queries.rows; ++i)
            std::copy_n(data.row(i * 37), data.dim, queries.row(i));
        save_matrix(root / "base.bin", data); save_matrix(root / "queries.bin", queries);
        save_json(root / "paths.json", paths);
        save_json(root / "scopes.json", Json::array({
            {{"qid",0},{"depth",-1},{"path","/"}},
            {{"qid",1},{"depth",-1},{"path","/a/"}},
            {{"qid",2},{"depth",0},{"path","/b/"}},
            {{"qid",0},{"depth",0},{"path","/small/"}},
            {{"qid",1},{"depth",0},{"path","/a/"}}}));
        save_json(root / "config.json", {{"M",8},{"ef_construction",32},{"threads",2},
            {"k",5},{"seed",0},{"warmup",1},{"repeats",1},{"search_efs",{20,100}},
            {"rnsg",{{"knng_k",20},{"range_step",32},{"ef_max",32},{"trunc_size",32}}}});
        std::cout << "Created native fixture at " << root << '\n';
    } catch (const std::exception& e) { std::cerr << "fixture: " << e.what() << '\n'; return 1; }
}
