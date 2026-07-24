# GeoWeld Prep

> 焊缝识别与几何创建平台  
> Python 原型版工程开发 Spec

---

## 1. 项目定位

GeoWeld Prep 是一套面向 CAE 前处理的焊缝识别与几何创建工具。项目不承担通用 CAD 清理、钣金中面抽取或网格前处理，而是利用输入装配几何识别焊缝候选，并创建可供后续 HyperMesh 使用的焊缝几何面。

项目目标限定为：

1. 读取和浏览用于焊缝分析的 STEP 装配；
2. 分析零件之间的几何邻接、间隙、方向和重叠关系；
3. 识别 T 型、对接型和搭接型焊缝候选；
4. 输出候选的几何证据、路径、关联零件、置信度和警告；
5. 支持用户审核、修改、忽略或确认焊缝候选；
6. 根据确认结果创建独立焊缝 Surface；
7. 将源装配与焊缝几何合并为一个完整 STEP，供 HyperMesh 后续使用。

STEP 读取、装配树、预览、缓存和导出仅作为上述焊缝功能所需的基础设施，不单独扩展为通用几何预处理产品。

项目形成如下最小工作流：

```text
原始 STEP / X_T
        ↓
装配读取与几何分析
        ↓
焊缝候选识别
        ↓
用户审核和修订候选
        ↓
创建焊缝几何面
        ↓
焊缝几何质量检查
        ↓
输出单一完整 STEP（源装配 + SEAM）
```

---

## 2. 项目名称

### 正式名称

**GeoWeld Prep**

### 中文名称

**焊缝识别与几何创建平台**

### 项目内部简称

```text
GWP
```

### 名称含义

- `Geo`：焊缝识别所需的几何理解和空间关系分析；
- `Weld`：钣金连接识别和焊缝几何面生成；
- `Prep`：面向 CAE 前处理，而不是面向制造 CAD 设计。

---

## 3. 核心设计原则

### 3.1 自动识别，批量审核

系统不追求对所有 CAD 完全无人值守处理，而是采用：

```text
自动识别一批
→ 用户批量审核
→ 自动执行
→ 仅处理异常项
```

### 3.2 原始几何不可破坏

原始 CAD 必须始终保留。

系统内部至少维护：

```text
Source Model
Working Model
Preview Model
Export Model
```

任何焊缝候选修改和焊缝面创建操作均记录为可追溯 Action。

### 3.3 识别与执行解耦

所有自动化操作均拆分为：

```text
识别
→ 生成候选
→ 用户确认
→ 执行几何操作
```

不允许识别完成后直接不可逆修改几何。

### 3.4 以输入几何为依据

焊缝识别和创建以输入装配中的原始实体、面、边和空间关系为依据。

- 项目不负责自动抽取中面；
- 如果后续算法需要中面信息，可以读取外部提供的中面或参考几何；
- 原始几何必须始终保留，并与焊缝候选和焊缝面建立映射关系。

### 3.5 面向 HyperMesh 可用性

所有焊缝几何输出必须以 HyperMesh 后续可用为验收标准。

不能只验证 STEP 可以成功写出，还必须验证：

- HyperMesh 可正常导入；
- 焊缝面可被识别并保留正确的空间位置；
- 不产生大量短边、小面、重叠面和异常拓扑；
- 焊缝类型和关联零件可通过 `SEAM` 装配层级与稳定名称追溯。

---

## 4. 支持范围

## 4.1 输入格式

### 当前目标必须支持

- STEP AP203；
- STEP AP214；
- STEP AP242；
- BREP，作为调试和缓存格式。

输入格式范围暂时不扩展到 IGES、X_T 或其他 CAD 原生格式。需要分析的其他格式必须先转换为支持的 STEP。

---

## 4.2 焊缝识别的输入几何

项目不建立独立的钣金分类或中面抽取范围。焊缝识别直接面向输入 STEP 中可访问的实体、面、边和装配关系，优先覆盖：

- 平面或圆柱面组成的板件连接；
- 具有明确边界和长度的 T 型连接；
- 具有可计算间隙和方向的对接连接；
- 具有投影重叠区域的搭接连接；
- 带孔、切口、局部短边等容易产生误识别的负例。

复杂自由曲面、无法稳定提取边界关系的模型只要求输出“无法判断”或低置信度警告，不进入其他几何预处理流程。

---

## 4.3 支持的焊缝类型

### 必须支持

1. T 型焊缝；
2. 对接型焊缝；
3. 搭接型焊缝。

环形焊缝、闭合自由边焊缝、双侧焊缝、断续焊缝、点焊以及钣金—实体焊缝暂不列入当前目标。

---

## 5. 非目标

项目不实现以下功能：

- 螺栓、螺母、垫片等小零件识别、删除和清理；
- 钣金件分类、批次管理和中面识别/抽取；
- 通用 CAD 编辑、Shape Healing 或与焊缝无关的几何重构；
- 自动生成有限元网格、材料、属性或求解模型；
- HyperMesh Tcl 自动分组、Connector 创建、Trim/Imprint/Equivalence 后处理；
- 环形、点焊、断续焊等非当前三类焊缝；
- 机器学习端到端焊缝判断；
- 替代 HyperMesh 或承担完整 CAE 前处理流程。

