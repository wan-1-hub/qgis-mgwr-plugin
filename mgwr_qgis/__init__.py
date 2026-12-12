# 中文说明：管理 MGWR Processing provider 的插件加载与卸载生命周期。

from qgis.core import QgsApplication


class MGWRPlugin:
    """负责向 QGIS 注册和移除 MGWR Processing provider 的插件壳类。"""

    def __init__(self, iface):
        """保存 QGIS 接口并初始化 provider 引用。"""
        self.iface = iface
        self.provider = None

    def initGui(self):
        """插件启用时创建 provider 并注册到 Processing 注册表。"""
        if self.provider is not None:
            return

        from .provider import MGWRProvider

        self.provider = MGWRProvider()
        QgsApplication.processingRegistry().addProvider(self.provider)

    def unload(self):
        """插件禁用时移除 provider，并清空插件持有的引用。"""
        if self.provider is None:
            return

        QgsApplication.processingRegistry().removeProvider(self.provider)
        self.provider = None


def classFactory(iface):
    """创建并返回负责 provider 生命周期的插件壳对象。"""
    return MGWRPlugin(iface)
