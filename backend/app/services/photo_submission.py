"""底片交件记录 -- 现场补拍派工单下的每件底片/照片交件。

领域规则集中在 app.services.reshoot_order.ReshootOrderService，
本类只负责把通用资源路由的登记/动作分派到同一套工作流，保证
``/api/photo_submission`` 通用接口与专用补拍接口操作同一份数据。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.reshoot_order import (
    MODULE_SUBMISSION,
    SUB_STATUSES,
    reshoot_service,
)


class PhotoSubmissionService(BaseModuleService):
    MODULE = MODULE_SUBMISSION
    ENTITY = "底片交件记录"
    LIST_FIELDS = [
        "交件号", "派工单编号", "遗迹编号", "所属探方", "底片类型", "拍摄角度",
        "比例尺", "比例核准", "交件人", "交件人角色", "交件时间", "采用状态",
        "闭环状态", "归档照片号", "回执编号", "备注说明",
    ]
    REQUIRED_FIELDS = ["交件号", "派工单编号", "交件人"]
    STATUS_ORDER = SUB_STATUSES
    ACTION_RULES = {
        "核准比例": "已核准",
        "确认采用": "已采用",
        "归档采用": "已采用",
        "结案": "已结案",
        "确认未采用": "已结案",
    }
    NEGATIVE_ACTIONS = ["确认未采用"]

    def run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        values = values or {}
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        sub_no = str(entry.get("交件号", ""))
        action = action.strip()
        if action in ("核准比例", "核准比例尺"):
            result = reshoot_service.verify_scale(sub_no, values)
        elif action in ("确认采用", "归档采用", "采用归档"):
            result = reshoot_service.adopt_submission(sub_no, values)
        elif action in ("结案", "确认未采用", "关闭交件"):
            result = reshoot_service.close_submission(sub_no, values)
        else:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        if not result.get("ok"):
            return None, str(result.get("message", "操作失败"))
        return reshoot_service.get_submission(sub_no) or entry, str(result.get("message", "操作完成"))
