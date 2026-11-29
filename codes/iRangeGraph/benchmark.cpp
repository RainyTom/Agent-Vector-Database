#include "common.hpp"
#include "include/construction.h"
#include "include/iRG_search.h"

namespace {
using dsq::Json;

Json data_identity(const dsq::Options& options, const dsq::Input& input) {
    return {{"path", dsq::fs::weakly_canonical(options.data).string()},
            {"bytes", dsq::fs::file_size(options.data)},
            {"mtime", dsq::fs::last_write_time(options.data).time_since_epoch().count()},
            {"rows", input.data.rows}, {"dim", input.data.dim}};
}

void require_native_int(unsigned value, const char* name) {
    if (!value || value > unsigned(INT32_MAX))
        throw std::runtime_error(std::string(name) + " must fit a positive native int");
}
} // namespace

int main(int argc, char** argv) {
    try {
        auto options = dsq::parse_options(argc, argv);
        auto input = dsq::load_input(options);
        require_native_int(options.m, "M");
        require_native_int(options.ef_construction, "ef_construction");
        require_native_int(options.k, "k");
        require_native_int(input.data.dim, "dimension");
        for (auto ef : options.efs) require_native_int(ef, "search ef");
        const dsq::DirectoryRanges ranges(input.paths);
        ranges.validate(input.work);
        const auto identity = data_identity(options, input);
        const std::string metadata_path = options.index + ".driver.json";
        const bool converted = dsq::fs::path(options.data).extension() == ".fvecs";
        const std::string vector_path = converted ? options.index + ".vectors.bin" : options.data;
        double build_seconds = 0;
        double data_load_seconds = 0;
        double conversion_seconds = 0;
        options.extra["arm"] = "iRangeGraph";
        options.extra["implementation"] = "original iRangeGraph_Build / iRangeGraph_Search";
        options.extra["rng"] = "author wall-clock seeded default_random_engine; --seed is not applied";
        options.extra["exact_fallback"] = false;

        if (options.mode != "search") {
            if (converted) {
                const double start = dsq::now_ms();
                dsq::save_matrix(vector_path, input.data);
                conversion_seconds = (dsq::now_ms() - start) / 1000.0;
            }
            // The common matrix is for schema/format handling, not a second native data store.
            std::vector<float>().swap(input.data.values);
            {
                iRangeGraph::DataLoader storage;
                const double load_start = dsq::now_ms();
                storage.LoadData(vector_path);
                data_load_seconds = (dsq::now_ms() - load_start) / 1000.0;
                const double build_start = dsq::now_ms();
                iRangeGraph::iRangeGraph_Build<float> index(&storage, int(options.m),
                                                          int(options.ef_construction));
                index.max_threads = options.threads;
                index.buildandsave(options.index);
                build_seconds = (dsq::now_ms() - build_start) / 1000.0;
            }
            dsq::save_json(metadata_path,
                {{"format", "original-irangegraph-driver-v1"}, {"data", identity},
                 {"M", options.m}, {"ef_construction", options.ef_construction},
                 {"build_s", build_seconds}, {"data_load_s", data_load_seconds},
                 {"conversion_s", conversion_seconds}});
        } else {
            const auto metadata = dsq::load_json(metadata_path);
            if (metadata.at("format") != "original-irangegraph-driver-v1" ||
                metadata.at("data") != identity || metadata.at("M") != options.m)
                throw std::runtime_error("Native index driver metadata/data/M mismatch");
            options.ef_construction = metadata.at("ef_construction").get<unsigned>();
            data_load_seconds = metadata.at("data_load_s").get<double>();
            conversion_seconds = metadata.at("conversion_s").get<double>();
            std::vector<float>().swap(input.data.values);
        }
        options.extra["data_load_s"] = data_load_seconds;
        options.extra["conversion_s"] = conversion_seconds;
        if (options.mode == "build") {
            dsq::write_build_metrics(options, build_seconds);
            return 0;
        }

        iRangeGraph::DataLoader storage;
        const double load_start = dsq::now_ms();
        iRangeGraph::iRangeGraph_Search<float> index(vector_path, options.index,
                                                   &storage, int(options.m));
        options.extra["index_load_s"] = (dsq::now_ms() - load_start) / 1000.0;
        dsq::write_build_metrics(options, build_seconds);
        std::vector<uint32_t> ids;
        ids.reserve(options.k);
        dsq::benchmark(options, input, [&](const dsq::WorkItem& work, unsigned ef) {
            ids.clear();
            if (work.l > work.r) return dsq::QueryResult{ids, 0, false};
            const double resolve_start = dsq::now_ms();
            auto nodes = index.tree->range_filter(index.tree->root, int(work.l), int(work.r));
            const double resolve_ms = dsq::now_ms() - resolve_start;
            auto result = index.TopDown_nodeentries_search(nodes, input.queries.row(work.query_id),
                int(ef), int(options.k), int(work.l), int(work.r), int(options.m));
            ids.resize(result.size());
            // The native max-heap yields farthest first; expose its IDs nearest first.
            for (size_t i = ids.size(); i > 0; --i) {
                ids[i - 1] = uint32_t(result.top().second);
                result.pop();
            }
            return dsq::QueryResult{ids, resolve_ms, false};
        }, build_seconds);
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "iRangeGraph: " << error.what() << '\n';
        return 1;
    }
}
