#include "common.hpp"

namespace {
using namespace dsq;
std::vector<std::string> fields(const std::string& line) {
    std::vector<std::string> out; std::string current; bool quoted = false;
    for (size_t i = 0; i < line.size(); ++i) {
        const char c = line[i];
        if (c == '"') {
            if (quoted && i + 1 < line.size() && line[i + 1] == '"') { current += c; ++i; }
            else quoted = !quoted;
        } else if (c == ',' && !quoted) { out.push_back(std::move(current)); current.clear(); }
        else if (c != '\r') current += c;
    }
    if (quoted) throw std::runtime_error("Unterminated CSV quoting");
    out.push_back(std::move(current)); return out;
}
struct Stats {
    size_t count = 0;
    double fixed = 0, available = 0, resolve = 0, search = 0, total = 0, build = 0, rss = 0;
    size_t measured = 0, aggregate = 0;
    bool rss_available = false;
    std::vector<double> times;
    std::vector<unsigned> scopes;
};
double number(const std::string& s) {
    size_t end = 0; const auto x = std::stod(s, &end);
    if (end != s.size() || !std::isfinite(x)) throw std::runtime_error("Invalid CSV number: " + s);
    return x;
}
}
int main(int argc, char** argv) {
    try {
        if (argc < 4 || std::string(argv[1]) != "--output")
            throw std::runtime_error("Usage: dsq_summary --output summary.csv arm1.csv arm2.csv ...");
        using Key = std::tuple<std::string, int, unsigned, unsigned, unsigned, unsigned, unsigned, unsigned, unsigned>;
        std::map<Key, Stats> groups;
        for (int arg = 3; arg < argc; ++arg) {
            std::ifstream f(argv[arg]); if (!f) throw std::runtime_error("Cannot open result CSV");
            std::string line; if (!std::getline(f, line)) throw std::runtime_error("Empty result CSV");
            const auto headers = fields(line); std::map<std::string, size_t> col;
            for (size_t i = 0; i < headers.size(); ++i) col.emplace(headers[i], i);
            for (const auto* required : {"arm","depth","ef","exact","recall_fixed_k","recall_available","resolve_ms","search_ms","total_ms","build_s","peak_rss_gib","scope_size","seed","M","ef_construction","k","build_threads"})
                if (!col.contains(required)) throw std::runtime_error(std::string("Missing CSV column: ") + required);
            while (std::getline(f, line)) {
                if (line.empty()) continue;
                const auto row = fields(line);
                if (row.size() != headers.size()) throw std::runtime_error("CSV row/header width mismatch");
                const auto cell = [&](const std::string& s) -> const std::string& { return row.at(col.at(s)); };
                auto& a = groups[{cell("arm"), std::stoi(cell("depth")), positive_unsigned(cell("ef"),true),
                    positive_unsigned(cell("exact"),true), positive_unsigned(cell("seed"),true),
                    positive_unsigned(cell("M"),true), positive_unsigned(cell("ef_construction"),true),
                    positive_unsigned(cell("k")), positive_unsigned(cell("build_threads"))}];
                ++a.count; a.fixed += number(cell("recall_fixed_k")); a.available += number(cell("recall_available"));
                if (!cell("total_ms").empty()) {
                    ++a.measured;
                    a.resolve += number(cell("resolve_ms")); a.search += number(cell("search_ms"));
                    a.total += number(cell("total_ms")); a.times.push_back(number(cell("total_ms")));
                } else {
                    ++a.aggregate;
                    a.total += number(cell("aggregate_mean_ms"));
                }
                a.scopes.push_back(positive_unsigned(cell("scope_size"), true));
                a.build = std::max(a.build, number(cell("build_s")));
                if (!cell("peak_rss_gib").empty()) {
                    a.rss_available = true; a.rss = std::max(a.rss, number(cell("peak_rss_gib")));
                }
            }
        }
        if (groups.empty()) throw std::runtime_error("No result rows");
        const auto output_path = results_path(argv[2]);
        make_parent(output_path); std::ofstream out(output_path); out.exceptions(std::ios::failbit | std::ios::badbit);
        out << "arm,depth,ef,exact,seed,M,ef_construction,k,build_threads,n,recall_fixed_k,recall_available,resolve_mean_ms,search_mean_ms,total_mean_ms,total_p50_ms,total_p95_ms,total_p99_ms,scope_min,scope_median,scope_max,build_s,process_peak_rss_gib\n" << std::setprecision(12);
        for (auto& [key, a] : groups) {
            const auto& [arm, depth, ef, exact, seed, m, efc, k, threads] = key;
            std::sort(a.times.begin(), a.times.end()); std::sort(a.scopes.begin(), a.scopes.end());
            const auto quantile = [&](double p) { return a.times.at(std::max<size_t>(1, size_t(std::ceil(p * a.times.size()))) - 1); };
            out << arm << ',' << depth << ',' << ef << ',' << exact << ',' << seed << ',' << m << ',' << efc << ',' << k << ',' << threads << ',' << a.count << ','
                << a.fixed / a.count << ',' << a.available / a.count << ',';
            if (a.measured) out << a.resolve / a.measured;
            out << ',';
            if (a.measured) out << a.search / a.measured;
            out << ',' << a.total / a.count << ',';
            if (!a.aggregate) out << quantile(.5);
            out << ',';
            if (!a.aggregate) out << quantile(.95);
            out << ',';
            if (!a.aggregate) out << quantile(.99);
            out << ',';
            out << a.scopes.front() << ',' << a.scopes[(a.scopes.size()-1)/2] << ',' << a.scopes.back() << ',' << a.build << ',';
            if (a.rss_available) out << a.rss;
            out << '\n';
        }
        std::cout << "Wrote " << groups.size() << " groups to " << argv[2] << '\n';
    } catch (const std::exception& e) { std::cerr << "summary: " << e.what() << '\n'; return 1; }
}
