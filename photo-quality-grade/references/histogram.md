# 基础直方图诊断与修复规则

## 调用

```text
python scripts/photo_histogram.py analyze input.png
python scripts/photo_histogram.py plan input.png --intent natural --issue low-contrast
python scripts/photo_histogram.py apply input.png --intent natural --issue low-contrast --output repaired.png
python scripts/photo_histogram_report.py measurements.json --before-image input.png --after-image repaired.png --output comparison.png
```

`analyze` 给出基线与候选目标，`plan` 复测实际候选，`apply` 写入通过筛选的新 PNG。`--strength` 接受 0–1，v1.3 默认 0.75；1 是明确要求较强修复时的上限。`--intent` 默认 `unknown`（仅诊断）；允许 `natural`、`low-key`、`high-key`、`silhouette`、`haze`、`night`、`stylized`。仅 `natural` 启用全局影调自动修复，表示已确认用户选择自然校正且原图确有待修问题。用 `--issue low-contrast` 试扩展影调、`underexposure` 或 `overexposure` 仅处理对应方向的中间调、`auto` 联合检查（须确认多项问题）、`none` 强制不修改。参考带只是候选生成门槛，不能定义正确曝光。
可选 `--subject X,Y,W,H`（主体矩形代理）或 `--subject-mask mask.png`（已确认主体，EXIF 旋正后尺寸，单帧 1/L PNG，值≥128 为主体）。背景为有效像素中主体补集，至少 64 个像素才报告。两者互斥。默认 `--target image`，可显式 `--target subject` 以主体分位点定锚；无论目标是什么，曲线均作用全图，不是蒙版局部修图。重复 `--exclude X,Y,W,H` 可排除截图边框或界面角标。排除区域不参与统计或映射。使用显示方向下的归一化坐标。

把 `plan` 或 `apply` 的 stdout 保存为 `measurements.json`。报告脚本会用同一刻度画亮度、红、绿、蓝四张前后叠图。省略两个照片路径时只输出直方图；`--region image|subject|background` 选择 JSON 中已有区域（主体/背景直方图归一化到该区的像素数）。analyze 或 unchanged 状态图标题标明未调整。没有适用的系统中文字体时，报告显示英文标签。

接受单帧 8 位 SDR 输入。有嵌入 ICC 时转为 sRGB，缺 ICC 的普通 RGB 假定为 sRGB。应用 EXIF 旋转。Alpha 低于 0.95 的像素保有其输入色值并排除在测量外。输出带 sRGB ICC，保留 Alpha。输出使用新文件名，EXIF 等拍摄元数据随原片保存。

## 测什么

| 测量项 | 含义与用途 |
|---|---|
| 256 桶亮度与 RGB | 对线性 sRGB 取 `Y = 0.2126R + 0.7152G + 0.0722B`，用 sRGB 曲线编码到 0–1，再量化为 256 桶。R、G、B 独立统计。图的纵轴用像素比例，横轴固定 0–255。 |
| P01、P05、P50、P95、P99 | P01 和 P99 估计稳健黑白端，P50 标记全图中间位置，P05–P95 描述主要像素占用范围。端点桶、灯点和图框要与百分位一起读。 |
| 造型与方向 | P25 到 P50 和 P50 到 P75 的差别显示两侧中间调是否堆积，低亮度与高亮度比例显示亮暗分布。压在中间且两端内收，表示有扩充跨度的自由度。两个峰可以来自亮区和阴影共存。 |
| RGB 触边 | 8 位亮端 ≥254、暗端 ≤1。用前后同像素比较，分别报告 R、G、B 新增亮端和暗端，并用任一通道及三通道同时触边的比例做检查。已有截断单列。 |
| 颜色分布 | HSV V、S 均值；V∈[0.15,0.95] 且 S>0.2 的可辨色相分为 20 桶，有效桶定义为计数大于峰值的 5%；无有效色相时为 null。色相熵以有效像素为分母，不能把无彩色等同色相为零。4×4×4 联合 RGB 直方图（归一化前计数），是 Datta 思路的紧凑描述，不是一维通道直方图或论文 kNN 分类器。 |
| 色彩丰富度 | Hasler–Süsstrunk 的 rg=R−G、yb=(R+G)/2−B 对立色轴，使用 8 位 sRGB 码值，计算 √(σrg²+σyb²)+0.3√(μrg²+μyb²)。不等于饱和度、色彩和谐或美学评分。 |
| 局部关系 | 主体/背景分别输出同套指标；记录主体比例、编码亮度平均值差/中位数差以及 HSV V 均值的自然对数比 ln(V_subject/V_background)，任一区均值为零则 null。矩形代理可能混入背景，仅作近似，不声称是精确分割。 |
| 研究指标 | Ke 等的合并 RGB 中央 98% 宽度独立输出。用 CIELAB L* 的总体标准差报告 RMS 反差，并在固定 0–100 区间分 256 桶报告香农熵。 |

