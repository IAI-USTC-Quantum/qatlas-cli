# Changelog

## v0.39.2.dev0 (2026-12-15)

### Development

- Read stored Markdown, abstracts with provenance and original JSON without requesting a PDF. Verify and reuse cached JSON online or offline.

- Delegate search and match to the lightweight qatlas-discovery package. Resolve identifiers against the registry first. Support strict matching, streamed JSONL and input files.

## v0.39.1 (2026-12-15)

### Fix

- **search**: provide built-in server search, exact paper lookups and usable source filters

## v0.39.0 (2026-12-15)

### Feat

- **client**: allow writes to newer servers advertising a compatible CLI range

### Fix

- **paper**: wait for queued PDF downloads and verify the original pins

## v0.38.0rc1 (2026-10-05)

### Feat

- **paper**: add verified frozen PDF and resumable content access

## v0.37.0rc3 (2026-10-05)

### Feat

- **paper**: register verified external sources with metadata

### Fix

- **client**: surface unknown outcomes after all write transport failures
- **paper**: repair legacy defaults header arrows

## v0.37.0rc2 (2026-10-01)

### Feat

- **paper**: list immutable sources and document retrieval workflow (#1)
- **comments**: list --since passthrough for incremental sync

## v0.37.0rc1 (2026-09-29)

### Feat

- **cli**: add qatlas comments command family (list/show/create/reply/status/edit)
- **cli**: add paper pdf/parse-list/parse-json/block-list/block-get/block-image
- **client**: add content-addressed cache for immutable originals
- **client**: add blockapi shared client layer for block-comments endpoints

### Fix

- **client**: reconcile list shapes with live API and add create --reason
- **cli**: drop phantom 'paper sources' reference from ambiguity error
- **client**: check server compatibility before business writes

## v0.34.1rc1 (2026-09-14)

### Fix

- **ci**: gate CLI releases with locked tooling and version checks

## v0.34.0 (2026-09-12)

### Feat

- **`qatlas paper get figures`**：图注索引（`GET /api/papers/{id}/figures`）——图组、图注、单图下载 URL 的 JSON。
- **`qatlas paper get image ID NAME`**：单图下载（无需整包 zip）。
- **`qatlas paper status`** 支持多 ID：两个及以上自动切换批量端点 `GET /api/papers/status/batch`，单 ID 行为不变。

版本对齐 qatlasd 0.34.x 线（兼容协议：`(major, minor)` 相同即兼容）。

## v0.33.0 (2026-09-12)

### Feat

- **cli**: hint qatlas match as a known standalone plugin

## v0.32.1 (2026-09-12)

### Fix

- pin UTF-8 encoding for config/hosts YAML reads on non-UTF-8 locales

## v0.32.0 (2026-09-12)

版本对齐 qatlasd 0.32.x 线（兼容协议：`(major, minor)` 相同即兼容）。

- **`qatlas paper fetch`**：批量提交下载（`POST /api/downloader/fetch`，
  `papers:write`）——混合 DOI / arXiv ID / 论文链接，单次 ≤50 条，支持
  `--file`；输出逐项入队结果与 enqueued 汇总。
- **`qatlas paper jobs`**：下载进度（`papers:read`）——本地任务快照与
  counters，`--remote` 查询持久化 outbound fleet 快照，`--watch` 轮询至
  空闲，`--json` 机器可读（watch 模式 JSON lines）。
- **`qatlas paper list`**：目录检索（`GET /api/papers`）——`--has-md` /
  `--status` / `-q` / 身份精确过滤 / 分页排序。
- **`qatlas paper lookup`**：批量引用解析（`GET /api/papers/lookup`）——
  `arxiv:` / `doi:` / `openalex:` 引用 ≤200 条，报告 hosted / has_md。
- **插件协议 v2**：`CommandSpec.handler` 支持 `(ctx, argv)` 签名，`ctx` 为
  `CliContext`（已解析 server URL / token / 超时 / TLS）；新增插件公共
  HTTP 层 `qatlas.client.pluginsupport`（`server_request` /
  `format_api_error` / `poll_lro`）；`PLUGIN_API_VERSION` 与
  `cli_api_version` 版本协商（过新插件跳过 + 一行警告）；
  `CommandSpec.usage` 在 `qatlas --help` 展示。v1 `(argv)` 签名完全兼容。

## v0.24.0 (2026-09-07)

### Feat

- **paper**: get metadata 子命令——按 qa_/arXiv/DOI 拉取论文元数据

## v0.23.0 (2026-08-29)

### Feat

- qatlas rag 命令的插件提示

## v0.22.1 (2026-08-26)

### Feat

- x.y compatibility policy; drop paper-get-pdf; add paper-get-images

## v0.22.0 (2026-08-25)

### Fix

- **ci**: grant contents:read so actions/checkout can fetch the tag

## v0.21.0a3 (2026-08-25)
