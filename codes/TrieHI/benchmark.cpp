// SPDX-License-Identifier: AGPL-3.0
#include "common.hpp"
#include "common/io_utils.h"
#include "index/detail/scalar/bitmap_holder/dir_index.h"
#include "index/detail/vector/common/bruteforce.h"

namespace {
namespace fs = std::filesystem;

// Only input conversion, native API invocation, persistence framing, and result
// conversion live here. The extracted OpenViking sources implement all search.
class NativeIndex {
    std::shared_ptr<vectordb::BruteForceMeta> meta_;
    std::unique_ptr<vectordb::BruteforceSearch> vectors_;
    std::map<std::string, vectordb::Bitmap> postings_;
    vectordb::DirIndex directories_;
    vectordb::Bitmap filter_;
    std::vector<const vectordb::Bitmap*> leaves_;
    std::vector<uint64_t> labels_;
    std::vector<float> scores_;
    std::vector<uint32_t> ids_;

    void bind_postings() {
        for (const auto& [path, bitmap] : postings_)
            directories_.add_key(path, &bitmap);
    }

public:
    explicit NativeIndex(const dsq::Input& input)
        : meta_(std::make_shared<vectordb::BruteForceMeta>()) {
        meta_->index_type = "flat";
        meta_->dimension = input.data.dim;
        meta_->max_element_count = input.data.rows;
        meta_->distance_type = "l2";
        meta_->quantization_type = "float";
        meta_->enable_sparse = false;
    }

    void build(const dsq::Input& input) {
        vectors_ = std::make_unique<vectordb::BruteforceSearch>(meta_);
        // Native mutation APIs are serial; do not parallelize them.
        for (uint32_t id = 0; id < input.data.rows; ++id) {
            vectors_->add_point(input.data.row(id), id);
            const int offset = vectors_->get_offset_by_label(id);
            if (offset < 0) throw std::runtime_error("Native vector offset missing");
            postings_[input.paths[id]].Set(static_cast<uint32_t>(offset));
        }
        bind_postings();
    }

    void save(const fs::path& directory) {
        fs::create_directories(directory);
        vectors_->save(directory);
        if (meta_->save_to_file((directory / "vector_meta.json").string()) != 0)
            throw std::runtime_error("Cannot save native vector metadata");
        std::ofstream out(directory / "directory.data", std::ios::binary);
        out.exceptions(std::ios::failbit | std::ios::badbit);
        const uint64_t count = postings_.size();
        vectordb::write_bin(out, count);
        for (auto& [path, bitmap] : postings_) {
            std::string serialized;
            bitmap.SerializeToString(serialized);
            vectordb::write_str(out, path);
            vectordb::write_str(out, serialized);
        }
        directories_.serialize_to_stream(out);
        out.close();
    }

    void load(const fs::path& directory, const dsq::Input& input) {
        if (meta_->init_from_file((directory / "vector_meta.json").string()) != 0)
            throw std::runtime_error("Cannot load native vector metadata");
        if (meta_->dimension != input.data.dim ||
            meta_->element_count != input.data.rows ||
            meta_->distance_type != "l2" || meta_->quantization_type != "float" ||
            meta_->enable_sparse)
            throw std::runtime_error("Native snapshot does not match dense L2 input");
        vectors_ = std::make_unique<vectordb::BruteforceSearch>(meta_);
        vectors_->load(directory);
        if (vectors_->get_data_num() != input.data.rows)
            throw std::runtime_error("Native snapshot row count mismatch");
        std::ifstream in(directory / "directory.data", std::ios::binary);
        in.exceptions(std::ios::failbit | std::ios::badbit);
        uint64_t count = 0;
        vectordb::read_bin(in, count);
        for (uint64_t i = 0; i < count; ++i) {
            std::string path, serialized;
            vectordb::read_str(in, path);
            vectordb::read_str(in, serialized);
            postings_[path].ParseFromString(serialized);
        }
        directories_.parse_from_stream(in);
        // The official FieldBitmapGroup loader likewise restores non-owning
        // leaf bindings with add_key after loading bitmap payloads and trie.
        bind_postings();
    }

    dsq::QueryResult query(const dsq::Input& input, const dsq::WorkItem& work,
                           unsigned k) {
        const double start = dsq::now_ms();
        leaves_.clear();
        filter_.clear();
        directories_.get_merged_bitmaps(work.path, work.depth, leaves_);
        filter_.FastUnion(leaves_);
        const double resolve_ms = dsq::now_ms() - start;
        labels_.clear();
        scores_.clear();
        vectors_->search_knn(input.queries.row(work.query_id), k, &filter_,
                             nullptr, labels_, scores_);
        ids_.clear();
        ids_.reserve(labels_.size());
        for (uint64_t label : labels_) ids_.push_back(static_cast<uint32_t>(label));
        return {ids_, resolve_ms, true};
    }
};
} // namespace

int main(int argc, char** argv) {
    try {
        auto options = dsq::parse_options(argc, argv);
        auto input = dsq::load_input(options);
        options.extra["arm"] = "TrieHI";
        options.extra["implementation"] = "OpenViking DirIndex + Bitmap::FastUnion + BruteforceSearch";
        options.extra["directory_algorithm"] = "leaf_bitmap DFS, not per-node Inc aggregation";
        options.extra["vector_execution"] = "native exact float32 squared L2";
        options.extra["ann"] = false;
        options.extra["official_pg_ivf"] = "not present in extracted implementation";
        options.extra["ef_ignored"] = true;
        options.extra["requested_search_efs"] = options.efs;
        options.extra["requested_threads"] = options.threads;
        options.extra["persistence"] = "native vector save/load; native bitmap/trie serialization with leaf rebinding";
        options.extra["build_parallelism"] = "serial native mutation APIs";
        options.threads = 1;
        options.m = 0;
        options.ef_construction = 0;
        options.efs = {0}; // Explicitly unused, not an ANN search budget.
        dsq::setup_threads(1);
        NativeIndex index(input);
        double build_seconds = 0;
        if (options.mode == "search") {
            index.load(options.index, input);
        } else {
            const double start = dsq::now_ms();
            index.build(input);
            build_seconds = (dsq::now_ms() - start) / 1000.0;
            index.save(options.index);
        }
        dsq::write_build_metrics(options, build_seconds);
        if (options.mode != "build") {
            dsq::benchmark(options, input,
                [&](const dsq::WorkItem& work, unsigned) {
                    return index.query(input, work, options.k);
                }, build_seconds);
        }
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "TrieHI: " << error.what() << '\n';
        return 1;
    }
}
