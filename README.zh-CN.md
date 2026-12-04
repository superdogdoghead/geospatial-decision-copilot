# 证据驱动的地理空间决策 Copilot

这是面向城市能源规划、GIS 数据审查和研究团队的本地产品原型。它把计算结果与情景、单位、数据质量提示和证据路径放在同一工作流中。Copilot 使用确定性的离线路由和回答模板。

- **热需求浏览器**使用虚构建筑，展示 Existing、Usual、Advanced、建筑级 B0/B1 和数据集级 B2。
- **用户数据分析**支持符合现有矩形契约的 CSV，提供校验、警告确认、显式计算、来源追踪和本地导出。
- **真实几何审计**使用另行准备的 Flensburg ALKIS 归档，只展示 Polygon 几何、面积、质心、接触和重叠。无归档时，两个合成流程仍可运行。

使用 Python 3.12，按[英文快速启动](README.md#quick-start)安装依赖，再运行 `python -B run_app.py`。打开[本地工作台](http://127.0.0.1:8501)。问题未指定情景时，解释器默认使用 Existing，请以答案的证据情景为准。

本地候选通过 21 项科研测试和 221 项产品测试，其中包括 54 项 Polygon 测试。既有 Copilot、数值和 Fake Planner Evals 全部通过。该项目尚待最终公开许可审核。真实建筑热需求精度、外部大语言模型和生产部署不属于当前验收范围。

[案例](PRODUCT_CASE_STUDY.md) · [架构](docs/architecture.md) · [许可与署名](ASSET_LICENSES.md)
