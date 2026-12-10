# 有点东西 · 本地版

**1.7.0** 的浏览器扩展、推荐服务和商城可在本机使用。扩展连接 `http://127.0.0.1:8127`。本地商品目录、主图、详情页和广告效果记录由本地服务提供。

[本地版安装包](https://github.com/kyanray-dev/ADS-LOCAL/raw/refs/heads/main/plugin-server/downloads/plugin-local.zip) · [线上版仓库](https://github.com/kyanray-dev/ADS)

## 启动与安装

需要 Python 3.11+。克隆后从仓库根目录运行以下命令。macOS 启动器会检查本地推荐服务，并按需启动本机模型。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r plugin-server/requirements-local.txt
./启动本地推荐.command
```

也可在 macOS 或 Linux 上直接启动服务。需要使用模型时，可在模型设置页填入可访问的 OpenAI 兼容接口。

```sh
ADS_DATA_DIR="$PWD/plugin-server/data/local-plugin" .venv/bin/python -m uvicorn server:app --app-dir plugin-server --host 127.0.0.1 --port 8127 --no-proxy-headers
```

在 Chrome 或 Edge 的扩展管理页打开开发者模式，选择「加载已解压的扩展程序」，选中仓库里的 `plugin/` 目录。启动服务后，在扩展弹窗中注册或登录本地账号，再进入支持的 AI 对话页。修改扩展后可在扩展管理页重新加载。

[本地安装页](http://127.0.0.1:8127/extension/) · [本地商城](http://127.0.0.1:8127/shop/) · [本地模型设置](http://127.0.0.1:8127/admin/model)

## 模型和研究数据

明确的商品需求可直接匹配目录。Apple Silicon Mac 的启动器可下载并校验 llama.cpp 和 Qwen2.5-0.5B 模型，模型仅在本机回环地址提供推理。使用自定义接口时，模型辅助选品和文字链所需的对话片段会发送到所配置的接口。

模型设置页在回环地址可直接打开。查看研究后台需要在 `plugin-server/.env` 里配置 `ADS_ADMIN_USER` 与 `ADS_ADMIN_PASSWORD`，字段见 `plugin-server/.env.example`。账号、事件和模型设置保存在 `plugin-server/data/local-plugin/`。[本地效果后台](http://127.0.0.1:8127/admin/)

## 构建与验证

```sh
.venv/bin/python plugin-server/build_plugin.py
.venv/bin/python -m unittest discover -s plugin-server/tests
```

构建输出位于 `plugin-server/downloads/`。浏览器测试使用 Playwright 和 Chromium。安装 `playwright-core` 后，设置 `CHROMIUM_PATH` 指向本机 Chrome 或 Edge，再运行 `node --test plugin/tests/*.test.cjs`。
