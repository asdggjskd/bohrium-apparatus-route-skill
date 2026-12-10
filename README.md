# 实验装置与技术路线图 Skill

将实际科研材料转换为来源可追溯、可编辑、可复跑的装置图与技术路线图。Agent 负责科学语义提取，程序负责确定性布局、导出和校验；二者通过单一 `graph.json` 连接。

## 调用

```sh
python3 run.py --case /input/case.json --out /app/output --graph /app/work/graph.json
```

每次只处理一个案例。`--graph` 可省略，此时程序读取 `/app/work/graph.json` 或案例中显式嵌入的图数据；若均不存在，则写出 `probe.json`、`source_inventory.json` 和状态为 `blocked` 的 `result.json`，不会从文件名猜造科学内容。

推荐两遍流程：第一遍生成预览后，Agent 实际打开 `figure.png`，核对来源一致性、方向、标签和布局，再把当前 `manifest.json` 中的 PNG SHA-256 与观察写入 `visual_review` 并重跑。门禁规则是诚实而非隐式的：未声明 `reviewed:true` 时记为 `not_checked`（非关键，不阻塞确定性完整结果）；一旦声明复核，哈希不匹配或仍有阻塞缺陷就不能为 `complete`。绝不允许虚构复核记录。详细步骤见 `SKILL.md` 与 `references/visual-review.md`。

## 输入约定

- `case.json` 必须提供 `case_id` 和机器可读的 `output_contract`。契约可以是字段对象、字段列表、含 `properties` 的 JSON Schema 或 `required` 字段列表；常见图稿、结构化数据、报告的文件名变体会映射到当前已验证产物。
- `graph.json` 的结构见 `schema/graph.schema.json`；`templates/graph.template.json` 是空模板，`examples/` 是合成示例。
- 部件使用 `parts`，可用 `symbol` 显式选择原生 SVG 符号，用 `subsystem` 分组；接口在 `interface` 或 `interfaces` 中声明 `id`、`side`、沿边偏移，以及可选的 `direction` 和 `cardinality`。渲染后 `parts.json` 同时给出每个接口的绝对 `x/y`，方向冲突和未声明的多路共用会校验失败。
- 管路端点写成 `part_id.interface_id`，也可使用 `{part, interface}`。箭头方向必须逐条对照原文后设置 `direction_reviewed: true`。`role` 表示流程功能，`channel` 区分液体、气体、压力、信号、数据、能量等通道；`flow` 与 `condition` 保留来源中的数值和单位。
- 回流和排废分别使用 `role: recycle` 和 `role: waste`。专用出口不得与普通流程共用；排废终点必须是已声明的废液/出口部件。
- 步骤只提供文本和来源，程序从 1 连续编号，并用同一数据生成 SVG、`steps.json` 和 `steps.md`。
- 技术路线的每个阶段包含 `goal`、`methods`、`outputs`、`milestone`；程序生成四泳道矩阵和带里程碑标签的阶段箭头。
- 每个科学对象引用 `evidence_id`。证据项包含 `file`、逐字 `quote` 以及 `page`、`line`、`field` 或 `row` 定位。PDF 必须给出真实页码；文本 `line` 是物理行号；JSON 使用点分 `field` 或 1 基数组 `row`；CSV/TSV 的 `row` 是不含表头的 1 基数据行，可用 `column` 精确指定列表头。引用必须在所述位置逐字命中，不接受跨位置或仅改变空白后的近似命中。
- 非标准契约字段通过 `contract_values` 提供，键名与 `output_contract` 完全一致。

## 输出

| 文件 | 内容 |
|---|---|
| `figure.svg` | 分层、带元素 ID 和证据引用的可编辑图稿 |
| `figure.pdf` / `figure.png` | 真实矢量导出与 200 dpi 首屏预览 |
| `graph.json` | 含布局、接口绝对坐标和管线路径的规范化中间表示 |
| `parts.json` / `pipes.json` / `steps.json` / `route.json` | 可独立复用和修改的结构化数据 |
| `steps.md` | 与图共享编号的操作正文 |
| `element_map.json` | SVG 元素到科学对象及证据的映射 |
| `evidence_report.json` | 逐条来源回查和输入文件 SHA-256 |
| `render_record.json` / `export_report.json` | 布线、溢出、字体、渲染链和导出检查 |
| `probe.json` / `source_inventory.json` | 实际运行环境、输入文件清单、类型元数据、逐文件警告和来源 SHA-256 |
| `verification_summary.json` / `visual_review.json` | 全部关键检查，以及绑定当前 PNG 字节的 Agent 视觉复核 |
| `manifest.json` | 输出文件大小与 SHA-256 |
| `result.json` | 案例状态、全部契约字段、产物、证据、不确定性和修改记录 |

