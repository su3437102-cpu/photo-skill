# photo-skill

以摄影理论、色彩科学和可复测图像数据为依据的摄影分析 Skill 集合。

本项目将**客观技术诊断、摄影表达与主观审美**分开：直方图不是美学评分，色轮规则也不是照片好坏的标准。先理解拍摄意图，再测量、解释、提出有明确目标的建议；必要时生成候选并复测，保留原始照片。

## Skill 一览

| Skill | 版本 | 用途 | 获取 |
| --- | --- | --- | --- |
| [摄影照片直方图修复](photo-quality-grade/SKILL.md) | v1.3 | 曝光、影调、RGB 通道触边、主体与背景光照关系；仅在明确自然修复意图后生成候选 | [源码目录](photo-quality-grade/) · [ZIP](packages/photo-quality-grade-v1.3.zip) |
| [摄影色彩和谐与配色分析](photo-color-harmony/SKILL.md) | v1.0 | 面积加权色板、综合色差、明度／色度、色相几何、区域配色和参考图比较 | [源码目录](photo-color-harmony/) · [ZIP](packages/photo-color-harmony-v1.0.zip) |

## 01 · 摄影照片直方图修复（photo-quality-grade）

- 分开测量亮度与 R/G/B 直方图、分位点、影调跨度、通道触边、RMS 对比度和熵。
- 测量色相分布、联合 RGB 分布和色彩丰富度；有可信的主体蒙版或矩形时，测量主体与背景的光照、色彩关系。
- 区分自然校正、高调、低调、夜景、剪影、雾景及风格化表达；未知意图默认仅诊断。
- 自然修复使用显式问题（欠曝、过曝、低反差等）生成多个影调候选，实际渲染并复测，避免新增通道触边及其他区域退化；未达护栏时保留原图。
- 输出前后 JSON 数据、亮度／RGB 直方图及 PNG 对照报告。原图只读，不重绘照片或复原已丢失的纹理。

详见 [执行规则](photo-quality-grade/references/histogram.md)、[进阶调整](photo-quality-grade/references/adjustment.md)、[研究依据](photo-quality-grade/references/sources.md)。

## 02 · 摄影色彩和谐与配色分析（photo-color-harmony）

- 在统一 sRGB／D65 CIELAB 条件下提取代表性色板及真实像素面积、L*、C*、h°，计算色彩丰富度与色相分布。
- 计算 CIEDE2000 色差、明度差、Ou–Luo 孤立双色和谐模型；色相几何模板用于描述配色结构，不当作照片美学分数。
- 分析 3×3 网格、相邻颜色关系和主体／背景／自定义区域配色，避免将全图色板等同于空间构图。
- 对参考图或修图前后进行双向色板距离、联合 RGB 分布及有效色相分布比较；输出可复测的非破坏性调色建议。
- 生成色板、区域与对照 PNG 报告，默认**仅分析，不实际修改图像**。

详见 [指标与公式](photo-color-harmony/references/analysis.md)、[应用与验收](photo-color-harmony/references/workflow.md)、[研究依据](photo-color-harmony/references/sources.md)。

## 如何使用 Skill

### 在支持 Skill 的 AI 助手中引用

下载对应 ZIP 或复制整个 Skill 目录到支持 Agent Skills 的工具中，保持 `SKILL.md`、`scripts/`、`references/`（及 `agents/`）目录结构。具体安装、选择 Skill 的方式取决于所使用的客户端；仅将链接发给助手并不一定已经安装。

示例请求：

> 使用 photo-quality-grade 分析这张照片的亮度与 RGB 直方图，判断低调是否属于拍摄意图。只分析，给我主体与背景的差异及实际数据，不改原图。

> 使用 photo-quality-grade，按自然修复意图解决这张照片已确认的低反差问题，先生成候选并检查新增触边；保留原图，输出修复后的 PNG 与前后直方图对照。

> 使用 photo-color-harmony 分析这张照片的主色、色彩面积、主体和背景配色，以及哪些区域可能发生颜色竞争；不要把互补色或相似色直接判定为好坏。

> 使用 photo-color-harmony 比较原片与参考照片的色板、Lab 色差、明度和色度关系。说明可尝试的调色方向，但保留肤色、主体与真实物体颜色。

### 直接运行 Python

准备 Python 3.10+，安装依赖（NumPy、Pillow）：

```bash
git clone https://github.com/su3437102-cpu/photo-skill.git
cd photo-skill
python -m pip install -r requirements.txt
```

从仓库根目录运行以下命令，将 `input.jpg`、`reference.jpg` 替换为实际文件路径。使用新的输出文件名。

**直方图：诊断、试验候选与实际修复**

```bash
python photo-quality-grade/scripts/photo_histogram.py analyze input.jpg > histogram.json

# 仅当确认自然校正和低反差问题时执行：
python photo-quality-grade/scripts/photo_histogram.py plan input.jpg --intent natural --issue low-contrast > plan.json

# 明确要求输出修复照片时执行；若未通过护栏，可能不会生成修复文件。
python photo-quality-grade/scripts/photo_histogram.py apply input.jpg --intent natural --issue low-contrast --output corrected.png > repair.json

# 仅在 corrected.png 实际生成后执行：
python photo-quality-grade/scripts/photo_histogram_report.py repair.json --before-image input.jpg --after-image corrected.png --output histogram-report.png
```

**色彩：配色分析、参考图比较与报告**

