"""FeedLens verify 真实数据流检查。

这些检查不走产品运行路径（不被 app.py / agents / utils 导入），
只由 scripts/verify.py 在隔离的临时目录里调用。
"""