全局直方图能稳定测出影调范围、中间调和端点。另输出 `luma_rms_encoded` 与 `luma_entropy_bits`（编码亮度 0–1、固定 256 桶），不同于 L* 指标。 `observational_flags` 只是复核提示，不能直接用于打分或判为曝光失败。照片重新排列像素仍有同一全局直方图，主体、构图、锐度和局部光比另有测量。

亮度直方图用于生成全局影调曲线，RGB 直方图用于看每条通道的分布和约束映射。高饱和颜色即使亮度适中，单条 RGB 通道也可能触边。RGB 分布的峰位差也受画面中实际颜色的影响，从全图直接拉齐三通道可能改掉原来的色彩；白平衡需要确认光源下的中性区。

## 程序如何修复

1. **确认意图与可用层次。** 未确认自然修复意图时只测量，不能自动做曲线。 全尺寸只统计有足够 Alpha、未排除的像素。遇到像素太少、P05–P95 极窄、占用桶太少或黑白点挤在中间调锚点旁，返回输入不足以可靠确定曲线。
2. **定锚点。** 当 P99–P01 少于 0.68，且 P01 高于 0.085，试向 0.05 调整黑点。P99 低于 0.79 时试向 0.88 调整白点。每端移动上限 0.34。P50 取扩展后的线性映射和原 P50 的中间值；仅当指定问题对应相应方向（或 auto）且超出参考带时，向 0.26–0.72 的技术参考带靠拢，总移动不超过 0.14。影调已展开的双峰照片不触发满幅拉伸。
3. **渲染候选。** 按 1、0.75、0.5、0.25 倍尝试。用 `(0,0)`、P01、P50、P99、`(1,1)` 做单调三次 Hermite 曲线，在两端保留过渡。在线性 RGB 对每个像素施加共同的亮度比例。高饱和像素快触及色域边界时，限制该像素的提亮幅度，再沿固定亮度的中性轴收敛色度，保留至少 65% 的线性色度方向偏移。输出量化回 8 位后重算。报告中的压缩比例包含因色域而限制提亮的像素。
4. **全尺寸验收。** 检查候选的最大曲线斜率、色域压缩比例、P05–P95 的损失、分位点距离改善，以及全图和可选主体的新增 RGB 截断。整图任一通道新增亮端和暗端各限 0.10%，主体各限 0.05%，并保留三通道同时触边的限制。同时要求主体/背景的有效跨度不明显损失，非目标主体或背景 P50 漂移 ≤0.075。当原主体背景平均编码亮度差的绝对值 ≥0.08，保留原明暗方向并限制分离度损失 ≤0.04；背景采用整图新增触边限制。这里的阈值是工程护栏，不是审美规律。色彩与熵仅用于诊断和人工比较，不最大化它们。效果接近时取较弱幅度，全部失败时保留原图。已经截成同值的细节应回到母版确认。

阈值均按 SDR 基础修复设定。参考原文用于确定测量方法和实验依据，具体目标、斜率和截断容忍值属于此实施版本。

## 复现与备选

JSON 的 `before`、`after` 保留测量数据和 256 桶。`region_definition` 区分蒙版与矩形代理，`region_relation_before/after` 为区域关系，`target_region` 为定锚区域，`selected.knots` 为 0–1 的输入与输出亮度曲线控制点，`selected.strength` 为候选幅度，`selected.new_clipping` 为全分辨率新增端点。`status=unchanged` 时无合格输出。

- **darktable 自动色阶**按选定 L* 百分位设置输入黑白点，再在其间设置灰点。 [源码](https://github.com/darktable-org/darktable/blob/master/src/iop/levels.c#L214-L251)
- **RawTherapee 自动曝光**从亮度直方图八分位和许可截断范围估算曝光、反差、黑位与高光压缩，适合 RAW 工作流。 [源码](https://github.com/RawTherapee/RawTherapee/blob/dev/rtengine/improcfun.cc#L5455)
- **scikit-image exposure**有可配置黑白端的拉伸，以及全局和局部均衡化。区间拉伸把范围外的像素压到端点，使用时要额外处理尾部和色域。 [源码](https://github.com/scikit-image/scikit-image/blob/v0.25.2/skimage/exposure/exposure.py)
- **ImageMagick**有基于最小最大值的 `-auto-level`，也有按尾部像素求黑白点的 `-contrast-stretch`，可用来做快速对照。 [源码](https://github.com/ImageMagick/ImageMagick/blob/main/MagickCore/enhance.c)
