# 研究依据与实现映射

## 1. Ou & Luo (2006): A colour harmony model for two-colour combinations

[期刊原文 DOI](https://doi.org/10.1002/col.20208) · [作者论文全文镜像](https://www.researchgate.net/publication/229906278_A_colour_harmony_model_for_two-colour_combinations)

受控视觉实验包含 54 种 CIELAB 颜色组合出的 1,431 个色对，CRT 显示器、中灰背景、暗室中评价。论文 Eq.11 将色度差、明度（和及差）、色相作用合成原始双色和谐模型；原数据报告拟合 R²=0.71，不是照片准确率。技能复现其颜色对计算式，保留各分项，禁止将预测值无条件推广到多色影像、不同显示器和真实物体语义。未在该数据集或其他实拍评价数据上校准。

## 2. Schloss & Palmer (2011): Aesthetic response to color combinations: preference, harmony, and similarity

[开放全文](https://pmc.ncbi.nlm.nih.gov/articles/PMC3037488/) · [作者实验室 PDF](https://palmerlab.berkeley.edu/pdf/Schloss%26Palmer%282011%29.pdf)

区分色对整体喜好、色对和谐以及前景色在背景上的喜好。实验中相近色相通常增强色对和谐与整体偏好，但明度反差、单色偏好、图形与背景的关系会改变判断；图形偏好与色相差具有不同趋势。技能因此分别提供全图、主体和背景配色，以及色差、明度差、区域空间关系，不将高和谐等价于高偏好。

## 3. Cohen-Or et al. (2006): Color Harmonization

[ETH Zürich 研究项目](https://igl.ethz.ch/projects/color-harmonization/) · [完整论文](https://igl.ethz.ch/projects/color-harmonization/harmonization.pdf)

论文依据 HSV 色相轮旋转谐调模板，使用饱和度加权距离和图割优化考虑空间关系，再调整色相。指出仅按最近扇区改变颜色可能造成局部颜色不连续，分割困难还会影响同一对象的颜色一致。技能只借鉴旋转模板与颜色权重思想，采用明确定义的 Lab LCh 简化几何用于诊断，不复刻其全套 HSV 模板、图割优化或自动换色。不把几何适配当成实证美学分数。

## 4. Wang et al. (2022): Attribute analysis and modeling of color harmony based on multi-color feature extraction in real-life scenes

[Frontiers in Psychology 原文](https://doi.org/10.3389/fpsyg.2022.945951)

164 张影视场景截图与 84 位观察者评价。研究以多色统计、空间密度、明度、色调、冷暖及面积差构建特征，统计上多项因素与和谐评价相关。这是有特定来源与筛选标准的样本，其训练模型及预测性能不能直接套用于照片。技能独立提取面积、Lab 明度/色度、区域及邻接分布，冷暖轴仅为可重复的启发式描述，没有训练、复现其回归模型。

## 5. Sharma, Wu & Dalal (2005): The CIEDE2000 Color-Difference Formula

[研究者公式及测试数据](https://www.hajim.rochester.edu/ece/sites/gsharma/ciede2000/) · [论文 DOI](https://doi.org/10.1002/col.20070)

用于给出统一白点下色差计算。实现由公开方程推导，依照论文测试色对检查临界色相环绕、零色度以及标准数值。不是色彩和谐公式。不同场景、显示条件及白点会改变色差感知。

## 6. Hasler & Süsstrunk (2003): Measuring colourfulness in natural images

[EPFL 论文及 PDF](https://infoscience.epfl.ch/entities/publication/e64ec735-2e1b-45ea-bc83-71f6d735068e)

通过自然图像的对立色轴统计预测感知色彩丰富程度。代码执行 rg/yb 均值和方差模型，使用原始 8 位 sRGB 码值。高指标不意味着高审美、好配色或应增加饱和度。

## 7. Chang et al. (2015): Palette-based Photo Recoloring

[Google Research 论文](https://research.google/pubs/palette-based-photo-recoloring/)

通过色板编辑降低摄影调色操作复杂度。技能采用确定性面积加权 Lab 聚类提取代表性色板，仅作分析/报告，未实现论文的完整色彩转移算法。小色块和语义物体可能被聚类简化，因而提供独立区域和空间统计。

## 8. 色彩科学与跨模块一致性

[ICC sRGB Registry](https://registry.color.org/rgb-registry/srgb) 记载 sRGB 原色、D65 参考白、传递曲线；[W3C CSS Color 4](https://www.w3.org/TR/css-color-4/#color-conversion-code) 描述 RGB 与 Lab/OKLab 转换和 D50/D65 白点差异。这里选择 D65 Lab，以便与基础直方图 Skill 中相对亮度 L* 原则一致。固定白点、采集条件、ICC 转换和像素统计规则。不要把本 Skill 的数值直接混用到未经白点转换的 CSS Lab 等环境。

所有色板规模、合并阈值、色相门槛、几何扇区及潜在点缀色阈值属于 v1.0 工程选择；不代表以上研究证明的最佳配色参数。色彩和谐、喜好、美学质量、技术质量及参考风格距离互相区别。