```bash
python photo-color-harmony/scripts/photo_color_harmony.py analyze input.jpg --colors 6 > color.json
python photo-color-harmony/scripts/photo_color_report.py color.json --photo input.jpg --output color-report.png

python photo-color-harmony/scripts/photo_color_harmony.py compare input.jpg --reference reference.jpg > comparison.json
python photo-color-harmony/scripts/photo_color_report.py comparison.json --photo input.jpg --reference-photo reference.jpg --output comparison-report.png
```

两模块均支持已确认的主体蒙版：`--subject-mask subject.png`，或近似主体框 `--subject 0.25,0.15,0.5,0.7`。矩形使用 EXIF 旋正后的归一化 `X,Y,W,H`，不是自动语义分割；蒙版应为旋正后同尺寸单通道 PNG。不要编造主体或从肤色范围直接猜测人物。

### 联合工作流

1. **观察原图、明确目的**：自然纪实、商业、艺术或有意的特殊影调。
2. **直方图诊断**：检查技术曝光、影调与颜色通道风险；若确认有缺陷且要求修复，才试验候选。
3. **配色分析**：根据统一色彩空间分析候选或原片的颜色结构及空间关系；如照片无需基础修复，可直接用原图。
4. **视觉验收及交付**：对照原片、实际候选和局部细节，记录数据、保留内容和不确定性。不能由单个指标得出绝对“更美”的结论。

## 参考研究与功能映射

以下列出主要依据（更多来源、研究数据与实现差异见各 Skill 的 `references/sources.md`）：

| 研究 / 理论 | 与本项目的关系 |
| --- | --- |
| Cambridge in Colour, [Camera Histograms: Tones & Contrast](https://www.cambridgeincolour.com/tutorials/histograms1.htm) & [RGB and Luminosity](https://www.cambridgeincolour.com/tutorials/histograms2.htm) | 亮度与各通道直方图、截断风险、高低调意图 |
| Ke, Tang & Jing (2006), [The Design of High-Level Features for Photo Quality Assessment](https://www.microsoft.com/en-us/research/wp-content/uploads/2016/02/photoquality_cvpr06.pdf) | RGB 分布、百分位反差、可辨色相；本项目不复现质量分类器 |
| Wang et al. (2022), [When Might We Break the Rules?](https://doi.org/10.1371/journal.pone.0269152) | 主体背景光照关系和摄影规则的反例，不把统计相关性当作强制准则 |
| Redies et al. (2025), [The Aesthetics Toolbox](https://pmc.ncbi.nlm.nih.gov/articles/PMC11909096/) | 可计算图像属性及任务相关的指标选择 |
| Talebi & Milanfar (2018), [NIMA: Neural Image Assessment](https://arxiv.org/html/1709.05424v2) | 候选比较与评分分布的研究启发；未附带 NIMA 模型 |
| Ou & Luo (2006), [A colour harmony model for two-colour combinations](https://doi.org/10.1002/col.20208) | 孤立颜色对的和谐模型，不推广为多色照片的审美评分 |
| Schloss & Palmer (2011), [Aesthetic response to color combinations](https://pmc.ncbi.nlm.nih.gov/articles/PMC3037488/) | 区分色彩和谐、相似性、偏好及前景背景关系 |
| Cohen-Or et al. (2006), [Color Harmonization](https://igl.ethz.ch/projects/color-harmonization/) | 色相模板及空间关系；仅借鉴几何分析，未实现自动色相重映射 |
| Wang et al. (2022), [Attribute analysis and modeling of color harmony based on multi-color feature extraction in real-life scenes](https://doi.org/10.3389/fpsyg.2022.945951) | 多色面积、明度／色度、区域和邻接描述；不复现其训练模型 |
| Sharma, Wu & Dalal (2005), [The CIEDE2000 Color-Difference Formula](https://doi.org/10.1002/col.20070) · [验证数据](https://www.hajim.rochester.edu/ece/sites/gsharma/ciede2000/) | 统一白点下的感知色差及公式验证 |
| Hasler & Süsstrunk (2003), [Measuring Colourfulness in Natural Images](https://infoscience.epfl.ch/entities/publication/e64ec735-2e1b-45ea-bc83-71f6d735068e) | 对立色通道的色彩丰富度指标 |
| Chang et al. (2015), [Palette-based Photo Recoloring](https://research.google/pubs/palette-based-photo-recoloring/) | 代表性色板分析的研究启发，不复现完整换色算法 |

## 目录

```text
photo-skill/
├── README.md
├── requirements.txt
├── photo-quality-grade/          # v1.3
│   ├── SKILL.md
│   ├── agents/
│   ├── references/
│   └── scripts/
├── photo-color-harmony/          # v1.0
│   ├── SKILL.md
│   ├── agents/
│   ├── references/
│   └── scripts/
└── packages/
    ├── photo-quality-grade-v1.3.zip
    └── photo-color-harmony-v1.0.zip
```

## 范围、验证与限制

- 两个 Skill 原始版本均已做过合成图测试；配色模块还核对了 CIEDE2000 官方发表的 34 组参考色差，并用实际照片验证报告生成。这里的测试是功能／数值验证，不代表某个照片评分准确率或人类偏好预测能力。
- 支持常见单帧 8 位 SDR 图像，进行 EXIF 旋正与色彩管理；RAW、HDR 和高位深母版请使用对应编辑工具导出分析副本。
- 参数阈值是保守工程选择，不表示论文证明的最佳参数。未在审美数据库上重新训练或校准评分模型。
- 脚本在本地读取图像，不需要把照片发送给在线服务。请在有明确授权的环境处理照片，保留原图。
- 两个独立 Skill 可单独使用；源码与 ZIP 保持对应版本一致。

