#include "common.hpp"

namespace {
using namespace dsq;
std::string quote(const std::string& s) {
    std::string out = "'";
    for (char c : s) out += c == '\'' ? "'\\''" : std::string(1, c);
    return out + "'";
}
void invoke(const std::string& binary, const std::vector<std::string>& args, const fs::path& log) {
    std::string command = quote(binary);
    for (const auto& arg : args) command += " " + quote(arg);
    command += " >" + quote(log.string()) + " 2>&1";
    if (std::system(command.c_str()) != 0)
        throw std::runtime_error("Original rnsg-new failed; inspect " + log.string());
}
void fvecs(const fs::path& path, const Matrix& data) {
    std::ofstream out(path, std::ios::binary); out.exceptions(std::ios::badbit | std::ios::failbit);
    for (uint32_t i = 0; i < data.rows; ++i) {
        out.write(reinterpret_cast<const char*>(&data.dim), 4);
        out.write(reinterpret_cast<const char*>(data.row(i)), std::streamsize(data.dim) * 4);
    }
}
std::vector<std::string> csv_fields(const std::string& line) {
    std::vector<std::string> out; std::string value; bool quoted = false;
    for (char c : line) {
        if (c == '"') quoted = !quoted;
        else if (c == ',' && !quoted) { out.push_back(value); value.clear(); }
        else if (c != '\r') value += c;
    }
    out.push_back(value); return out;
}
}
int main(int argc, char** argv) {
    try {
        auto options = dsq::parse_options(argc, argv);
        auto input = dsq::load_input(options);
        const auto controls = options.extra.value("rnsg", dsq::Json::object());
        const auto raw = dsq::results_path(options.index + ".raw");
        dsq::fs::create_directories(raw);
        const auto binary = (dsq::fs::read_symlink("/proc/self/exe").parent_path() / "rnsg-new").string();
        const auto initial_cwd = dsq::fs::current_path();
        const auto data_path = raw / "base.fvecs", labels = raw / "labels.json";
        const auto knng = raw / "knng.graph";
        const auto graph = dsq::fs::path(options.index);
        const dsq::Json identity = {{"path",dsq::fs::weakly_canonical(options.data).string()},
            {"bytes",dsq::fs::file_size(options.data)}, {"rows",input.data.rows}, {"dim",input.data.dim},
            {"mtime",dsq::fs::last_write_time(options.data).time_since_epoch().count()}};
        if (options.mode == "search" && dsq::load_json(options.index + ".driver.json").at("data") != identity)
            throw std::runtime_error("Saved RNSG index belongs to another dataset");
        dsq::fs::current_path(raw); // Author logger writes logs/ relative to cwd.
        if (options.mode != "search") {
            fvecs(data_path, input.data);
            std::ofstream label_file(labels); label_file.exceptions(std::ios::failbit | std::ios::badbit);
            label_file << '[';
            for (uint32_t i = 0; i < input.data.rows; ++i) { if (i) label_file << ','; label_file << i; }
            label_file << "]\n";
        } else if (!dsq::fs::exists(data_path) || !dsq::fs::exists(graph)) {
            throw std::runtime_error("Search requires the original run's raw data and index");
        }
        struct Group { int depth; unsigned repeat; std::vector<size_t> rows; dsq::fs::path queries, ranges, params, curve; };
        std::vector<Group> groups;
        if (options.mode != "build") for (unsigned repeat = 0; repeat < options.repeats; ++repeat) for (int depth : {-1, 0}) {
            Group group; group.depth = depth; group.repeat = repeat;
            for (size_t i = 0; i < input.work.size(); ++i) if (input.work[i].depth == depth) group.rows.push_back(i);
            if (group.rows.empty()) continue;
            const auto dir = raw / (std::string(depth == -1 ? "rec_" : "nonrec_") + std::to_string(repeat)); dsq::fs::create_directories(dir);
            group.queries = dir / "queries.fvecs"; group.ranges = dir / "ranges.json";
            group.params = dir / "params.csv"; group.curve = dir / "native.csv";
            dsq::Matrix queries; queries.rows = uint32_t(group.rows.size()); queries.dim = input.queries.dim;
            queries.values.resize(size_t(queries.rows) * queries.dim);
            dsq::Json ranges = dsq::Json::array();
            for (size_t i = 0; i < group.rows.size(); ++i) {
                const auto& w = input.work[group.rows[i]];
                std::copy_n(input.queries.row(w.query_id), queries.dim, queries.row(uint32_t(i)));
                ranges.push_back(w.l); ranges.push_back(w.r);
            }
            fvecs(group.queries, queries); dsq::save_json(group.ranges, ranges);
            std::ofstream params(group.params); params.exceptions(std::ios::failbit | std::ios::badbit);
            params << "run_id,selectivity,selectivity_label,topk,beam_size,trunc_size,qrange_file,groundtruth_file,result_file\n";
            for (auto ef : options.efs) params << "ef" << ef << ",,scope," << options.k << ',' << ef << ','
                << controls.value("trunc_size",64u) << ',' << group.ranges.string() << ",," << (dir / ("ids_" + std::to_string(ef) + ".json")).string() << '\n';
            groups.push_back(std::move(group));
        }
        // Keep workload and GT, release the parent copy before author processes load data.
        input.data.values.clear(); input.data.values.shrink_to_fit();
        input.queries.values.clear(); input.queries.values.shrink_to_fit();
        const std::string threads = std::to_string(options.threads);
        double build_s = 0;
        if (options.mode != "search") {
            const auto start = dsq::now_ms();
            invoke(binary, {"knng","--dataset_file",data_path.string(),"-k",std::to_string(controls.value("knng_k",128u)),
                "--graph_file",knng.string(),"--threads",threads}, raw / "knng.log");
            invoke(binary, {"build","--dataset_file",data_path.string(),"--knng_file",knng.string(),
                "--label_file",labels.string(),"--index_file",graph.string(),"--range_step",std::to_string(controls.value("range_step",1500u)),
                "--ef_max",std::to_string(controls.value("ef_max",200u)),"--threads",threads}, raw / "build.log");
            build_s = (dsq::now_ms() - start) / 1000;
            dsq::save_json(options.index + ".driver.json", {{"data",identity},{"build_s",build_s}});
        }
        else build_s = dsq::load_json(options.index + ".driver.json").at("build_s");
        options.extra["warmup"] = "author query_batch lifecycle unchanged; shared warmup not injected";
        options.extra["arm"] = "RNSG";
        options.extra["implementation"] = "unmodified author rnsg-new CLI (EnhancedRNSG build/RNSG query)";
        options.extra["requested_M"] = options.m;
        options.extra["requested_ef_construction"] = options.ef_construction;
        options.m = 0; options.ef_construction = 0;
        options.extra["build_time_scope"] = "author knng+build process wall time including their loads; conversion excluded";
        options.extra["seed_control"] = "author implementation unchanged; shared seed not forwarded";
        options.extra["memory_scope"] = "wrapper process peak only; not author process RSS";
        dsq::write_build_metrics(options, build_s);
        if (options.mode == "build") { dsq::fs::current_path(initial_cwd); return 0; }
        std::ofstream out(options.output); out.exceptions(std::ios::failbit | std::ios::badbit);
        out << "arm,row,qid,depth,ef,k,scope_size,exact,recall_fixed_k,recall_available,resolve_ms,search_ms,total_ms,build_s,peak_rss_gib,seed,build_threads,M,ef_construction,repeat,timing_scope,aggregate_mean_ms\n" << std::setprecision(12);
        for (const auto& group : groups) {
            invoke(binary, {"query_batch","--dataset_file",data_path.string(),"--index_file",graph.string(),
                "--query_file",group.queries.string(),"--label_file",labels.string(),
                "--batch_params_file",group.params.string(),"--batch_csv",group.curve.string(),
                "--threads",threads}, group.curve.parent_path() / "query.log");
            std::ifstream curve(group.curve); std::string line; std::getline(curve, line);
            const auto head = csv_fields(line); std::map<std::string,size_t> col;
            for (size_t i = 0; i < head.size(); ++i) col[head[i]] = i;
            while (std::getline(curve, line)) {
                const auto values = csv_fields(line);
                if (values.at(col.at("status")) != "completed") throw std::runtime_error("Incomplete author query batch");
                const auto ef = values.at(col.at("beam_size"));
                const auto ids = dsq::load_json(values.at(col.at("result_file"))).get<std::vector<uint32_t>>();
                if (ids.size() != group.rows.size() * options.k) throw std::runtime_error("Original result size differs from query workload");
                const double mean_ms = std::stod(values.at(col.at("average_query_time_ns"))) / 1e6;
                for (size_t i = 0; i < group.rows.size(); ++i) {
                    const auto row = group.rows[i]; const auto& w = input.work[row];
                    std::set<uint32_t> valid;
                    for (unsigned j = 0; j < options.k; ++j) {
                        const auto id = ids[i*options.k+j];
                        if (w.l <= w.r && id >= w.l && id <= w.r) valid.insert(id);
                    }
                    unsigned hit = 0;
                    for (auto id : valid) if (std::find(w.gt.begin(),w.gt.end(),int32_t(id)) != w.gt.end()) ++hit;
                    const auto available = std::min(options.k, dsq::scope_size(w));
                    out << "RNSG," << row << ',' << w.query_id << ',' << w.depth << ',' << ef << ',' << options.k << ',' << dsq::scope_size(w)
                        << ",0," << double(hit)/options.k << ',' << (available ? double(hit)/available : 1.0)
                        << ",,,," << build_s << ",," << options.seed << ',' << options.threads << ",0,0," << group.repeat << ",aggregate," << mean_ms << '\n';
                }
            }
        }
        dsq::fs::current_path(initial_cwd);
    } catch (const std::exception& e) { std::cerr << "original RNSG runner: " << e.what() << '\n'; return 1; }
}