---

## 6. 推荐技术栈

## 6.1 Python 原型

```text
Python 3.11
PySide6
pythonOCC-core 或 OCP
NumPy
SciPy
SQLite
Pydantic
Shapely，可选
trimesh，可选
pytest
loguru 或标准 logging
```

## 6.2 主要职责

### PySide6

负责：

- 主界面；
- 装配树；
- 结果列表；
- 参数配置；
- 用户审核；
- 项目状态管理；
- 操作历史；
- 导出和报告。

### Open CASCADE

负责：

- STEP/XDE 读取；
- 装配结构；
- B-Rep 拓扑分析；
- 面、边、实体几何访问；
- 曲面投影；
- 面面求交；
- 焊缝候选几何分析；
- 焊缝面构建；
- 必要的曲线/曲面裁剪和缝合；
- STEP 输出；
- CAD 三维显示。

### NumPy / SciPy

负责：

- 向量和矩阵计算；
- PCA；
- KD-tree；
- 距离和角度统计；
- 厚度采样；
- 置信度计算；
- 空间索引辅助。

### SQLite

负责：

- 项目状态；
- 用户确认结果；
- 焊缝候选及其证据；
- 焊缝面创建结果；
- 操作历史；
- 断点恢复；
- 模型版本关联。

---

## 6.3 后续 C++ 加速层

当 Python 原型证明业务可行，且性能分析确认瓶颈后，再增加：

```text
C++17
Open CASCADE C++
Eigen
TBB
pybind11
```

优先迁移：

- 大规模 STEP 拓扑遍历；
- AABB/BVH 邻近搜索；
- 面配对；
- 局部厚度计算；
- 精确距离；
- 曲线投影；
- 面面求交；
- 批量 Split 和 Sewing。

Python 继续保留：

- GUI；
- 业务规则；
- 配置；
- 审核；
- 报告；
- 数据管理。

---

## 7. 总体架构

```text
┌─────────────────────────────────────┐
│ GUI / Application Layer             │
│ PySide6                             │
│ 项目、审核、配置、日志、导出         │
└──────────────────┬──────────────────┘
                   │
┌──────────────────▼──────────────────┐
│ Workflow Service Layer              │
│ 焊缝识别与创建流程                    │
│ 状态机、任务编排、撤销和重做         │
└──────────────────┬──────────────────┘
                   │
┌──────────────────▼──────────────────┐
│ Engineering Rule Layer              │
│ T/对接/搭接规则、置信度和审核规则      │
│ 置信度和配置化规则                   │
└──────────────────┬──────────────────┘
                   │
┌──────────────────▼──────────────────┐
│ Geometry Core                       │
│ STEP、B-Rep、拓扑、距离、焊缝面       │
└──────────────────┬──────────────────┘
                   │
┌──────────────────▼──────────────────┐
│ Persistence / Exchange Layer        │
│ SQLite、JSON、STEP、日志和报告       │
└─────────────────────────────────────┘
```

---

## 8. 推荐目录结构

```text
geoweld-prep/
├─ pyproject.toml
├─ README.md
├─ LICENSE
├─ requirements/
│  ├─ base.txt
│  └─ dev.txt
├─ src/
│  └─ geoweld_prep/
│     ├─ app.py
│     ├─ bootstrap.py
│     ├─ config/
│     │  ├─ defaults.yaml
│     │  ├─ schemas.py
│     │  └─ loader.py
│     ├─ domain/
│     │  ├─ part.py
│     │  ├─ assembly.py
│     │  ├─ cleanup.py
│     │  ├─ midsurface.py
│     │  ├─ weld.py
│     │  ├─ action.py
│     │  └─ project.py
│     ├─ geometry/
│     │  ├─ step_io.py
│     │  ├─ xde_reader.py
│     │  ├─ shape_healing.py
│     │  ├─ topology.py
│     │  ├─ properties.py
│     │  ├─ tessellation.py
│     │  ├─ spatial_index.py
│     │  ├─ thickness.py
│     │  ├─ face_pairing.py
│     │  ├─ midsurface_builder.py
│     │  ├─ weld_surface_builder.py
│     │  ├─ sewing.py
│     │  ├─ validation.py
│     │  └─ fingerprint.py
│     ├─ classifiers/
│     │  ├─ small_part_classifier.py
│     │  ├─ fastener_classifier.py
│     │  ├─ sheet_metal_classifier.py
│     │  └─ solid_classifier.py
│     ├─ weld_recognition/
│     │  ├─ adjacency_graph.py
│     │  ├─ tee_detector.py
│     │  ├─ butt_detector.py
│     │  ├─ lap_detector.py
│     │  ├─ candidate_merger.py
│     │  └─ confidence.py
│     ├─ workflows/
│     │  ├─ import_workflow.py
│     │  ├─ cleanup_workflow.py
│     │  ├─ sheet_batch_workflow.py
│     │  ├─ midsurface_workflow.py
│     │  ├─ weld_workflow.py
│     │  └─ export_workflow.py
│     ├─ persistence/
│     │  ├─ database.py
│     │  ├─ repositories.py
│     │  ├─ migrations/
│     │  └─ manifest.py
│     ├─ exchange/
│     │  ├─ step_exporter.py
│     │  ├─ json_exporter.py
│     │  ├─ report_exporter.py
│     │  └─ hypermesh_manifest.py
│     ├─ ui/
│     │  ├─ main_window.py
│     │  ├─ viewer/
│     │  ├─ pages/
│     │  ├─ dialogs/
│     │  ├─ models/
│     │  └─ widgets/
│     ├─ services/
│     │  ├─ project_service.py
│     │  ├─ selection_service.py
│     │  ├─ display_service.py
│     │  └─ undo_service.py
│     └─ utils/
│        ├─ ids.py
│        ├─ units.py
│        ├─ logging.py
│        └─ exceptions.py
├─ tests/
│  ├─ unit/
│  ├─ integration/
│  ├─ geometry_cases/
│  └─ acceptance/
├─ examples/
├─ docs/
└─ scripts/
```

