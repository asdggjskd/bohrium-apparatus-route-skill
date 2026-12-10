# 最小合成示例

本目录仅演示输入与调用方式；所有科学内容均为合成示例，不是组织方正式案例，也不是预生成答案。

从 Skill 根目录运行：

```sh
python3 run.py --case examples/case.json --out /tmp/apparatus-example --graph examples/graph.json
```

预期文件包括 `figure.svg`、`figure.pdf`、`figure.png`、`parts.json`、`pipes.json`、`steps.json`、`steps.md`、`route.json`、`evidence_report.json`、`render_record.json` 和 `result.json`。如果本机没有可用渲染器，SVG 与结构化结果仍保留，但状态必须为 `incomplete`，不能伪造 PDF/PNG。

`source.md` 中的逐字引文用于演示证据回查。修改引文而不修改来源会使 `evidence quotes verified verbatim` 失败；删除 `case.json` 的 `case_id` 会使状态变为 `blocked`。

源 SVG 编辑模式使用 `source_svg` 与 `edits`，支持按元素 `id` 修改文本、有限属性、位置或删除元素。原始 SVG 另存为 `source_original.svg`，编辑结果写入 `edit_report.json`。
