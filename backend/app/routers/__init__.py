"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import reshoot, resource

# 专用补拍工作流路由先注册，避免 /api/{module}/{id} 动态路由抢先匹配业务编码路径。
# 每个元素都是路由模块，main.py 统一取其 .router 注册。
ROUTERS = [reshoot, resource]