---

## 9. 项目数据模型

## 9.1 PartRecord

```python
class PartRecord:
    uid: str
    source_name: str
    assembly_path: str
    source_shape_ref: str
    working_shape_ref: str

    bbox: tuple
    centroid: tuple
    volume: float
    area: float

    category: str
    classification_confidence: float
    status: str

    geometry_fingerprint: str
    visible: bool
    selected: bool
```

建议的 `category`：

```text
unknown
sheet_metal
retained_solid
bolt
nut
washer
pin
small_part
weld_surface
midsurface
removed
manual_review
```

---

## 9.2 CleanupAction

```python
class CleanupAction:
    action_id: str
    part_uid: str
    action_type: str
    category: str
    decision_source: str
    rule_name: str
    status: str
    created_at: str
```

`action_type`：

```text
mark_remove
remove
restore
reclassify
ignore
```

---

## 9.3 MidsurfaceRecord

```python
class MidsurfaceRecord:
    uid: str
    source_part_uid: str
    shape_ref: str

    thickness: float
    method: str
    status: str

    coverage_ratio: float
    thickness_deviation: float
    open_edge_count: int
    short_edge_count: int
    invalid_face_count: int

    warning_codes: list[str]
```

`method`：

```text
paired_planes
paired_cylinders
hybrid_folded_sheet
manual
```

---

## 9.4 WeldCandidate

```python
class WeldCandidate:
    uid: str
    weld_type: str

    part_a_uid: str
    part_b_uid: str
    midsurface_a_uid: str
    midsurface_b_uid: str

    path_points: list
    path_shape_ref: str
    weld_surface_ref: str

    confidence: float
    status: str
    topology_mode: str

    evidence: dict
    warning_codes: list[str]
```

`weld_type`：

```text
tee
butt
lap
unknown
```

`status`：

```text
detected
accepted
rejected
modified
built
failed
```

`topology_mode`：

```text
independent
shared_edges
hypermesh_postprocess
```

---

## 10. 项目文件组织

每个项目使用独立目录：

```text
project_name/
├─ source/
│  └─ source_model.step
├─ cache/
│  ├─ source_model.brep
│  ├─ working_model.brep
│  └─ tessellation/
├─ database/
│  └─ project.sqlite
├─ exports/
│  ├─ model_cae_ready.step
│  ├─ model_cae_ready.manifest.json
│  └─ processing_report.html
├─ logs/
│  └─ project.log
├─ snapshots/
└─ project.json
```

---

## 11. 模块一：CAD 导入与预览

## 11.1 功能

- 导入 STEP；
- 读取装配树；
- 获取零件名称、层级、颜色；
- 为每个零件创建稳定 Part UID；
- 生成 BREP 缓存；
- 计算几何属性；
- 显示三维模型；
- 支持选择、隐藏、显示、孤立、透明；
- 支持装配树和三维视图双向联动；
- 支持轴测、前、后、左、右、顶、底视图；
- 支持 Fit All；
- 支持截图。

## 11.2 UID 规则

Part UID 不依赖 OCCT 临时拓扑编号。

建议组合：

```text
assembly_path
source_name
centroid
volume
surface_area
bbox
face_count
edge_count
```

生成几何指纹：

$$
H = Hash(P, N, C, V, A, B, N_f, N_e)
$$

## 11.3 导入质量检查

导入后统计：

- Solid 数量；
- Shell 数量；
- 开放体数量；
- 无效 Shape 数量；
- 空零件；
- 重复零件；
- 缺失名称零件；
- 单位；
- 装配深度。

异常不能静默忽略，必须写入日志和问题列表。

---

## 12. 模块二：小零件识别和清理（移出当前目标）

本节保留为历史设计记录，当前不实现、不测试，也不作为交付验收项。

## 12.1 支持类别

第一阶段支持：

- 螺栓；
- 螺母；
- 垫片；
- 销轴；
- 小型独立零件；
- 用户自定义名称规则。

