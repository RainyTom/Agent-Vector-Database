// SPDX-License-Identifier: AGPL-3.0
// ARXIV-Dir Single/Multi 两臂 iRangeGraph 驱动（验证模式，一次建图）。
// 语义：Single/Multi 都读同一 workload 格式（rows: qid/depth/path/l/r/gt[item ids ≤k, -1 pad]/C）。
// 搜索：range_filter → TopDown_nodeentries_search(query_k = N 物理行) → 截 N → 按 item 去重取前 k。
// 计时：端到端 per query（filter + 搜索 + 截断 + 去重）。
#include "common.hpp"
#include "include/iRG_search.h"
#include "include/construction.h"

#include <iostream>
#include <sstream>

namespace {
namespace fs = std::filesystem;

struct Args {
    std::string data, queries, workload, index, output, mode = "search", arm = "Single";
    unsigned M = 64, ef_construction = 400, threads = 16, k = 10, repeat = 1;
    std::vector<unsigned> efs{100, 200, 400};
    std::vector<unsigned> ns{10, 20, 30, 50};
};

Args parse(int argc, char** argv) {
    Args a;
    for (int i = 1; i < argc; ++i) {
        std::string key = argv[i];
        auto val = [&](const char* what) -> std::string {
            if (i + 1 == argc) throw std::runtime_error(std::string("missing value for ") + what);
            return argv[++i];
        };
        if (key == "--data") a.data = val(key.c_str());
        else if (key == "--queries") a.queries = val(key.c_str());
        else if (key == "--workload") a.workload = val(key.c_str());
        else if (key == "--index") a.index = val(key.c_str());
        else if (key == "--output") a.output = val(key.c_str());
        else if (key == "--arm") a.arm = val(key.c_str());
        else if (key == "--mode") a.mode = val(key.c_str());
        else if (key == "--M") a.M = std::stoul(val(key.c_str()));
        else if (key == "--ef-construction") a.ef_construction = std::stoul(val(key.c_str()));
        else if (key == "--threads") a.threads = std::stoul(val(key.c_str()));
        else if (key == "--k") a.k = std::stoul(val(key.c_str()));
        else if (key == "--repeat") a.repeat = std::stoul(val(key.c_str()));
        else if (key == "--efs") {
            a.efs.clear();
            std::istringstream ss(val(key.c_str()));
            std::string t;
            while (std::getline(ss, t, ',')) a.efs.push_back(std::stoul(t));
        } else if (key == "--Ns") {
            a.ns.clear();
            std::istringstream ss(val(key.c_str()));
            std::string t;
            while (std::getline(ss, t, ',')) a.ns.push_back(std::stoul(t));
        } else throw std::runtime_error("unknown arg " + key);
    }
    if (a.mode != "build" && a.mode != "search") throw std::runtime_error("--mode build|search");
    return a;
}
} // namespace

