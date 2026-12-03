#!/bin/sh
set -eu

DATA_DIR="${DIARAG_DATA_DIR:-/data}"
mkdir -p "$DATA_DIR"

# 首次启动（或容器重建后）自动灌入演示数据。
# 生产/个人使用时可以删掉这段，改为自己导入真实导出文件。
if [ ! -f "$DATA_DIR/diarag.db" ]; then
    echo "No database found; seeding demo data..."
    python scripts/make_sample_export.py /tmp/diarag-sample.zip
    diarag import /tmp/diarag-sample.zip || echo "Seed failed; starting with an empty database."
    diarag cache build || true
fi

exec diarag serve