## 12.2 识别依据

### 名称规则

支持：

- 关键词；
- 正则表达式；
- 装配路径；
- 标准号；
- 公司内部命名。

### 几何规则

螺栓候选：

- 细长轴状主体；
- 存在同轴圆柱面；
- 存在头部；
- 长径比满足阈值。

垫片候选：

- 扁平环形；
- 两个同轴圆柱面；
- 中央贯穿孔；
- 厚度远小于外径。

螺母候选：

- 中心贯穿孔；
- 多边形或近似多边形外轮廓；
- 轴向尺寸较小。

### 装配关系

- 同轴孔；
- 紧固件簇；
- 轴线一致性；
- 与板件的接触顺序。

## 12.3 配置示例

```yaml
cleanup:
  remove_categories:
    bolt: true
    nut: true
    washer: true
    pin: false

  small_part:
    enabled: true
    max_volume: 500.0
    max_bbox_diagonal: 30.0
    require_low_connectivity: true

  name_rules:
    bolt:
      - "BOLT"
      - "SCREW"
      - "GB5783"
    washer:
      - "WASHER"
      - "WASH"
```

## 12.4 业务流程

```text
自动识别
→ 按类别归集
→ 显示数量和置信度
→ 用户查看批次
→ 用户增加、移除或修改
→ 生成清理计划
→ 用户执行
→ 保存快照
```

## 12.5 验收要求

- 可以按类别批量删除；
- 可以恢复已删除零件；
- 删除操作不得修改未选零件；
- 清理前后数量可追溯；
- 所有清理操作写入数据库；
- 导出报告包含被删除零件清单。

---

## 13. 模块三：钣金件自动识别（移出当前目标）

本节保留为历史设计记录，当前不实现、不测试，也不作为交付验收项。

## 13.1 识别目标

识别适合抽中面的等厚钣金件。

## 13.2 主要特征

- 厚度相对稳定；
- 厚度远小于主要尺寸；
- 主表面可形成内外配对；
- 主要面类型为平面和圆柱面；
- 自由曲面比例低；
- 不属于螺栓、螺母、垫片或铸件。

## 13.3 厚度估计

不能采用包围盒最小尺寸直接作为厚度。

推荐流程：

```text
选择主表面采样点
→ 沿法向向实体内部发射射线
→ 找到另一侧交点
→ 检查另一侧法向是否相反
→ 计算局部厚度
→ 统计中位数、方差和有效率
```

输出：

```text
median_thickness
min_thickness
max_thickness
thickness_std
valid_sample_ratio
```

## 13.4 分类规则示例

```yaml
sheet_metal:
  min_thickness: 1.0
  max_thickness: 30.0
  max_relative_std: 0.05
  min_valid_sample_ratio: 0.85
  min_plane_cylinder_area_ratio: 0.95
  max_thickness_to_length_ratio: 0.1
```

阈值必须可配置。

## 13.5 批次审核

自动识别后生成：

```text
高置信度待抽中面
中等置信度待审核
建议保留实体
无法判断
```

用户可以：

- 加入抽中面批次；
- 移出抽中面批次；
- 强制保留实体；
- 指定厚度；
- 修改类型；
- 批量接受；
- 批量拒绝。

---

## 14. 模块四：多次折弯件抽中面（移出当前目标）

本节保留为历史设计记录，当前不实现、不测试，也不作为交付验收项。

## 14.1 支持形态

- 平面板段；
- 圆柱折弯段；
- 多个平面板段与多个圆柱折弯段连续连接；
- 普通孔；
- 长圆孔；
- 方孔；
- 外轮廓切口；
- 简单端部过渡。

## 14.2 面分类

每个 Face 分类为：

```text
plane_major
cylinder_bend
cylinder_hole
side_wall
fillet
chamfer
unknown
```

必须区分：

- 折弯圆柱面；
- 孔壁圆柱面；
- 外边界圆柱面。

## 14.3 面配对

### 平面配对条件

- 法向近似相反；
- 平面距离接近统一厚度；
- 投影区域重叠；
- 拓扑位置合理；
- 面积差在允许范围内。

### 圆柱面配对条件

- 轴线共线或近似共线；
- 圆柱半径差接近板厚；
- 角度区间重叠；
- 轴向范围重叠；
- 法向方向相反。

## 14.4 中面生成

### 平面中面

对于两个平行平面，在中间位置创建理论中间平面，并根据边界重建中面 Face。

### 圆柱折弯中面

对于内外圆柱：

$$
R_m = \frac{R_i + R_o}{2}
$$

保持：

- 原轴线；
- 原折弯角范围；
- 原轴向范围；
- 与相邻平面段关系。

## 14.5 中面拼接

禁止仅对完整外表面执行整体偏置。

推荐流程：

```text
生成理论平面中面
生成理论圆柱中面
→ 根据原始 Face 邻接图建立中面邻接图
→ 相邻中面求交
→ 使用交线裁剪
→ 合并重复边
→ Sewing
→ 生成完整中面 Shell
```

## 14.6 孔和切口

