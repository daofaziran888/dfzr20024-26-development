"""业务路由汇总：更正刊行专用路由优先注册，通用资源路由按模块 key 分派。"""
from __future__ import annotations

from app.routers import correction, cross_module, resource

# correction 含 /api/publish/... 等显式路径，必须先于 /api/{module}/{entry_id}
# 这类动态路由注册，避免被整数路径参数校验抢先匹配。
ROUTERS = [correction, cross_module, resource]
