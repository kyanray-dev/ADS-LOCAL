#!/bin/zsh
set -eu
umask 077
project=${0:A:h}
cd "$project/plugin-server"
python="$project/.venv/bin/python"
if [[ ! -x "$python" ]]; then
  print -u2 '请按 README 的「本地测试」安装 Python 环境。'
  exit 1
fi
# Do not inherit the online store origin or use the preview/production study database.
export ADS_PLUGIN_CHANNEL=local
export ADS_DATA_DIR="$PWD/data/local-plugin"
export SHOP_PUBLIC_ORIGIN=http://127.0.0.1:8127
if "$python" - <<'PY'
import json, os, sys
from pathlib import Path
from dotenv import dotenv_values
config = {**dotenv_values(".env"), **os.environ}
path = Path(os.environ["ADS_DATA_DIR"]) / "model_config.json"
saved = json.loads(path.read_bytes()) if path.exists() else {}
endpoint = saved.get("base_url", config.get("ONEAPI_BASE_URL"))
key = saved.get("api_key", config.get("ONEAPI_API_KEY"))
sys.exit(0 if not key or (endpoint or "").rstrip("/") == "http://127.0.0.1:8128/v1" else 1)
PY
then
  export ONEAPI_BASE_URL=http://127.0.0.1:8128/v1 AD_MODEL=qwen2.5-0.5b-instruct
  export AD_MODEL_PROVIDER=llama.cpp
  if "$python" local_model.py start; then
    export ONEAPI_API_KEY=local
  else
    export ONEAPI_API_KEY=''
    print -u2 '本机模型暂不可用，仍可测试明确商品匹配。'
  fi
fi
if /usr/sbin/lsof -nP -iTCP:8127 -sTCP:LISTEN >/dev/null; then
  if curl --noproxy '*' -fsS --max-time 3 http://127.0.0.1:8127/api/health |
       "$python" -c 'import json,sys; sys.exit(json.load(sys.stdin) != {"service":"catalog-recommendations","channel":"local"})'; then
    print '本地推荐已运行：http://127.0.0.1:8127/extension/'
    exit 0
  fi
  print -u2 '8127 端口已有其他服务。'
  exit 1
fi
print '本地推荐：http://127.0.0.1:8127/extension/'
exec "$python" -m uvicorn server:app --host 127.0.0.1 --port 8127 --no-proxy-headers \
  --reload --reload-dir "$PWD" --reload-include 'catalog.json' \
  --reload-exclude "$PWD/data" --reload-exclude "$PWD/tests" --reload-exclude "$PWD/deploy"
