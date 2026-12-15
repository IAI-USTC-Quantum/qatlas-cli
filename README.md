# qatlas-cli — QuantumAtlas 的命令行客户端

独立的 `qatlas` 客户端，通过 HTTP 与 qatlasd 交互，提供多源检索、论文获取、贡献上传和本地解析等工作流；本仓不含服务端代码。

## 安装

推荐使用隔离的全局工具环境（Python 3.11+）：

```bash
uv tool install qatlas-cli
qatlas --help
qatlas config set server_url https://qatlas.chenzhaoyun.com
qatlas auth login
qatlas search "quantum phase estimation" --limit 5
```

从 0.39.1 起，`qatlas search` 内置服务端检索。登录时允许读取论文（`papers:read`）。搜索结果包含论文链接与可用的 DOI、arXiv 编号。用 `--json` 获取结构化结果，用 `--ids` 逐行输出论文 ID。检索不会启动下载。

本开发分支把 `search` 和 `match` 的客户端实现独立到 [qatlas-discovery](https://github.com/IAI-USTC-Quantum/qatlas-discovery)。在本仓执行 `uv sync --locked --extra dev` 即可获取锁定的源码依赖，用 `uv run --no-sync qatlas match --help` 查看匹配选项。两条命令复用同一份登录配置。数据库驱动和服务框架只在服务端或显式安装的本地插件中使用。

旧 `quantum-atlas` 工具用户先执行 `uv tool uninstall quantum-atlas`，再安装新包；已有配置和 PAT 保留。
其他安装方式、命令与插件协议、兼容性、配置、开发测试和发布规则见 [完整项目概览](docs/overview.md)。

## 只读论文内容

开发版可以只取已有内容。缺少解析结果时会报错，不自动抓取 PDF 或启动 MinerU。

```bash
qatlas paper abstract 1706.03762 --json
qatlas paper md 2311.05149 -o paper.md
qatlas paper json 2311.05149 -o layout.json
qatlas paper json 2311.05149 --cache-path
```

摘要优先读主站题录，缺失时仅使用已存解析中明确标注的摘要。旧主站只支持已有固定解析的论文。
`paper get markdown` 保留按需获取行为，加 `--no-download` 可限定为只读。

## 文档

[文档目录](docs/index.rst)使用原生 Sphinx + MyST + Furo；完整正文只维护在 `docs/`，不在 README 重复维护。
文档构建独立于 `pyproject.toml` / `uv.lock`，不安装应用、插件或 GPU 依赖。

从仓库根目录执行（Python 3.12、uv 0.11.30）：

```bash
uv run --locked --script docs/build.py
```

产物为 `build/docs/index.html`，只在本地生成，不自动发布。
独立的 `.github/workflows/docs.yml` 对默认分支 push/PR 的 README、docs 和该 workflow 变更执行同样的严格构建与校验，也支持手动运行；不发布网站、镜像或应用版本。

文档依赖写在 `docs/build.py` 的 PEP 723 头，锁为 `docs/build.py.lock`。
Sphinx 暂固定 8.2.3，以避开 9.1.0 已确认的中文搜索回归；不对搜索实现打补丁。
有意更新文档依赖时，改脚本头并用同一 uv 版本重新锁：

```bash
uv lock --script docs/build.py
```

## 开发与发版

开发、测试、兼容协议与完整发版步骤见 [项目概览](docs/overview.md)。版本由锁定的 Commitizen（`uv` provider）从 `pyproject.toml` 写入 PEP 440 号（如 `0.34.1rc1`）：发版时先用 `cz bump --dry-run` 核对版本再 bump。推送本次 annotated tag 后，CI 发布到 PyPI 和 GitHub Release。本仓不用 GoReleaser；服务端发版在 [QuantumAtlas](https://github.com/IAI-USTC-Quantum/QuantumAtlas)。
