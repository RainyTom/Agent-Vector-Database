#!/usr/bin/env bash
# 每 30 分钟重试一次 dir-vector-dataset 的大文件下载（Drive 配额 24h 滚动）。
# 拿到任一文件立即退出码 42 由上层判定；本脚本自循环直到两个文件齐。
set -u
R="C:/Users/24809/PersonalWorkspace/ScholarWorkspace/agent-memory-system-with-vector-database"
D="$R/data/dir-vector-dataset"
mkdir -p "$D/ARXIV-Dir" "$D/WIKI-Dir"
export HTTPS_PROXY=http://127.0.0.1:7897 HTTP_PROXY=http://127.0.0.1:7897

need() { # need <path> <min_bytes>
  [ -s "$1" ] || return 0
  [ "$(stat -c%s "$1")" -ge "$2" ] || return 0
  return 1
}

dl() { # dl <id> <out>
  local id="$1" out="$2"
  curl -sfL --max-time 7200 -x http://127.0.0.1:7897 \
    "https://drive.usercontent.google.com/download?id=${id}&export=download&confirm=t" \
    -o "$out" && return 0
  return 1
}

while true; do
  ok=1
  if need "$D/ARXIV-Dir/arxiv_corpus_vectors.fvecs" 10000000000; then
    echo "[$(date +%T)] retry arxiv_corpus_vectors"
    rm -f "$D/ARXIV-Dir/arxiv_corpus_vectors.fvecs"
    dl 13IA9kIyBnY6xsgAyLFtyGgqmS_xP7Ur- "$D/ARXIV-Dir/arxiv_corpus_vectors.fvecs" \
      && [ "$(stat -c%s "$D/ARXIV-Dir/arxiv_corpus_vectors.fvecs")" -gt 10000000000 ] \
      && echo "[$(date +%T)] GOT arxiv_corpus_vectors" || ok=0
  fi
  if need "$D/WIKI-Dir/dbpedia_dir_2m_corpus_vectors.fvecs" 7000000000; then
    echo "[$(date +%T)] retry wiki_corpus_vectors"
    rm -f "$D/WIKI-Dir/dbpedia_dir_2m_corpus_vectors.fvecs"
    dl 1PBmCKaUmEYc1BGU_TBcICRaIqbc3xRuQ "$D/WIKI-Dir/dbpedia_dir_2m_corpus_vectors.fvecs" \
      && [ "$(stat -c%s "$D/WIKI-Dir/dbpedia_dir_2m_corpus_vectors.fvecs")" -gt 7000000000 ] \
      && echo "[$(date +%T)] GOT wiki_corpus_vectors" || ok=0
  fi
  [ "$ok" = 1 ] && { echo "ALL FILES READY"; exit 0; }
  sleep 1800
done
