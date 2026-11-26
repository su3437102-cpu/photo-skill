---
name: photo-quality-grade
description: 测量摄影照片的亮度/RGB 直方图、色彩分布和主体背景光照关系，在保留拍摄意图的前提下修复已确认的基础影调问题。用于照片曝光诊断、色阶和自动调色、局部质量分析、修前修后对照；不以直方图形状或统计量直接判定美丑。
---

# 摄影照片直方图修复 v1.3

先诊断，再判断是否需要修复。技术质量、风格符合度与审美评价是三个不同问题：直方图可描述色调和触边风险，不提供通用审美分数。保留身份、物体、构图、风格与摄影师的明暗意图，不重绘照片或凭空恢复已丢失的纹理。

## 执行流程

1. **审视原图与意图。** 看完整原图，识别高调、低调、夜景、剪影、雾景、胶片/风格化或自然校正。无法判断则使用 `unknown`，仅分析；不从直方图形状自动推断拍摄意图。用户仅问好坏时不修改照片。
2. **测量。** 从技能目录运行 `python scripts/photo_histogram.py analyze "<照片>"`。检查 P01/P50/P99、P05–P95、亮度与 RGB 直方图、已有触边、RMS 对比度、熵及色彩组织。用 `--subject X,Y,W,H`（近似框）或 `--subject-mask mask.png`（已确认的单通道主体蒙版）额外测主体与背景的独立数据、光照关系。可重复 `--exclude X,Y,W,H` 排除明确的边框或角标。坐标为 EXIF 旋正后的归一化坐标；没有可信主体则不猜造主体数据。
3. **选择具体问题。** 将观察与问题分开。例如左偏只是低调观察，主体因非预期欠曝而难辨才是待修问题；RGB 触边也须确认位置及内容。用户要求自然基础修复且视觉确认缺陷时，使用 `--intent natural --issue low-contrast|underexposure|overexposure`；多项确认时才使用 `--issue auto`。不明或有意风格默认不启动全局拉伸。已截成同值的区域优先查母版。主体问题可用 `--target subject` 试验全局曲线，但这不是局部蒙版编辑；背景受损时改用真实局部工具。
4. **候选与复测。** 先运行 `plan`，沿用参数（默认修复强度 0.75，建议先小幅度）；采用实际渲染的多个幅度，检查分位点变化、每通道新增触边、各区域有效跨度、主体与背景分离度及色域。全部不合格返回 `unchanged`，保留原图。若用户要求修图，将同一参数用于 `apply "<照片>" --intent natural --issue ... --output "<新文件>.png"`。比较原图和输出的整体观感及 100% 重要局部；不能将数值优化当作审美提升。
5. **交付。** 保留母版，报告实际操作、前后指标、保留内容、残余风险与不确定性；如无需修改说明原因。保存 plan/apply 的 JSON，按需运行 `python scripts/photo_histogram_report.py measurements.json --before-image input.png --after-image result.png --output comparison.png`，还可用 `--region subject` 或 `--region background` 单独生成区域图。未生成结果时仅用 JSON 绘制原图数据，不伪造修复。用户要求进阶曝光、白平衡、局部处理、构图、风格匹配或 NIMA 时读[进阶调整](references/adjustment.md)。

## 参考

- [直方图规则](references/histogram.md)：测量定义、CLI 参数、候选和验收阈值。
- [研究依据](references/sources.md)：教程及论文结论和实现差异，不将数据集相关性误当因果或强制审美标准。
- [阈值](references/rules.json)：工程保守默认值，非由论文证明的最佳参数。

脚本依赖 Python 3.10+、Pillow（建议 10.1+）和 NumPy。支持常见单帧 8 位 SDR 输入；输出是旋正后的带 sRGB ICC 的无损 PNG。RAW、HDR 和高位深母版交由对应编辑器处理，或导出 SDR 工作副本分析。默认命令从 v1.2 的主动拉伸改为诊断安全模式，需明确自然修复意图才输出候选。
