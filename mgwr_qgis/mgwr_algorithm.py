# 中文说明：实现点图层 MGWR 拟合、邻域局部 R² 计算和结果图层及统计表输出。

import csv
import math
import re
import time

import numpy as np
from qgis.PyQt.QtCore import QVariant
from qgis.core import (
    QgsFeature,
    QgsFeatureSink,
    QgsField,
    QgsFields,
    QgsProcessing,
    QgsProcessingAlgorithm,
    QgsProcessingException,
    QgsProcessingParameterEnum,
    QgsProcessingParameterFeatureSink,
    QgsProcessingParameterFeatureSource,
    QgsProcessingParameterField,
    QgsProcessingParameterFileDestination,
    QgsProcessingParameterNumber,
    QgsWkbTypes,
)
from scipy.spatial import cKDTree


class MGWRAlgorithm(QgsProcessingAlgorithm):
    """对投影坐标系下的点图层运行 MGWR 并输出系数与统计结果。"""

    INPUT = "INPUT"
    Y_FIELD = "Y_FIELD"
    X_FIELDS = "X_FIELDS"
    MODEL = "MODEL"
    KERNEL = "KERNEL"
    FIXED = "FIXED"
    BW_MIN = "BW_MIN"
    BW_MAX = "BW_MAX"
    OUTPUT = "OUTPUT"
    STATS = "STATS"

    def name(self):
        """返回 Processing 算法的稳定标识。"""
        return "mgwr_regression"

    def displayName(self):
        """返回处理工具箱中显示的算法名称。"""
        return "MGWR 多尺度地理加权回归"

    def group(self):
        """返回处理工具箱分组名称。"""
        return "空间回归"

    def groupId(self):
        """返回处理工具箱分组标识。"""
        return "spatial_regression"

    def shortHelpString(self):
        """说明输入要求、带宽范围和结果内容。"""
        return (
            "输入投影坐标系下的点图层、一个数值因变量和一个或多个数值自变量。"
            "带宽下界和上界为可选整数，留空时使用 mgwr 的默认范围。"
            "自适应带宽以邻居数表示，固定带宽以图层坐标单位表示。"
            "结果包括系数点图层和逐项统计 CSV。"
        )

    def createInstance(self):
        """为 Processing 注册表创建算法实例。"""
        return MGWRAlgorithm()

    def initAlgorithm(self, config=None):
        """声明输入字段、模型选项和输出目标。"""
        self.addParameter(
            QgsProcessingParameterFeatureSource(
                self.INPUT,
                "输入点图层",
                [QgsProcessing.TypeVectorPoint],
            )
        )
        self.addParameter(
            QgsProcessingParameterField(
                self.Y_FIELD,
                "因变量字段",
                parentLayerParameterName=self.INPUT,
                type=QgsProcessingParameterField.Numeric,
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                self.MODEL,
                "回归模型",
                options=["MGWR（多尺度）", "GWR（统一尺度）"],
                defaultValue=0,
            )
        )
        self.addParameter(
            QgsProcessingParameterField(
                self.X_FIELDS,
                "自变量字段",
                parentLayerParameterName=self.INPUT,
                type=QgsProcessingParameterField.Numeric,
                allowMultiple=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                self.KERNEL,
                "核函数",
                options=["Gaussian", "Bisquare"],
                defaultValue=0,
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                self.FIXED,
                "带宽类型",
                options=["自适应 k 近邻", "固定距离"],
                defaultValue=0,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.BW_MIN,
                "带宽下界（可选）",
                type=QgsProcessingParameterNumber.Integer,
                defaultValue=None,
                minValue=1,
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.BW_MAX,
                "带宽上界（可选）",
                type=QgsProcessingParameterNumber.Integer,
                defaultValue=None,
                minValue=1,
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterFeatureSink(
                self.OUTPUT,
                "系数输出图层",
            )
        )
        self.addParameter(
            QgsProcessingParameterFileDestination(
                self.STATS,
                "统计表 CSV",
                fileFilter="CSV files (*.csv)",
            )
        )

    def processAlgorithm(self, parameters, context, feedback):
        """执行数据检查、带宽搜索、拟合和文件写出。"""
        started_at = time.perf_counter()
        try:
            return self._process(parameters, context, feedback, started_at)
        except QgsProcessingException:
            raise
        except Exception as error:
            raise QgsProcessingException(f"MGWR 处理失败：{error}") from error

    def _process(self, parameters, context, feedback, started_at):
        """按 Processing 参数组织完整的 MGWR 工作流。"""
        source = self.parameterAsSource(parameters, self.INPUT, context)
        if source is None:
            raise QgsProcessingException("无法读取输入点图层。")
        if QgsWkbTypes.geometryType(source.wkbType()) != QgsWkbTypes.PointGeometry:
            raise QgsProcessingException("输入图层必须是点图层。")
        if source.sourceCrs().isGeographic():
            raise QgsProcessingException("输入图层使用地理坐标系，请先转换为投影坐标系。")

        y_field_name = self.parameterAsString(parameters, self.Y_FIELD, context)
        x_field_names = self.parameterAsFields(parameters, self.X_FIELDS, context)
        if not y_field_name or not x_field_names:
            raise QgsProcessingException("请选择一个因变量字段和至少一个自变量字段。")
        if y_field_name in x_field_names:
            raise QgsProcessingException("因变量字段不能同时作为自变量。")
        if len(set(x_field_names)) != len(x_field_names):
            raise QgsProcessingException("自变量字段不能重复。")

        fields = source.fields()
        y_index = fields.indexFromName(y_field_name)
        x_indices = [fields.indexFromName(field_name) for field_name in x_field_names]
        if y_index < 0 or any(index < 0 for index in x_indices):
            raise QgsProcessingException("所选字段不在输入图层中。")
        if not fields[y_index].isNumeric() or any(
            not fields[index].isNumeric() for index in x_indices
        ):
            raise QgsProcessingException("因变量和自变量都必须是数值字段。")

        model_index = self.parameterAsEnum(parameters, self.MODEL, context)
        kernel_index = self.parameterAsEnum(parameters, self.KERNEL, context)
        kernel = "gaussian" if kernel_index == 0 else "bisquare"
        fixed = self.parameterAsEnum(parameters, self.FIXED, context) == 1
        bw_min = self._optional_integer(parameters.get(self.BW_MIN), "带宽下界")
        bw_max = self._optional_integer(parameters.get(self.BW_MAX), "带宽上界")
        if bw_min is not None and bw_max is not None and bw_min > bw_max:
            raise QgsProcessingException("带宽下界不能大于带宽上界。")

        coordinates, y_values, x_values, input_features = self._read_data(
            source,
            y_index,
            x_indices,
            feedback,
        )
        sample_count = len(coordinates)
        if sample_count < max(3, len(x_field_names) + 2):
            raise QgsProcessingException("有效样本数不足，无法估计当前模型。")

        feedback.setProgress(28)
        model_label = "MGWR" if model_index == 0 else "GWR"
        feedback.setProgressText(f"正在搜索 {model_label} 带宽……")
        try:
            from mgwr.gwr import GWR, MGWR
            from mgwr.sel_bw import Sel_BW

            feedback.setProgress(50)
            if model_index == 0:
                # Sel_BW 默认可能启用多进程，Windows 嵌入式 Python 必须显式使用单进程。
                selector = Sel_BW(
                    coordinates,
                    y_values,
                    x_values,
                    multi=True,
                    kernel=kernel,
                    fixed=fixed,
                    n_jobs=1,
                )
                selector.search(
                    multi_bw_min=[bw_min],
                    multi_bw_max=[bw_max],
                )
                # 带宽只从仍然有效的 Sel_BW 选择器读取，结果对象不提供带宽属性。
                final_bandwidths = np.asarray(selector.bw[0], dtype=float).reshape(-1)
                if len(final_bandwidths) != len(x_field_names) + 1:
                    raise QgsProcessingException("带宽搜索结果与截距及自变量数量不匹配。")

                feedback.setProgressText("正在拟合 MGWR 模型……")
                # MGWR 也显式指定单进程，保持 Windows 嵌入式环境的运行稳定。
                model = MGWR(
                    coordinates,
                    y_values,
                    x_values,
                    selector,
                    kernel=kernel,
                    fixed=fixed,
                    n_jobs=1,
                ).fit()
            else:
                # GWR 搜索一个共享带宽，下界和上界通过库的原生参数传入。
                selector = Sel_BW(
                    coordinates,
                    y_values,
                    x_values,
                    multi=False,
                    kernel=kernel,
                    fixed=fixed,
                    n_jobs=1,
                )
                selected_bandwidth = selector.search(bw_min=bw_min, bw_max=bw_max)
                final_bandwidths = np.full(
                    len(x_field_names) + 1,
                    float(selected_bandwidth),
                    dtype=float,
                )
                feedback.setProgressText("正在拟合 GWR 模型……")
                # GWR 与带宽选择器同样显式使用单进程。
                model = GWR(
                    coordinates,
                    y_values,
                    x_values,
                    selected_bandwidth,
                    kernel=kernel,
                    fixed=fixed,
                    n_jobs=1,
                ).fit()
        except QgsProcessingException:
            raise
        except Exception as error:
            raise QgsProcessingException(f"带宽搜索或 MGWR 拟合失败：{error}") from error

        coefficients = np.asarray(model.params, dtype=float)
        if coefficients.shape != (sample_count, len(x_field_names) + 1):
            raise QgsProcessingException("MGWR 系数结果维度与输入变量不匹配。")
        residuals = np.asarray(model.resid_response, dtype=float).reshape(-1)
        if len(residuals) != sample_count:
            raise QgsProcessingException("MGWR 残差数量与输入样本数不匹配。")

        # params 第 0 列为截距，后续列才按 X_FIELDS 顺序对应自变量。
        if model_index == 0:
            # MGWR 不支持 localR2 属性，按固定距离或自适应邻居数自行计算。
            local_r2 = self._calculate_local_r2(
                coordinates,
                y_values.reshape(-1),
                residuals,
                final_bandwidths,
                fixed,
                feedback,
            )
        else:
            # GWR 的 localR2 已由模型计算，直接使用其结果。
            local_r2 = np.asarray(model.localR2, dtype=float).reshape(-1)
        aicc = float(model.aicc)
        adjusted_r2 = float(model.adj_R2)
        coefficient_means = np.nanmean(coefficients, axis=0)

        output_path = self.parameterAsOutputLayer(parameters, self.OUTPUT, context)
        max_field_name_length = (
            10 if str(output_path).lower().endswith(".shp") else None
        )
        output_fields, _ = self._make_output_fields(
            fields,
            x_field_names,
            max_field_name_length,
        )
        sink, sink_id = self.parameterAsSink(
            parameters,
            self.OUTPUT,
            context,
            output_fields,
            source.wkbType(),
            source.sourceCrs(),
        )
        if sink is None:
            raise QgsProcessingException("无法创建系数输出图层。")

        feedback.setProgressText("正在写入系数图层……")
        for row_index, input_feature in enumerate(input_features):
            if feedback.isCanceled():
                raise QgsProcessingException("处理已取消。")
            output_feature = QgsFeature(output_fields)
            output_feature.setGeometry(input_feature.geometry())
            output_values = [float(value) for value in coefficients[row_index]]
            output_values.extend([float(local_r2[row_index]), float(residuals[row_index])])
            output_feature.setAttributes(input_feature.attributes() + output_values)
            if not sink.addFeature(output_feature, QgsFeatureSink.FastInsert):
                raise QgsProcessingException("写入系数图层时失败。")
            feedback.setProgress(78 + 12 * (row_index + 1) / sample_count)

        stats_path = self.parameterAsFileOutput(parameters, self.STATS, context)
        if not stats_path:
            raise QgsProcessingException("请指定统计表 CSV 的输出路径。")
        runtime_seconds = time.perf_counter() - started_at
        self._write_statistics(
            stats_path,
            x_field_names,
            coefficient_means,
            final_bandwidths,
            aicc,
            adjusted_r2,
            sample_count,
            runtime_seconds,
        )
        feedback.setProgress(100)
        feedback.pushInfo(f"MGWR 完成，有效样本数：{sample_count}。")
        return {self.OUTPUT: sink_id, self.STATS: stats_path}

    def _read_data(self, source, y_index, x_indices, feedback):
        """读取并验证所有样本，保留原始要素以便复制输出。"""
        coordinates = []
        y_values = []
        x_values = []
        input_features = []
        feature_total = source.featureCount()

        for feature_number, feature in enumerate(source.getFeatures(), start=1):
            if feedback.isCanceled():
                raise QgsProcessingException("处理已取消。")
            geometry = feature.geometry()
            if geometry is None or geometry.isNull() or geometry.isEmpty():
                raise QgsProcessingException(f"要素 {feature.id()} 缺少有效点几何。")
            if geometry.isMultipart():
                raise QgsProcessingException(f"要素 {feature.id()} 是多点几何，请先转换为单点。")
            point = geometry.asPoint()
            x_coordinate = float(point.x())
            y_coordinate = float(point.y())
            if not math.isfinite(x_coordinate) or not math.isfinite(y_coordinate):
                raise QgsProcessingException(f"要素 {feature.id()} 的坐标不是有限数值。")

            attributes = feature.attributes()
            try:
                response = float(attributes[y_index])
                predictors = [float(attributes[index]) for index in x_indices]
            except (TypeError, ValueError, OverflowError) as error:
                raise QgsProcessingException(
                    f"要素 {feature.id()} 的因变量或自变量为空或不是有效数值。"
                ) from error
            if not math.isfinite(response) or any(
                not math.isfinite(value) for value in predictors
            ):
                raise QgsProcessingException(
                    f"要素 {feature.id()} 的因变量或自变量包含空值或无穷值。"
                )

            coordinates.append((x_coordinate, y_coordinate))
            y_values.append(response)
            x_values.append(predictors)
            input_features.append(QgsFeature(feature))
            if feature_total > 0:
                feedback.setProgress(25 * feature_number / feature_total)

        if not coordinates:
            raise QgsProcessingException("输入图层没有可用于分析的点要素。")
        return (
            np.asarray(coordinates, dtype=float),
            np.asarray(y_values, dtype=float).reshape((-1, 1)),
            np.asarray(x_values, dtype=float),
            input_features,
        )

    def _calculate_local_r2(
        self,
        coordinates,
        y_values,
        residuals,
        final_bandwidths,
        fixed,
        feedback,
    ):
        """按固定距离或自适应邻居数计算 MGWR 的邻域局部 R²。"""
        sample_count = len(coordinates)
        tree = cKDTree(coordinates)
        local_r2 = np.empty(sample_count, dtype=float)

        if fixed:
            # 固定带宽是坐标距离，必须用半径查询，不能当作邻居数量传给 query。
            radius = float(np.min(final_bandwidths))
            for row_index, coordinate in enumerate(coordinates):
                if feedback.isCanceled():
                    raise QgsProcessingException("处理已取消。")
                neighbor_indices = tree.query_ball_point(coordinate, radius)
                if len(neighbor_indices) <= 2:
                    neighbor_indices = tree.query(coordinate, k=3)[1]
                local_r2[row_index] = self._neighborhood_r2(
                    neighbor_indices,
                    y_values,
                    residuals,
                )
                feedback.setProgress(62 + 14 * (row_index + 1) / sample_count)
        else:
            # 自适应带宽是 k 近邻数量，限制范围以覆盖至少 3 个且不超过全部样本。
            neighbor_count = int(min(final_bandwidths))
            neighbor_count = max(3, min(neighbor_count, sample_count))
            for row_index, coordinate in enumerate(coordinates):
                if feedback.isCanceled():
                    raise QgsProcessingException("处理已取消。")
                neighbor_indices = tree.query(coordinate, k=neighbor_count)[1]
                local_r2[row_index] = self._neighborhood_r2(
                    neighbor_indices,
                    y_values,
                    residuals,
                )
                feedback.setProgress(62 + 14 * (row_index + 1) / sample_count)
        return local_r2

    @staticmethod
    def _neighborhood_r2(neighbor_indices, y_values, residuals):
        """根据邻域残差平方和与因变量总平方和计算局部 R²。"""
        indices = np.asarray(neighbor_indices, dtype=int).reshape(-1)
        neighborhood_y = y_values[indices]
        total_sum_squares = np.sum((neighborhood_y - neighborhood_y.mean()) ** 2)
        if total_sum_squares <= 0:
            return np.nan
        residual_sum_squares = np.sum(residuals[indices] ** 2)
        return float(1.0 - residual_sum_squares / total_sum_squares)

    def _make_output_fields(self, source_fields, x_field_names, max_field_name_length):
        """按目标格式长度限制创建 ASCII 系数列名和局部统计字段。"""
        output_fields = QgsFields(source_fields)
        existing_names = {field.name().lower() for field in output_fields}
        coefficient_names = [
            self._unique_field_name(
                "coef_intercept",
                existing_names,
                max_field_name_length,
            ),
        ]
        coefficient_aliases = ["截距系数"]
        for variable_name in x_field_names:
            coefficient_names.append(
                self._unique_field_name(
                    f"coef_{variable_name}",
                    existing_names,
                    max_field_name_length,
                )
            )
            coefficient_aliases.append(f"{variable_name}系数")

        for field_name, alias in zip(coefficient_names, coefficient_aliases):
            output_field = QgsField(field_name, QVariant.Double, "double", 20, 8)
            output_field.setAlias(alias)
            output_fields.append(output_field)

        for field_name, alias in (("local_r2", "邻域局部 R²"), ("resid", "残差")):
            unique_name = self._unique_field_name(
                field_name,
                existing_names,
                max_field_name_length,
            )
            output_field = QgsField(unique_name, QVariant.Double, "double", 20, 8)
            output_field.setAlias(alias)
            output_fields.append(output_field)
        return output_fields, coefficient_names

    @staticmethod
    def _unique_field_name(original_name, existing_names, max_field_name_length):
        """按可选长度上限生成 ASCII 字段名，并保持现有冲突后缀规则。"""
        ascii_name = re.sub(r"[^A-Za-z0-9_]", "_", original_name)
        if not ascii_name or not ascii_name[0].isalpha():
            ascii_name = f"c_{ascii_name}"
        candidate = (
            ascii_name[:max_field_name_length]
            if max_field_name_length is not None
            else ascii_name
        )
        suffix_number = 1
        while candidate.lower() in existing_names:
            suffix = f"_{suffix_number}"
            if max_field_name_length is None:
                candidate = f"{ascii_name}{suffix}"
            else:
                candidate = (
                    f"{ascii_name[:max_field_name_length - len(suffix)]}{suffix}"
                )
            suffix_number += 1
        existing_names.add(candidate.lower())
        return candidate

    @staticmethod
    def _optional_integer(value, parameter_name):
        """将 Processing 可选数字参数转换为整数或 None。"""
        if value is None or value == "":
            return None
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError) as error:
            raise QgsProcessingException(f"{parameter_name}必须是正整数。") from error
        if not math.isfinite(number) or not number.is_integer() or number < 1:
            raise QgsProcessingException(f"{parameter_name}必须是正整数。")
        return int(number)

    @staticmethod
    def _write_statistics(
        stats_path,
        x_field_names,
        coefficient_means,
        final_bandwidths,
        aicc,
        adjusted_r2,
        sample_count,
        runtime_seconds,
    ):
        """写出每个模型项的平均系数、选择带宽和模型整体统计量。"""
        rows = [("截距", coefficient_means[0], final_bandwidths[0])]
        for index, variable_name in enumerate(x_field_names, start=1):
            rows.append(
                (variable_name, coefficient_means[index], final_bandwidths[index])
            )

        try:
            with open(stats_path, "w", newline="", encoding="utf-8-sig") as csv_file:
                writer = csv.writer(csv_file)
                writer.writerow(
                    [
                        "模型项",
                        "系数均值",
                        "最优带宽",
                        "AICc",
                        "调整R2",
                        "样本数",
                        "运行秒数",
                    ]
                )
                for term_name, coefficient_mean, bandwidth in rows:
                    writer.writerow(
                        [
                            term_name,
                            float(coefficient_mean),
                            float(bandwidth),
                            aicc,
                            adjusted_r2,
                            sample_count,
                            runtime_seconds,
                        ]
                    )
        except Exception as error:
            raise QgsProcessingException(f"写入统计表 CSV 失败：{error}") from error
