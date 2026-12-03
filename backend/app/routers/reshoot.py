"""现场补拍派工单专用接口。

主路径风格：/api/reshoot/...
兼容别名风格：/api/reshoot-orders/...、/api/photo-submissions/...、/api/claims/...
业务规则全部在 app.services.reshoot_order 中，路由层只做参数分派与序列化。

为避免同一处理函数挂多条路径产生重复 Operation ID，这里用 add_api_route
显式注册每条（含别名）路由并给出唯一 operation_id。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query, Request

from app.services.reshoot_order import reshoot_service

router = APIRouter(tags=["现场补拍派工"])


def _body(payload: dict[str, Any] | None) -> dict[str, Any]:
    return payload if isinstance(payload, dict) else {}


def _page_params(page: int, size: int) -> tuple[int, int]:
    return max(page, 1), min(max(size, 1), 200)


def _filters_from_request(request: Request, allowed: set[str]) -> dict[str, str]:
    return {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in allowed and value.strip()
    }


def _get(path: str, fn: Any, operation_id: str) -> None:
    router.add_api_route(path, fn, methods=["GET"], operation_id=operation_id)


def _post(path: str, fn: Any, operation_id: str) -> None:
    router.add_api_route(path, fn, methods=["POST"], operation_id=operation_id)


# ---------------------------------------------------------------------------
# 处理函数（签名即 FastAPI 契约）
# ---------------------------------------------------------------------------

def list_orders(
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> dict[str, Any]:
    page, size = _page_params(page, size)
    filters = _filters_from_request(
        request,
        {"派工单编号", "遗迹编号", "所属探方", "领取人", "领取号", "缺件状态",
         "order_no", "code", "feature_code", "trench_code", "claim_no", "claimant"},
    )
    items, total = reshoot_service.list_orders(
        filters=filters, keyword=keyword, status=status, page=page, size=size
    )
    return {"items": items, "total": total, "page": page, "size": size}


def issue_order(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return reshoot_service.issue_order(_body(payload))


def order_detail(order_no: str) -> dict[str, Any]:
    detail = reshoot_service.order_detail(order_no)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"补拍派工单 {order_no} 不存在")
    return detail


def claim_order(order_no: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return reshoot_service.claim_order(order_no, _body(payload))


def list_order_submissions(order_no: str) -> dict[str, Any]:
    order = reshoot_service.get_order(order_no)
    if order is None:
        raise HTTPException(status_code=404, detail=f"补拍派工单 {order_no} 不存在")
    items, total = reshoot_service.list_submissions(filters={"派工单编号": order_no}, size=200)
    return {"items": items, "total": total, "page": 1, "size": total or 200, "order_no": order_no}


def add_submission(order_no: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return reshoot_service.add_submission(order_no, _body(payload))


def verify_order_scale(order_no: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    body = _body(payload)
    sub_no = str(body.get("交件号") or body.get("submission_no") or "")
    if not sub_no:
        return {"ok": False, "message": "核准比例尺必须提供交件号", "error_code": "MISSING_SUB_NO"}
    return reshoot_service.verify_scale(sub_no, body)


def deliver_order(order_no: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return reshoot_service.deliver_order(order_no, _body(payload))


def close_order(order_no: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return reshoot_service.close_order(order_no, _body(payload))


def reconcile_order(order_no: str) -> dict[str, Any]:
    result = reshoot_service.reconcile(order_no)
    if result is None:
        raise HTTPException(status_code=404, detail=f"补拍派工单 {order_no} 不存在")
    return result


def photo_gaps(
    feature_code: str = Query(...),
    trench_code: str = Query(default=""),
    required: str = Query(default=""),
) -> dict[str, Any]:
    return reshoot_service.gap_view(feature_code, trench_code, required)


def list_submissions(
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> dict[str, Any]:
    page, size = _page_params(page, size)
    filters = _filters_from_request(
        request,
        {"交件号", "派工单编号", "遗迹编号", "所属探方", "交件人", "采用状态",
         "submission_no", "order_no", "person", "submitter", "feature_code", "trench_code"},
    )
    items, total = reshoot_service.list_submissions(
        filters=filters, keyword=keyword, status=status, page=page, size=size
    )
    return {"items": items, "total": total, "page": page, "size": size}


def submission_detail(sub_no: str) -> dict[str, Any]:
    sub = reshoot_service.get_submission(sub_no)
    if sub is None:
        raise HTTPException(status_code=404, detail=f"底片交件号 {sub_no} 不存在")
    return {"ok": True, "submission": sub}


def verify_submission_scale(sub_no: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return reshoot_service.verify_scale(sub_no, _body(payload))


def adopt_submission(sub_no: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return reshoot_service.adopt_submission(sub_no, _body(payload))


def close_submission(sub_no: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return reshoot_service.close_submission(sub_no, _body(payload))


def reopen_claim(claim_no: str) -> dict[str, Any]:
    result = reshoot_service.reopen_claim(claim_no)
    if result is None:
        raise HTTPException(status_code=404, detail=f"领取号 {claim_no} 不存在")
    return result


def deliver_by_claim(claim_no: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    body = _body(payload)
    body.setdefault("领取号", claim_no)
    order_no = str(body.get("order_no") or body.get("order_code") or "")
    if not order_no:
        result = reshoot_service.reopen_claim(claim_no)
        if result is None:
            raise HTTPException(status_code=404, detail=f"领取号 {claim_no} 不存在")
        order_no = str(result["order_no"])
    return reshoot_service.deliver_order(order_no, body)


def list_receipts(
    order_no: str = Query(default=""),
    person: str = Query(default=""),
    sub_no: str = Query(default=""),
    receipt_type: str = Query(default=""),
) -> dict[str, Any]:
    items = reshoot_service.list_receipts(
        order_no=order_no, person=person, sub_no=sub_no, receipt_type=receipt_type
    )
    return {"items": items, "total": len(items)}


# ---------------------------------------------------------------------------
# 路由注册：主路径 + 兼容别名
# ---------------------------------------------------------------------------

# 派工单集合
_get("/api/reshoot/orders", list_orders, "reshoot_list_orders")
_get("/api/reshoot-orders", list_orders, "alias_list_reshoot_orders")
_post("/api/reshoot/orders", issue_order, "reshoot_issue_order")
_post("/api/reshoot-orders", issue_order, "alias_issue_reshoot_orders")

# 派工单详情
_get("/api/reshoot/orders/{order_no}", order_detail, "reshoot_order_detail")
_get("/api/reshoot-orders/{order_no}", order_detail, "alias_reshoot_order_detail")

# 领取
_post("/api/reshoot/orders/{order_no}/claim", claim_order, "reshoot_claim_order")
_post("/api/reshoot-orders/{order_no}/claim", claim_order, "alias_claim_order")

# 工单下交件
_get("/api/reshoot/orders/{order_no}/submissions", list_order_submissions, "reshoot_list_order_submissions")
_get("/api/reshoot-orders/{order_no}/submissions", list_order_submissions, "alias_list_order_submissions")
_post("/api/reshoot/orders/{order_no}/submissions", add_submission, "reshoot_add_submission")
_post("/api/reshoot-orders/{order_no}/submissions", add_submission, "alias_add_submission")

# 工单维度核准比例（body 带交件号）
_post("/api/reshoot/orders/{order_no}/verify-scale", verify_order_scale, "reshoot_verify_order_scale")
_post("/api/reshoot-orders/{order_no}/verify-scale", verify_order_scale, "alias_verify_order_scale")

# 交回 / 归档（deliver 与 archive 两个动词同义）
_post("/api/reshoot/orders/{order_no}/deliver", deliver_order, "reshoot_deliver_order")
_post("/api/reshoot/orders/{order_no}/archive", deliver_order, "reshoot_archive_order")
_post("/api/reshoot-orders/{order_no}/deliver", deliver_order, "alias_deliver_order")
_post("/api/reshoot-orders/{order_no}/archive", deliver_order, "alias_archive_order")

# 关闭工单 / 对照
_post("/api/reshoot/orders/{order_no}/close", close_order, "reshoot_close_order")
_post("/api/reshoot-orders/{order_no}/close", close_order, "alias_close_order")
_get("/api/reshoot/orders/{order_no}/reconcile", reconcile_order, "reshoot_reconcile_order")
_get("/api/reshoot-orders/{order_no}/reconcile", reconcile_order, "alias_reconcile_order")

# 缺项核对
_get("/api/reshoot/gaps", photo_gaps, "reshoot_photo_gaps")

# 交件集合与详情
_get("/api/reshoot/submissions", list_submissions, "reshoot_list_submissions")
_get("/api/photo-submissions", list_submissions, "alias_list_photo_submissions")
_get("/api/reshoot/submissions/{sub_no}", submission_detail, "reshoot_submission_detail")
_get("/api/photo-submissions/{sub_no}", submission_detail, "alias_photo_submission_detail")

# 交件动作
_post("/api/reshoot/submissions/{sub_no}/verify-scale", verify_submission_scale, "reshoot_verify_submission_scale")
_post("/api/photo-submissions/{sub_no}/verify-scale", verify_submission_scale, "alias_verify_photo_submission_scale")
_post("/api/reshoot/submissions/{sub_no}/adopt", adopt_submission, "reshoot_adopt_submission")
_post("/api/photo-submissions/{sub_no}/adopt", adopt_submission, "alias_adopt_photo_submission")
_post("/api/reshoot/submissions/{sub_no}/close", close_submission, "reshoot_close_submission")
_post("/api/photo-submissions/{sub_no}/close", close_submission, "alias_close_photo_submission")

# 领取号重开与凭号交片
_get("/api/reshoot/claims/{claim_no}", reopen_claim, "reshoot_reopen_claim")
_get("/api/claims/{claim_no}", reopen_claim, "alias_reopen_claim")
_post("/api/reshoot/claims/{claim_no}/deliver", deliver_by_claim, "reshoot_deliver_by_claim")
_post("/api/claims/{claim_no}/deliver", deliver_by_claim, "alias_deliver_by_claim")

# 回执
_get("/api/reshoot/receipts", list_receipts, "reshoot_list_receipts")
_get("/api/receipts", list_receipts, "alias_list_receipts")