## 方法

布局按非回流管路计算有向层级，显式位置优先。管路从接口绝对坐标发出，经外部短段进入 10 单位网格的 A* 正交路由；部件外扩为障碍物，已完成管路也会被保留为后续布线障碍。若首轮不能全部闭合，程序按原始顺序、特殊出口优先、长路径优先和逆序确定性重试，以闭合数、总长度和转弯数选择方案。所有最终路径逐段检查非正交、穿模、管间交叉/重叠、自交、断头及短于 8 单位的折线。无法布线的管路保留为空路径并记录失败，不生成装饰性替代线。

SVG 按背景、管路、部件、步骤、路线、标签和图例分层。泵、阀、容器、传感器、控制器、样品、废液、膜/过滤、决策和显式汇合点使用原生可编辑矢量符号；纯路线或纯装置任务不输出空面板，图例只列实际出现的通道与符号。所有科学标签保留 `<text>`，字体量宽优先使用 Pillow 和真实字体文件，缺失时使用确定性的 Unicode 宽度估计。导出依次尝试 CairoSVG、rsvg-convert、LibreOffice、PyMuPDF；PNG 优先由 PDF 以 200 dpi 渲染。每次尝试均写入 `export_report.json`。

## 源文件编辑

对已有 SVG 的修改先运行 `inspect_svg.py SOURCE.svg --out OUTPUT.json` 盘点真实对象，再使用 `source_svg` 与 `edits`，支持 `set_text`、有限安全属性的 `set_attribute`、`move` 和 `remove`。每个操作按唯一元素 ID 定位并记录原因和证据；`expected` 或 `expected_xml` 可声明旧值前置条件，版本不匹配时拒绝修改。解析保留注释、处理指令和已声明命名空间前缀，并比较所有不处于目标子树内的 ID 元素，意外改动会使案例未完成。原始文件保存为 `source_original.svg`，完整差异写入 `edit_report.json`；不承诺原文件字节格式不变。几何移动、删除或几何属性修改还须明确设置 `geometry_reviewed: true` 并由 Agent 检查预览，程序不声称能验证任意 SVG 的全部几何关系。结构性连接变化应改用图数据重渲染，不要用文本编辑掩盖拓扑修改。

## 状态与失败处理

- `parse.status` 表示案例输入能否解析；`case_status` 表示任务是否完成。
- 必填输入、图数据或契约字段缺失为 `blocked`；科学校验或导出未通过为 `incomplete`；执行异常为 `failed`。
- 缺少部件参数、方向歧义或接口冲突时填入 `missing_information`/`uncertainty`。不得为了让图完整而增加无来源部件或连接。
- 无中文字体时记录替换并使用来源一致的英文标签；不得声称未知字体已嵌入。
- `complete` 只由全部必填字段和关键检查通过产生，不能手工指定。

## 本地验收

1. 运行合成示例，确认预览可打开且非空白。
2. 删除示例 `case_id` 后重跑，确认退出码仍为 0、状态为 `blocked`。
3. 修改一条引文后重跑，确认证据检查失败且状态不是 `complete`。
4. 指定不存在的 `--font`，确认字体替换有记录且程序不崩溃。
5. 检查提交目录只有 UTF-8/LF 文本，无软链、缓存、二进制或正式案例输出。

## 限制与维护

本包不判断实验方案的科学合理性，不进行数据拟合，也不将自然语言启发式规则冒充来源理解。PDF 表格跨行、图像内文字和复杂装配关系需要 Agent 对照原件确认。布局是通用工程图布局，不替代特定仪器 CAD。修改渲染规则时应同步更新 schema、合成示例和本说明，并重跑缺字段、引文失败、字体替换及源 SVG 编辑测试。