int main(int argc, char** argv) {
    try {
        Args a = parse(argc, argv);
        omp_set_dynamic(0);
        omp_set_num_threads(int(a.threads));

        if (a.mode == "build") {
            iRangeGraph::DataLoader storage;
            storage.LoadData(a.data);
            iRangeGraph::iRangeGraph_Build<float> build(&storage, int(a.M), int(a.ef_construction));
            build.max_threads = a.threads;
            const double t0 = dsq::now_ms();
            build.buildandsave(a.index);
            const double build_s = (dsq::now_ms() - t0) / 1000.0;
            const double rss = dsq::peak_rss_gib();
            std::cout << "build_s=" << build_s << " peak_rss_gib=" << rss << std::endl;
            return 0;
        }

        // ---- search ----
        dsq::Matrix queries = dsq::load_matrix(a.queries);
        dsq::Json wl = dsq::load_json(a.workload);
        auto& paths = wl.at("paths");
        std::vector<uint32_t> order(paths.size());
        for (size_t i = 0; i < paths.size(); ++i) order[i] = paths[i].get<uint32_t>();
        struct Row { unsigned qid; int depth; uint32_t l, r; long long C; std::vector<int32_t> gt; bool control; };
        std::vector<Row> rows;
        for (const auto& r : wl.at("rows")) {
            Row w;
            w.qid = r.at("qid").get<unsigned>();
            w.depth = r.at("depth").get<int>();
            w.l = r.at("l").get<uint32_t>();
            w.r = r.at("r").get<uint32_t>();
            w.C = r.value("C", 0LL);
            w.gt = r.value("gt", std::vector<int32_t>{});
            w.control = r.value("control", false);
            rows.push_back(std::move(w));
        }

        iRangeGraph::DataLoader storage;
        const double load_start = dsq::now_ms();
        iRangeGraph::iRangeGraph_Search<float> index(a.data, a.index, &storage, int(a.M));
        const double load_s = (dsq::now_ms() - load_start) / 1000.0;
        std::cout << "index_load_s=" << load_s << std::endl;

        std::ofstream csv(a.output);
        csv.exceptions(std::ios::failbit | std::ios::badbit);
        csv << "arm,row,qid,depth,N,ef,k,scope_rows,physical_returned,items_returned,"
               "recall_fixed_k,recall_available,resolve_ms,search_ms,total_ms,repeat,timing_scope\n";
        csv << std::setprecision(12);
        const std::string& arm = a.arm;
        std::vector<uint32_t> ids;
        ids.reserve(a.k);
        for (unsigned ef : a.efs) {
            for (unsigned N : a.ns) {
                for (unsigned rep = 0; rep < a.repeat; ++rep) {
                    for (size_t row = 0; row < rows.size(); ++row) {
                        const Row& w = rows[row];
                        const double t0 = dsq::now_ms();
                        unsigned phys = 0, items = 0, hit = 0;
                        if (w.l <= w.r) {
                            const double rs = dsq::now_ms();
                            auto nodes = index.tree->range_filter(index.tree->root,
                                                                  int(w.l), int(w.r));
                            const double resolve_ms = dsq::now_ms() - rs;
                            auto result = index.TopDown_nodeentries_search(
                                nodes, queries.row(w.qid), int(ef), int(N),
                                int(w.l), int(w.r), int(a.M));
                            const double search_ms = dsq::now_ms() - rs - resolve_ms;
                            // max-heap: farthest first → 反转成 nearest first
                            std::vector<uint32_t> phys_rows;
                            phys_rows.reserve(result.size());
                            while (!result.empty()) { phys_rows.push_back(uint32_t(result.top().second)); result.pop(); }
                            std::reverse(phys_rows.begin(), phys_rows.end());
                            phys = unsigned(phys_rows.size());
                            ids.clear();
                            for (uint32_t pr : phys_rows) {
                                uint32_t item = order[pr];
                                if (std::find(ids.begin(), ids.end(), item) == ids.end()) {
                                    ids.push_back(item);
                                    if (ids.size() == a.k) break;
                                }
                            }
                            items = unsigned(ids.size());
                            for (uint32_t id : ids)
                                if (std::find(w.gt.begin(), w.gt.end(), int32_t(id)) != w.gt.end()) ++hit;
                            const auto available = std::min<long long>(a.k, w.C);
                            const double total = dsq::now_ms() - t0;
                            csv << arm << ',' << row << ',' << w.qid << ',' << w.depth << ',' << N << ','
                                << ef << ',' << a.k << ',' << (w.l <= w.r ? w.r - w.l + 1 : 0) << ','
                                << phys << ',' << items << ','
                                << double(hit) / a.k << ','
                                << (available ? double(hit) / available : 1.0) << ','
                                << resolve_ms << ',' << search_ms << ',' << total << ','
                                << rep << ",per_query\n";
                            continue;
                        }
                        const double total = dsq::now_ms() - t0;
                        csv << arm << ',' << row << ',' << w.qid << ',' << w.depth << ',' << N << ','
                            << ef << ',' << a.k << ",0,0,0,0,1,0,0," << total << ','
                            << rep << ",per_query\n";
                    }
                }
            }
        }
        std::cout << "wrote " << a.output << std::endl;
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "irg_mp: " << error.what() << '\n';
        return 1;
    }
}