默认保留：

- 普通连接孔；
- 螺栓孔；
- 大开孔；
- 长圆孔；
- 影响刚度的切口。

允许配置清理：

- 小工艺孔；
- 小定位孔；
- 小缺口。

孔边界应投影或重建到中面。

## 14.7 中面质量检查

每个中面必须检查：

- Shape 是否有效；
- 是否存在重叠面；
- 是否存在重复面；
- 开放边数量；
- 短边数量；
- 小面数量；
- 中面是否位于原实体内部；
- 中面到两侧原表面距离是否合理；
- 覆盖率；
- 厚度一致性；
- 中面面积与体积关系。

辅助检查：

$$
V_{estimate}=A_{mid}\cdot t
$$

$$
\varepsilon_V=
\frac{|V_{original}-A_{mid}t|}
{V_{original}}
$$

该指标只用于辅助，不作为唯一判据。

## 14.8 失败处理

失败时不得删除原实体。

结果状态：

```text
accepted
accepted_with_warning
manual_review
failed
```

失败件保留实体并加入问题清单。

---

## 15. 模块五：装配邻接图

## 15.1 目的

避免对全部零件进行 $O(N^2)$ 精确几何计算。

## 15.2 处理流程

```text
Part AABB 扩展
→ R-tree/BVH 粗筛
→ 三角化粗距离
→ 精确 B-Rep 距离
→ 建立候选邻接关系
```

## 15.3 邻接图数据

```python
class PartRelation:
    part_a_uid: str
    part_b_uid: str

    min_distance: float
    overlap_area: float
    edge_face_length: float
    normal_angle: float

    relation_type: str
    confidence: float
```

可能的 `relation_type`：

```text
near
contact
tee_candidate
butt_candidate
lap_candidate
solid_sheet_candidate
unrelated
```

---

## 16. 模块六：T 型焊缝识别

## 16.1 几何定义

典型特征：

- 零件 A 端部靠近零件 B 表面；
- 局部法向接近垂直；
- A 的端边沿一定长度靠近 B；
- 原实体实际间隙小于阈值；
- A 的边界与 B 的接近区域存在稳定映射关系。

## 16.2 识别流程

```text
原实体候选零件对
→ 提取 A 端部边
→ 计算边到 B 表面的距离
→ 检查连续有效长度
→ 检查局部法向夹角
→ 排除孔边和无效短边
→ 映射到原始边界或外部提供的参考几何
→ 生成焊缝路径候选
```

## 16.3 配置

```yaml
weld:
  tee:
    max_gap: 3.0
    min_length: 20.0
    normal_angle_min: 60.0
    normal_angle_max: 120.0
    path_merge_tolerance: 2.0
```

## 16.4 候选证据

每个候选必须保存：

- 最小间隙；
- 平均间隙；
- 焊缝长度；
- 法向夹角；
- 原实体接近区域；
- 对应原始边界或参考边；
- 置信度；
- 警告信息。

---

## 17. 模块七：对接型焊缝识别

## 17.1 几何定义

- 两个钣金件边界相互接近；
- 两条边方向基本一致；
- 有效重叠长度满足要求；
- 输入几何法向相近或满足配置角度；
- 原实体端面存在连接关系。

## 17.2 识别流程

```text
边界边提取
→ 空间索引
→ 边—边最近距离
→ 方向一致性
→ 有效重叠区间
→ 原实体端面验证
→ 原始几何桥接关系
```

## 17.3 输出

- 两侧原始边；
- 焊缝路径；
- 建议桥接面；
- 是否需要补间隙；
- 是否已有共边；
- 置信度。

---

## 18. 模块八：搭接型焊缝识别

## 18.1 几何定义

- 两个钣金实体存在搭接区域；
- 原实体对应面接触或间距较小；
- 两个目标面近似平行；
- 目标面间距满足配置阈值；
- 投影重叠区域满足最小面积；
- 搭接区存在可用焊接边界。

## 18.2 识别流程

```text
近似平行面筛选
→ 原实体面间距
→ 投影重叠区域
→ 搭接边界提取
→ 排除螺栓主导连接
→ 生成单侧或双侧候选
```

## 18.3 用户审核项

- 单侧焊；
- 双侧焊；
- 使用哪一条搭接边；
- 焊缝方向；
- 焊缝宽度；
- 是否创建连续焊缝；
- 是否忽略。

---

## 19. 模块九：焊缝几何面创建

## 19.1 目标

根据已确认的焊缝候选，创建可导入 HyperMesh 的独立焊缝 Surface。

## 19.2 创建方式

支持：

- 曲线拉伸；
- 两边桥接；
- 扫掠；
- 放样；
- 投影后裁剪；
- 面面求交；
- 局部延伸。

## 19.3 T 型焊缝面

输入：

- 焊缝路径；
- 两侧目标面或边界；
- 板厚；
- 焊缝宽度；
- 焊缝面方向。

输出：

- 独立窄条焊缝 Surface；
- 或与两侧目标几何建立引用关系的焊缝 Surface。

## 19.4 对接焊缝面

