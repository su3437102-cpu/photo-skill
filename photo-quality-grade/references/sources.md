# 摄影理论与直方图修复的研究依据

本页对应 Cambridge in Colour 教程、Ke 等、PLOS ONE、Aesthetics Toolbox 和 NIMA。Cambridge 系列第二篇补充独立 RGB 通道的解释。亮度分布可量化影调属性，但不能独立判断质量，本文将像素分布、局部光照特征与评分分布分别映射到适用的操作。

## 1. Cambridge in Colour · Camera Histograms: Tones & Contrast

直方图描述亮度分布，影调和反差随场景与表达显著变化。低调偏暗、高调偏亮，雾在局部和全图都可能自然缩小影调范围。同一张图的天空、主体和前景也可能有不同分布。灯、太阳或高反射的极小区域可合理触到亮端。渲染图中压成同值的区域不能靠下拉高光恢复原纹理。[第一篇原文](https://www.cambridgeincolour.com/tutorials/histograms1.htm)

系列第二篇补充了亮度直方图对单通道过曝不敏感的问题。红花或蓝光可以某一通道已触边而亮度仍居中。技能采用线性 sRGB 的 Rec.709 权重计算亮度，再用 sRGB 编码到 0–1。这一指标定义与教程示例的近似权重不同。另统计每通道、任一通道和三通道共同触边。[系列第二篇](https://www.cambridgeincolour.com/tutorials/histograms2.htm)

## 2. Ke、Tang、Jing · The Design of High-Level Features for Photo Quality Assessment

CVPR 2006。由摄影师的主体分离、用色用光、基本技术出发，设计边缘分布和边缘包围盒、RGB 颜色分布、可感知色相数量、模糊、对比度、平均亮度等特征。例子包括用三通道拉普拉斯响应统计边缘空间布局，用频谱和小波信息估计模糊，用合并 RGB 直方图的中央 98% 宽度衡量对比。朴素贝叶斯在 DPChallenge 约 60,000 张已评分照片中取最高和最低各 10%，报告约 72% 分类准确率和 27.8% 等错误率。中间 80% 的质量差异和非同类摄影风格超出这项验证。[论文 PDF](https://www.microsoft.com/en-us/research/wp-content/uploads/2016/02/photoquality_cvpr06.pdf)

论文 §4.5 中的合并直方图 `H = H_R + H_G + H_B` 归一化后，取 `P99 − P01`。技能单独输出该指标，并用亮度分位点求曲线。亮度均值是另一项分类输入，论文指出主体正确曝光可能让整图均值远离 50% 灰。RGB 色彩直方图用每通道 16 桶，在 4,096 维上比较分布。色相数量用 20 桶，仅对限定亮度和饱和度的像素统计。后两项可用于颜色组织分析。

## 3. Wang、Lee、Lee · When Might We Break the Rules?

PLOS ONE 2022。作者取 AVA 平均分最高、最低各 5%（各 12,777 张），用九个特征训练逻辑回归和随机森林，再对被模型误判的高分照片做人工分析。五折错误率分别为 22.81% 和 21.73%。这是数据集关联与案例归纳，不能用来证明某次裁切能提高审美。居中地平线可由倒影、跨线元素、引导线或丰富前景支撑。居中主体可由对称、框中框、圆形、叙事元素或透视支撑。文中的居中地平线区间 0.475–0.525 属于其实验设置。[论文全文](https://doi.org/10.1371/journal.pone.0269152)

文中以 HSV V 的主体和背景均值 `Ls`、`Lb` 计算 `log(Ls/Lb)`。分组统计中高分组平均亮度百分位较低，主体—背景光照反差百分位较高。基础修复的技术映射是允许带主体框重复测量和护栏检查，保留局部与全局结果的区别；不把分类相关性当作全图灰点或反差的最佳值。构图反例留作后续分析。

## 4. Redies 等 · The Aesthetics Toolbox

Behavior Research Methods 2025。提供 43 项可计算图像属性（QIP），涵盖 CIELAB L* 的 RMS 对比、边缘密度、颜色统计及色相熵、构图平衡、镜像对称、方向各向异性、傅里叶及分形特征、自相似等。开源项目提供页面、离线 Python 和批算脚本。研究明确强调选择与任务相关的指标。尺寸、色彩空间、缩放、压缩及实现版本会影响数值。复杂度相关指标在他们的 1,000 张 AVA 照片中相关强度有差异，不宜简单相加；色相熵对「和谐」或「有趣」等不同评价维度也可能产生不同方向的关联。[开放全文](https://pmc.ncbi.nlm.nih.gov/articles/PMC11909096/) · [源码与文档](https://github.com/RBartho/Aesthetics-Toolbox)

在工程实现中固定 sRGB 和像素网格。按线性相对亮度计算 CIELAB L*，以总体标准差衡量 RMS 反差，以 `−Σp log₂p` 衡量亮度熵。工具箱的熵实现会对观测最亮值重标定。本技能以固定 L*=0–100 的 256 桶对比前后，便于追溯同一档亮度的变化。统计量不作为强制最大化目标。

## 5. Talebi、Milanfar · NIMA: Neural Image Assessment

IEEE TIP 2018。模型从 ImageNet CNN 微调，用有序分桶的累积分布距离拟合人类评分分布。AVA 美学评分为 1–10，TID2013 技术质量评分为 0–9。输出均值用于候选排序，标准差反映预测的评分分歧。论文分别演示遍历 726 个局部拉普拉斯调节组合、用技术模型挑选降噪参数。对比度拉伸在个别测试图上的评分较高，变化并非处处单调。[论文全文](https://arxiv.org/html/1709.05424v2) · [Google Research 说明](https://research.google/blog/introducing-nima-neural-image-assessment/)

基础修复采用候选生成、实际渲染、同图复测的流程。基础候选以像素直方图和新增截断衡量。NIMA 文中的评分直方图由人对图片的评分构成，属于后续可选排序。

## 参数来源

可操作的汇总为「亮度与 RGB 分开测量 → 百分位估计可用影调 → 单调曲线与色域保护 → 全分辨率重测」。`rules.json` 的阈值、控制点、候选比例和允许新增触边量均是此实现的参数。五份来源用于确定指标和实验依据。详见[基础直方图规则](histogram.md)。

## 6. Datta、Joshi、Li、Wang · Studying Aesthetics in Photographic Images Using a Computational Approach

ECCV 2006。将曝光、色彩分布等低层特征用于学到的人类评分预测。利用 64 桶联合 RGB 色彩分布描述颜色组织，文中还将分布与均匀颜色参考比较；本技能只保存 64 桶联合计数，不执行论文中的 EMD、分类器或评分。平均亮度与曝光问题并非一一对应，允许有意的极端曝光或艺术风格。[论文索引与 DOI](https://mlanthology.org/eccv/2006/datta2006eccv-studying/)

## 7. Hasler、Süsstrunk · Measuring Colourfulness in Natural Images

SPIE Human Vision and Electronic Imaging VIII, 2003；研究感知色彩丰富度，以 RGB 对立色差的统计矩描述色彩。技能采用 rg=R−G、yb=(R+G)/2−B 的总体均值、标准差合成公式（8 位 sRGB 码值）。只作颜色组织的客观描述，不将结果越高视为越美。[EPFL 论文及 PDF](https://infoscience.epfl.ch/entities/publication/e64ec735-2e1b-45ea-bc83-71f6d735068e)

## v1.3 实现边界

- Ke 色相分析：实现 20 桶可辨色相及显著桶计数，不实现其质量分类器；灰度/无可靠色相时报告 null 而非人为打分。
- PLOS 主体/背景：使用确认蒙版或框的补集计算 HSV V 均值的对数比、编码亮度差，保留已有明暗关系作为工程护栏。框不是研究论文的显著性分割算法。相关性不能证明增强分离度会增加美感。
- 高调、低调、雾景、夜景等不自动重设黑白点；自然校正仅在确认技术缺陷后提出候选。同一全局直方图可以对应完全不同的空间构图，质量评价需要区域和视觉语义。
- 所有 v1.3 保护阈值和候选参数属于工程启发式，未在 AVA 上训练或获得实证准确率；禁止引用论文准确率为本技能的表现。NIMA 仍是可选外部模型，不随包附带。
