# 中文说明：注册 MGWR Processing 算法，并向处理工具箱提供插件名称与标识。

from qgis.core import QgsProcessingProvider

from .mgwr_algorithm import MGWRAlgorithm


class MGWRProvider(QgsProcessingProvider):
    """用于注册 MGWR 算法的 QGIS Processing provider。"""

    def id(self):
        """返回 Processing 注册表使用的稳定标识。"""
        return "mgwr_qgis"

    def name(self):
        """返回处理工具箱中显示的 provider 名称。"""
        return "MGWR 多尺度地理加权回归"

    def longName(self):
        """返回 provider 的完整显示名称。"""
        return self.name()

    def loadAlgorithms(self):
        """将 MGWR 算法加入 Processing 注册表。"""
        self.addAlgorithm(MGWRAlgorithm())