输入：

- 两侧原始边；
- 间隙；
- 路径范围。

输出：

- 两边之间的桥接面。

## 19.5 搭接焊缝面

输入：

- 主板目标面；
- 搭接板目标面；
- 搭接边；
- 单侧或双侧规则。

输出：

- 连接两个目标区域的桥接面。

## 19.6 拓扑模式

### V1：Independent

焊缝面独立存在，不强制与母面共享拓扑。

优点：

- 稳定；
- 易于调试；
- 不破坏母面。

共享拓扑、母面分割和 HyperMesh 后处理不属于当前目标。第一阶段实现独立焊缝面，并通过项目数据库以及完整 STEP 中的装配层级保存其与输入几何的引用关系。

---

## 20. 焊缝面质量检查

每个焊缝面必须检查：

- 面是否有效；
- 边界是否闭合；
- 是否自相交；
- 是否有重复面；
- 是否有重叠面；
- 是否存在短边；
- 是否存在过窄区域；
- 是否穿透不相关零件；
- 是否与目标输入几何空间关联；
- 是否满足输出精度和最小面宽度。

配置示例：

```yaml
geometry_quality:
  min_edge_length: 1.0
  min_face_width: 2.0
  min_face_area: 5.0
  max_sewing_gap: 0.1
```

---

## 21. 用户界面

## 21.1 主界面布局

```text
┌─────────────────────────────────────────────────────────┐
│ 菜单栏 / 工具栏                                         │
├───────────────┬───────────────────────┬─────────────────┤
│ 装配树         │ CAD 三维视图           │ 属性与配置       │
│               │                       │                 │
├───────────────┴───────────────────────┴─────────────────┤
│ 当前阶段结果列表 / 问题列表 / 日志                      │
└─────────────────────────────────────────────────────────┘
```

---

## 21.2 页面一：项目导入

显示：

- 文件路径；
- 单位；
- 零件数量；
- Solid 数量；
- Shell 数量；
- 导入警告；
- 装配树；
- 模型预览。

操作：

- 新建项目；
- 导入 STEP；
- 保存；
- 重新载入；
- 进入焊缝分析阶段。

---

## 21.3 页面二：焊缝识别与审核

按零件对和焊缝类型归集候选：

```text
Part A ↔ Part B
├─ W001 T 型
├─ W002 对接型
└─ W003 可疑搭接
```

显示和操作：

- 自动缩放到焊缝候选；
- 高亮接近边、目标面和建议路径；
- 显示间隙、重叠长度、方向、置信度和警告；
- 接受、拒绝、修改类型、修改路径或忽略；
- 手工新增焊缝候选；
- 重新创建焊缝面并预览结果。

---

## 21.4 页面三：焊缝审核

按零件对归集：

```text
Part A ↔ Part B
├─ W001 T 型
├─ W002 T 型
└─ W003 可疑搭接
```

点击候选后：

- 孤立相关零件；
- 自动缩放到焊缝；
- 高亮焊缝路径；
- 显示原实体接近区域；
- 显示输入几何和焊缝面预览。

操作：

- 接受；
- 拒绝；
- 修改类型；
- 修改路径；
- 反转方向；
- 单侧/双侧；
- 重新生成；
- 手工新增焊缝。

---

## 21.5 页面四：导出检查

显示：

- 焊缝面数量；
- 焊缝失败数量；
- 开放边数量；
- 短边数量；
- 小面数量；
- 未处理件；
- 警告清单。

操作：

- 导出包含源装配与 `SEAM` 的单一完整 STEP；
- 打开导出目录。

---

## 22. 状态机

项目状态：

```text
CREATED
IMPORTED
WELD_DETECTION
WELD_REVIEW
WELD_CREATION
EXPORT_VALIDATION
EXPORTED
```

每个阶段完成后保存快照。

禁止跳过必要阶段直接修改后续结果。

---

## 23. 撤销、重做和快照

必须支持：

- 焊缝候选修改；
- 焊缝面重建；
- 导出前回滚。

快照建议使用：

```text
BREP 缓存
+
SQLite 状态
+
Action Log
```

不建议每次操作都完整复制 STEP。

---

## 24. 配置系统

配置使用 YAML。

示例：

```yaml
project:
  unit: mm

weld:
  tee:
    max_gap: 3.0
    min_length: 20.0
  butt:
    max_gap: 5.0
    min_length: 20.0
  lap:
    max_gap: 3.0
    min_overlap_area: 100.0

geometry_quality:
  min_edge_length: 1.0
  min_face_area: 5.0
  max_open_edges: 0
```

配置层级：

```text
系统默认
→ 公司模板
→ 项目模板
→ 当前项目
```

---

## 25. STEP 输出结构

输出文件固定为 `model_complete.step`，并保留源装配结构：

```text
GEOWELD_COMPLETE
├─ <原始源装配树>
└─ SEAM
   ├─ SEAM_TEE_<PART_A>__<PART_B>_<UID>
   ├─ SEAM_BUTT_<PART_A>__<PART_B>_<UID>
   └─ SEAM_LAP_<PART_A>__<PART_B>_<UID>
```

