# W1/W2 焊缝识别与建面验证

## 已验证闭环

标准装配 `examples/geoweld_standard_test.step` 已用于真实 OCP 几何集成测试：

1. 读取 23 个带名称零件；
2. 扩展 AABB 粗筛相邻零件对；
3. 使用 `BRepExtrema_DistShapeShape` 计算精确 B-Rep 间隙；
4. 识别 T 型、对接型和搭接型候选并保存路径、长度、间隙、法向角、重叠面积和置信度；
5. 接受候选并创建独立窄条面或桥接面；
6. 检查 Shape 有效性、面积、最短边和最小宽度；
7. 输出同时包含源装配树与 `SEAM` 的单一 `model_complete.step`；
8. 重新读取完整 STEP，核对源组件、`SEAM` 组件数量和稳定名称；
9. 重新打开项目，核对候选、焊缝面和 Action Log 持久化结果。

桌面端提供三种显示模式：正常几何、原模型半透明带框线、原模型纯框线。后两种模式下 `SEAM` 焊缝面始终保持实体、不透明和高亮边界渲染。

`Detect Welds` 是直接执行入口：一次点击完成探测、批量接受和焊缝面创建，并自动进入半透明焊缝聚焦模式。焊缝组件名包含 `SEAM`、类型及连接两侧组件名。预览拾取焊缝后，Model Browser 会选中 `SEAM` 下对应组件；删除操作同步移除预览和导出记录、将候选标为 rejected，并保留 BREP 缓存与 Action Log。

模型预览采用 HyperMesh 风格鼠标映射：左键选择、滚轮缩放、中键拖动旋转、右键拖动平移。中键按下时优先拾取鼠标下方的模型点作为旋转枢轴；未命中几何时，使用鼠标位置在当前焦点深度对应的三维点，不会强制把旋转中心跳到屏幕中心。

标准装配当前识别出 5 条合理候选：2 条标准 T 型、1 条独立筋板 T 型、1 条对接型和 1 条搭接型。对接与搭接测试件的精确间隙均为 0.8 mm。

## 自动验证

```powershell
.\runtime\python\python.exe -m pytest -q
.\runtime\python\python.exe -m ruff check src tests scripts
.\runtime\python\python.exe -m compileall -q src scripts
```

验证结果：13 个测试通过，Ruff 通过，Python 编译通过。

可复现完整样例：

```powershell
.\runtime\python\python.exe .\scripts\run_weld_workflow.py --accept-all
```

输出位于 `build/weld_workflow_demo/exports/`。

## 当前算法边界

W1 首版规则针对轴对齐或接近轴对齐的板类实体/壳体，标准装配已覆盖。旋转板、曲面板、复杂曲线路径、多段路径以及双侧搭接焊仍需后续扩展；当前不会将未识别项伪装成成功结果。HyperMesh 2019 中的位置、名称和拓扑质量仍需按手工验收清单验证。
