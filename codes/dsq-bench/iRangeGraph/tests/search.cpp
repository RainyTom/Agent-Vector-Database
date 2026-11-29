#include "iRG_search.h"

std::unordered_map<std::string, std::string> paths;

const int query_K = 10;
int M;

void Generate(iRangeGraph::DataLoader &storage)
{
    storage.LoadData(paths["data_vector"]);
    iRangeGraph::QueryGenerator generator(storage.data_nb, storage.query_nb);
    generator.GenerateRange(paths["range_saveprefix"]);
    storage.LoadQueryRange(paths["range_saveprefix"]);
    generator.GenerateGroundtruth(paths["groundtruth_saveprefix"], storage);
}

void init()
{
    // data vectors should be sorted by the attribute values in ascending order
    paths["data_vector"] = "";

    paths["query_vector"] = "";
    // the path of document where range files are saved
    paths["range_saveprefix"] = "";
    // the path of document where groundtruth files are saved
    paths["groundtruth_saveprefix"] = "";
    // the path where index file is saved
    paths["index"] = "";
    // the path of document where search result files are saved
    paths["result_saveprefix"] = "";
    // M is the maximum out-degree same as index build
}

int main(int argc, char **argv)
{
    // init();

    for (int i = 0; i < argc; i++)
    {
        std::string arg = argv[i];
        if (arg == "--data_path")
            paths["data_vector"] = argv[i + 1];
        if (arg == "--query_path")
            paths["query_vector"] = argv[i + 1];
        if (arg == "--range_saveprefix")
            paths["range_saveprefix"] = argv[i + 1];
        if (arg == "--groundtruth_saveprefix")
            paths["groundtruth_saveprefix"] = argv[i + 1];
        if (arg == "--index_file")
            paths["index"] = argv[i + 1];
        if (arg == "--result_saveprefix")
            paths["result_saveprefix"] = argv[i + 1];
        if (arg == "--M")
            M = std::stoi(argv[i + 1]);
    }

    if (argc != 15)
        throw Exception("please check input parameters");

    iRangeGraph::DataLoader storage;
    storage.query_K = query_K;
    storage.LoadQuery(paths["query_vector"]);
    // exp2 patch: generate only when the prefix has NO range file at all
    // (0..9 / 17). A per-suffix check would regenerate for per-depth prefixes
    // that legitimately contain only 0.bin or only 17.bin, overwriting the
    // user-provided ranges and self-computed GT with random ranges + L2 GT.
    bool have_range = false;
    for (int i = 0; i <= 9 && !have_range; i++)
        have_range = std::filesystem::exists(
            paths["range_saveprefix"] + std::to_string(i) + ".bin");
    have_range = have_range || std::filesystem::exists(
        paths["range_saveprefix"] + "17.bin");
    if (!have_range)
        Generate(storage);
    storage.LoadQueryRange(paths["range_saveprefix"]);
    storage.LoadGroundtruth(paths["groundtruth_saveprefix"]);

    iRangeGraph::iRangeGraph_Search<float> index(paths["data_vector"], paths["index"], &storage, M);
    // searchefs can be adjusted
    // exp2: base grid {400,200,100,50,20,10} plus 800/1600 to check whether the
    // low recall at ef=400 is parameter-bound or graph-quality-bound.
    std::vector<int> SearchEF = {1600, 800, 400, 200, 100, 50, 20, 10};
    index.search(SearchEF, paths["result_saveprefix"], M);
}