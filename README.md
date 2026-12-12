# MGWR 多尺度地理加权回归（QGIS 插件）

面向 QGIS Processing 的多尺度地理加权回归（Multiscale Geographically Weighted Regression, MGWR）插件。基于 PySAL 生态的 `mgwr` 库实现，为点图层提供局部回归系数、邻域局部 R²、残差与统计汇总表。

## 功能

- **两种模型**：MGWR（逐变量带宽）与 GWR（单一带宽）
- **核函数**：Gaussian、Bisquare
- **带宽类型**：自适应 k 近邻、固定距离
- **带宽搜索**：AICc 自动搜索，或指定上下界缩小搜索范围
- **输出**：
  - 点图层：`coef_intercept`、各变量系数、`local_r2`、`resid`
  - 统计 CSV：系数均值、各变量最优带宽、AICc、调整 R²、样本数、运行耗时

字段在 QGIS 中带有中文别名（如「截距系数」「邻域局部 R²」），便于中文成果表达。

## 环境要求

- QGIS 3.28 及以上（开发与测试环境：QGIS 3.44.15 / Windows 11）
- QGIS 自带 Python 中需存在 `mgwr` 库：

```powershell
& "C:\Program Files\QGIS 3.44.15\apps\Python312\python.exe" -m pip install mgwr
```

安装 `mgwr` 会一并带入 `spglm`、`libpysal`、`spreg`、`scikit-learn`，均为纯新增依赖，不会降级 QGIS 已有包。

> Windows 嵌入式 Python 下 `n_jobs=-1` 会触发 `BrokenProcessPool` 崩溃，插件内部已强制 `n_jobs=1`，无需手动设置。

## 安装

1. QGIS 菜单 **Plugins → Manage and Install Plugins…**
2. 左侧选 **Install from ZIP**
3. 选择 `mgwr_qgis.zip`，点 **Install Plugin**
4. 在 **Installed** 标签页勾选「MGWR 多尺度地理加权回归」
5. 在 **Processing → Toolbox** 中搜索 `MGWR`

## 使用

1. 准备包含因变量、自变量数值字段的点图层（必须是投影坐标系）
2. 打开算法对话框，依次选择输入图层、因变量、模型、自变量、核函数、带宽类型
3. 带宽上下界留空则由 AICc 自动搜索
4. 指定系数输出图层（建议 `.gpkg`）与统计 CSV 路径，运行
5. 对输出图层的 `coef_*` 字段做分级配色，即可查看系数的空间分布

> 输出为 Shapefile 时，字段名受 DBF 限制会截断到 10 字符；使用 GeoPackage 可保留完整字段名。

## 参考结果

仓库随附的示范数据（赣州 200 个点，含两个方向相反的空间梯度）实测结果：

| 项 | 数值 |
|---|---|
| 带宽（截距 / dist_cbd / green_rate） | 44 / 43 / 45 |
| AICc | 2772.8637 |
| 调整 R² | 0.9918 |
| 运行耗时 | 约 5 秒 |

## 许可

MIT License
