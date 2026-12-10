# 合成示例：新建、纯路线与源图编辑

本目录仅演示输入与调用方式；所有科学内容均为合成示例，不是组织方正式案例，也不是预生成答案。

## 新建装置与技术路线

从 Skill 根目录运行：

```sh
python3 run.py --case examples/case.json --out /tmp/apparatus-example --graph examples/graph.json
```

第一遍会生成真实 SVG/PDF/PNG；未声明视觉复核时 `visual_review.json` 记为 `not_checked`，不阻塞其他关键检查。打开
`/tmp/apparatus-example/figure.png`，核对来源、方向、标签和布局；随后读取当前哈希：

```sh
python3 -c "import json; print(json.load(open('/tmp/apparatus-example/manifest.json'))['files']['figure.png']['sha256'])"
```

将哈希和四项实际观察写入 `graph.json` 的 `visual_review`，再用同一命令重跑。预览一旦变化，
必须重新看图并更新哈希。预期另有 `parts.json`、`pipes.json`、`steps.json`、`steps.md`、
`route.json`、`source_inventory.json`、`evidence_report.json`、`verification_summary.json` 和
`visual_review.json`。没有可用渲染器时不能伪造 PDF/PNG 或声称完成。

## 纯技术路线

```sh
python3 run.py --case examples/route-only-case.json --out /tmp/route-example --graph examples/route-only-graph.json
```

该例没有装置和管路，因此不生成空装置面板或空图例；`output_contract` 还演示 `route_json`、
`steps_md`、`visual_review_file` 等文件名别名。两遍视觉复核流程同上。

## 源 SVG 的保留式编辑

`edit-source.svg.txt` 是允许打包的文本扩展名，内容仍为原生 SVG。先检查对象 ID：

```sh
python3 inspect_svg.py examples/edit-source.svg.txt --out /tmp/svg-inventory.json
python3 run.py --case examples/edit-case.json --out /tmp/edit-example --graph examples/edit-graph.json
```

`edit-graph.json` 只修改 `target`，并用 `expected` 核对旧文本。原始文件另存为
`source_original.svg`，差异写入 `edit_report.json`/`change_log.json`，不相关元素保持不变。
第二遍同样需要检查编辑后的 PNG 并绑定 `visual_review`。

修改任一引文而不修改对应来源会使证据检查失败；删除 `case_id` 会产生 `blocked`。这些状态
均不能手工改写为 `complete`。