建议颜色：

- T 型焊缝：一种颜色；
- 对接焊缝：一种颜色；
- 搭接焊缝：一种颜色；

颜色不能作为唯一识别依据，装配层级和稳定名称才是正式接口。

---

## 26. 导出文件约束

用户侧导出只产生 `model_complete.step`。候选、审核、质量和操作记录保留在项目
`project.json` 与 SQLite 数据库中，不再另外生成焊缝 Manifest 和报告文件。

---

## 27. HyperMesh 接口策略

HyperMesh 只作为焊缝几何的外部验收和后续使用环境，不在本项目内实现自动化后处理。

系统输出：

- 同时包含源装配与独立焊缝面的完整 STEP；
- 通过 `SEAM` 装配、焊缝类型和稳定名称完成追溯；
- 焊缝候选、质量和输入引用继续保存在项目数据库中。

手工导入 HyperMesh 后，验证焊缝面的位置、数量、命名和可追溯性即可。Tcl 自动分组、Connector、Trim、Imprint、Equivalence 和网格流程不属于当前目标。

---

## 28. 日志与错误处理

## 28.1 日志级别

```text
DEBUG
INFO
WARNING
ERROR
CRITICAL
```

## 28.2 每个几何操作必须记录

- 操作对象；
- 输入参数；
- 操作耗时；
- 成功或失败；
- OCCT 错误信息；
- 输出 Shape 状态；
- 警告代码；
- 回退策略。

## 28.3 不允许的行为

- 捕获异常后静默跳过；
- 焊缝候选失败后静默跳过；
- 焊缝面失败后输出无效面；
- 导出失败后标记成功；
- 部分 Shape 写出失败但无报告。

---

## 29. 性能要求

Python 原型阶段目标：

### 中型模型

```text
零件数量：500～1500
```

要求：

- 装配读取可用；
- 三维预览流畅；
- 焊缝候选分析可以分阶段执行；
- 长任务有进度显示；
- 可以取消任务；
- 不阻塞 GUI。

### 大型模型

```text
零件数量：1500～5000
```

允许：

- 分批处理；
- 缓存结果；
- 后台工作线程；
- 延迟加载；
- 粗三角化显示；
- 后续 C++ 加速。

GUI 主线程不得直接执行长时间几何计算。

---

## 30. 测试模型

必须建立面向焊缝识别的标准 STEP 装配，至少包含：

1. 多组 T 型连接，覆盖不同间隙、方向和焊缝长度；
2. 多组对接连接，覆盖对齐、错位和间隙变化；
3. 多组搭接连接，覆盖不同重叠面积和单/双侧候选；
4. 孔边、短边、非接触近邻和无关零件等误识别负例；
5. 至少一个无法稳定判断的复杂几何负例。

---

## 31. 测试体系

## 31.1 单元测试

覆盖：

- UID；
- 几何属性；
- 邻接关系；
- 距离、角度和重叠计算；
- 焊缝类型规则；
- 置信度计算；
- 焊缝路径生成；
- 焊缝面质量检查；
- 配置读取；
- 完整 STEP 装配序列化。

## 31.2 几何回归测试

每个测试件保存：

- 输入 STEP；
- 预期焊缝类型；
- 预期关联零件和路径范围；
- 预期焊缝候选数量；
- 输出焊缝 Surface；
- 质量检查结果。

## 31.3 集成测试

完整验证：

```text
导入
→ 几何邻接分析
→ 焊缝识别
→ 用户审核
→ 焊缝面创建
→ STEP 导出
→ STEP 重新读取
```

## 31.4 HyperMesh 验收测试

对每个正式版本：

1. 导入输出 STEP；
2. 检查焊缝面数量、类型和命名；
3. 检查焊缝面位置、边界和有效性；
4. 检查焊缝与输入零件的引用关系；
5. 检查焊缝附近短边、小面和异常拓扑；
6. 验证 `SEAM` 层级和稳定名称可追溯。

---

## 32. 开发阶段

## V0：基础几何通道（已完成）

目标：

- STEP 读取；
- 装配树；
- CAD 预览；
- 零件选择；
- STEP 重新导出；
- 基础 HyperMesh 导入验证。

验收：

- 输入 STEP 可在程序中正常显示；
- 输出 STEP 可重新读入；
- HyperMesh 可导入；
- 零件名称基本可追溯。

---

## W1：焊缝候选识别

实现：

- 邻接图；
- T 型、对接型和搭接型候选；
- 间隙、方向、重叠长度和接近边证据；
- 置信度和异常警告；
- 用户审核；
- 候选增删和路径修订。

验收：

- 测试模型中的三类焊缝均可识别；
- 用户可增删候选；
- 识别结果可通过项目数据库追溯。

---

## W2：焊缝几何面创建

实现：

- 根据确认候选创建独立焊缝 Surface；
- 支持 T 型窄条面、对接桥接面和搭接桥接面；
- 校验边界闭合、Shape 有效性、短边、重叠和自相交；
- 输出源装配与 `SEAM` 合并的单一完整 STEP。

