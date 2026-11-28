#!/usr/bin/env bash
# 等 iRangeGraph 索引建完（index.bin 大小稳定）后串行跑 RNSG 构建，避免内存争用。
set -u
R="C:/Users/24809/PersonalWorkspace/ScholarWorkspace/agent-memory-system-with-vector-database"
IDX="$R/exp2/irangegraph/index.bin"
while true; do
  if [ -f "$IDX" ]; then
    s1=$(stat -c%s "$IDX" 2>/dev/null || echo 0)
    sleep 60
    s2=$(stat -c%s "$IDX" 2>/dev/null || echo 0)
    if [ "$s1" = "$s2" ] && [ "$s1" -gt 1000 ]; then
      free=$(powershell -NoProfile -Command "(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory" 2>/dev/null | tr -d '\r\n ')
      if [ "${free:-0}" -gt 8388608 ]; then
        echo "iRangeGraph index ready ($s1 bytes); starting RNSG build"
        cd "$R" && "C:/Users/Public/LocalEnvironments/py312/python.exe" scripts/exp2_rnsg_build.py
        exit 0
      fi
      echo "index ready but low RAM ($free KB); waiting"
    fi
  fi
  sleep 120
done