验收：

- 每个确认候选都有对应焊缝面或明确失败状态；
- 焊缝面与目标区域空间位置正确；
- STEP 可重新读取，源装配、`SEAM` 层级和稳定名称不丢失。

---

## W3：外部环境验收

实现：

- 在 HyperMesh 中手工导入完整 STEP；
- 检查焊缝面数量、命名、位置和几何质量；
- 检查焊缝面与源组件的命名关联；
- 不实现 HyperMesh Tcl、Connector 或网格自动化。

---

## 性能边界

只有在焊缝识别和创建闭环稳定后，才根据实际 profiling 决定是否优化空间索引、缓存或几何核心。性能优化不扩展项目功能范围。

---

## 33. 关键验收指标

### 功能验收

- 可导入、预览和选择用于分析的 STEP 装配；
- 可识别 T 型、对接型和搭接型候选；
- 可输出候选的几何证据、置信度和警告；
- 用户可审核、修改、忽略或新增候选；
- 可创建焊缝几何面；
- 可输出包含源装配与 `SEAM` 的单一完整 STEP；
- 候选、质量和失败状态保存在项目数据库中。

### 几何验收

- 输出 Shape 有效；
- 不出现大面积缺面；
- 不产生不可控短边和小面；
- 焊缝面与目标输入几何关系正确；
- STEP 重读后结构保持；
- HyperMesh 可导入。

### 工程验收

- 操作可追溯；
- 可撤销；
- 有日志；
- 有问题列表；
- 失败不破坏原模型；
- 长任务可取消；
- 项目可断点恢复。

---

## 34. 主要风险与处理策略

### 风险一：STEP 导入后拓扑编号变化

处理：

- 不依赖 Face ID 和 Edge ID；
- 使用 Part UID；
- 使用名称、质心、包围盒和几何指纹；
- 保存空间定位数据。

### 风险二：焊缝面创建产生短边或自相交

处理：

- 统一几何容差；
- 合并近邻顶点；
- 路径平滑和小边抑制；
- 输出前质量检查。

### 风险三：孔边或无关近邻被误判为焊缝

处理：

- 排除孔边和短边；
- 检查有效接近长度；
- 检查面法向和方向一致性；
- 使用负例回归测试。

### 风险四：焊缝候选误识别

处理：

- 多种原始几何证据共同验证；
- 置信度；
- 最小长度；
- 最大间隙；
- 用户审核；
- 黑名单和白名单规则。

### 风险五：输出 STEP 在 HyperMesh 中拓扑变化

处理：

- 建立固定测试模型；
- 每个版本进行 HyperMesh 回归；
- 输出源装配与独立焊缝面的统一装配；
- 通过 `SEAM` 层级、稳定名称和项目数据库保存引用关系。

---

## 35. Agent 开发要求

Agent 在实现时必须遵守：

1. 不允许把所有逻辑写入单个脚本；
2. 领域模型、几何算法、UI、数据持久化必须分层；
3. 所有阈值必须配置化；
4. 所有公开函数必须有类型标注；
5. 几何操作必须有异常处理；
6. 所有焊缝候选和焊缝面修改必须可恢复；
7. 不允许直接依赖 OCCT 临时拓扑 ID；
8. 所有长任务必须运行在工作线程；
9. GUI 线程中禁止执行大规模几何计算；
10. 每个阶段必须可单独运行和测试；
11. 必须优先建立最小闭环，再扩展算法；
12. 每完成一个版本，必须使用测试 STEP 和 HyperMesh 做实际验收。

---

## 36. 当前开发任务：焊缝识别与创建

基础 STEP 读取、装配树、预览、缓存和导出通道已完成，后续开发只围绕焊缝功能推进：

1. 建立零件对和面/边空间邻接索引；
2. 实现 T 型、对接型和搭接型候选识别；
3. 输出间隙、方向、长度、重叠区域、路径和置信度；
4. 提供候选审核、修改、忽略和手工新增；
5. 创建独立焊缝 Surface；
6. 执行焊缝面质量检查；
7. 输出源装配与 `SEAM` 合并的单一完整 STEP；
8. 用标准焊缝装配和 HyperMesh 完成验收。

不安排小零件清理、钣金分类、中面抽取、网格生成或 HyperMesh 自动化任务。

---

## 38. 最终交付物

项目最终应交付：

```text
GeoWeld Prep Python 桌面程序
焊缝识别配置模板
焊缝测试 STEP 装配
自动化测试
完整 `model_complete.step`
项目开发文档
用户使用说明
```

---

## 39. 最终工作流验收

项目最终应能够完成：

```text
用户导入原始 STEP
→ 分析零件对和几何邻接关系
→ 自动识别 T 型、对接型和搭接型焊缝候选
→ 用户审核、修改或新增候选
→ 自动创建独立焊缝几何面
→ 执行焊缝面质量检查
→ 输出单一完整 STEP（源装配 + SEAM）
→ 手工导入 HyperMesh 验证位置和可追溯性
```

该闭环是 GeoWeld Prep 项目的最终验收标准。
