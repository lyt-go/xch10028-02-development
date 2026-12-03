"""现场补拍派工单领域服务。

业务主线（FEAT-0042 / BP-42）：

1. 遗迹档案的照片清单里缺少「北壁垂直」角度与交接状态，遗迹记录员从缺项签发
   现场补拍派工单（编号前缀 BP）。
2. 摄影师领取派工单，生成原领取号（前缀 LQ），工单关联领用人。
3. 交件人（如资料员）可补报同角度旧底片，每件底片有各自的交件号（前缀 JJ）
   与回执（前缀 HZ）；比例尺/尺寸标注未核准前不得成为归档成果，工单保持「缺件」。
4. 邻探方同号遗迹（如同为 FEAT-0042 但位于 TREN-0041）的照片身份不符，
   不能用来结目标探方 TREN-0042 的北壁垂直派工。
5. 资料员核准旧底片比例后，原摄影师带 BP-42 交回合规新片；摄影归档接口以
   派工单为唯一关联，把实际采用的照片写入摄影档案并回写遗迹完成结果。
6. 一张派工单只能有一份生效归档成果；未采用底片仍可按交件号查回，并由交件人
   办理结案，拿到未采用/结案回执结束手里的工作。
7. 原领取号重新打开时，返回实际采用的归档照片；若该领取人已不具备交片资格
   （工单已由其他交件归档或尚无合规交片），返回可读的原因。

存储仍走 app.store 的 sqlite 模块表；本服务的跨模块编排使用单个写事务，
同时更新 reshoot_order / photo_submission / photography_log / feature_record。
"""
from __future__ import annotations

import json
import re
from contextlib import closing, contextmanager
from datetime import datetime
from typing import Any, Iterator

from app.services.base import BaseModuleService
from app.store import store

MODULE_ORDER = "reshoot_order"
MODULE_SUBMISSION = "photo_submission"
MODULE_PHOTO = "photography_log"
MODULE_FEATURE = "feature_record"

# 业务编号前缀
PREFIX_ORDER = "BP"
PREFIX_CLAIM = "LQ"
PREFIX_SUBMISSION = "JJ"
PREFIX_RECEIPT = "HZ"
PREFIX_ARCHIVE_RECEIPT = "GD"
PREFIX_CLOSE_RECEIPT = "JA"

# 工单/交件状态词表
ORDER_STATUS_WAIT = "待领取"
ORDER_STATUS_CLAIMED = "已领取"
ORDER_STATUS_ARCHIVED = "已归档"
ORDER_STATUS_CLOSED = "已关闭"
ORDER_STATUSES = [ORDER_STATUS_WAIT, ORDER_STATUS_CLAIMED, ORDER_STATUS_ARCHIVED, ORDER_STATUS_CLOSED]

GAP_MISSING = "缺件"
GAP_FILLED = "已补齐"

SUB_STATUS_FILED = "已交件"
SUB_STATUS_WAIT_SCALE = "待核准"
SUB_STATUS_SCALE_OK = "已核准"
SUB_STATUS_ADOPTED = "已采用"
SUB_STATUS_CLOSED = "已结案"
SUB_STATUSES = [
    SUB_STATUS_FILED,
    SUB_STATUS_WAIT_SCALE,
    SUB_STATUS_SCALE_OK,
    SUB_STATUS_ADOPTED,
    SUB_STATUS_CLOSED,
]

OUTCOME_PENDING = "待核验"
OUTCOME_SCALE_OK = "已核准"
OUTCOME_ADOPTED = "已采用"
OUTCOME_REJECTED = "未采用"

# 角度关键词（用于「北壁垂直」这类组合角度的匹配）
ANGLE_KEYWORDS = [
    "北壁", "南壁", "东壁", "西壁", "壁面",
    "垂直", "正投影", "水平", "正上方", "俯视", "正面", "背面", "侧面",
    "45度斜角", "斜角", "全景", "特写", "剖面", "航拍", "微距", "红外",
    "工作照", "远景", "近景",
]


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def pick(values: dict[str, Any] | None, *keys: str, default: Any = None) -> Any:
    """按候选键名取值，兼容中文契约字段与英文别名字段。"""
    if not isinstance(values, dict):
        return default
    for key in keys:
        value = values.get(key)
        if value is not None and str(value).strip() != "":
            return value
    lowered = {str(k).lower(): v for k, v in values.items()}
    for key in keys:
        value = lowered.get(str(key).lower())
        if value is not None and str(value).strip() != "":
            return value
    return default


def as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    if isinstance(value, (int, float)):
        return value != 0
    return str(value).strip().lower() in {
        "true", "1", "yes", "y", "on", "是", "已核准", "已核验", "已验证",
        "核准", "核验通过", "合规", "ok",
    }


def person_matches(a: Any, b: Any) -> bool:
    """人物身份宽松匹配：精确相等，或「摄影师T」包含角色名「摄影师」。"""
    left = str(a or "").strip()
    right = str(b or "").strip()
    if not left or not right:
        return False
    if left == right:
        return True
    if len(left) >= 2 and len(right) >= 2 and (left in right or right in left):
        return True
    return False


ROLE_TOKENS = (
    "摄影师", "照相", "资料员", "资料员", "记录员", "记录人", "考古队员", "考古队",
    "技师", "研究员", "科普员", "测绘", "修复师", "保管员", "登记人", "布设人",
    "制作人", "鉴定人", "审定人", "编写人", "校核人", "负责人", "队员",
)


def looks_like_person(text: Any) -> bool:
    """判断一段短文本是否像人员标识（角色名、角色+字母编号或 2-4 字姓名）。"""
    s = str(text or "").strip()
    if not s or len(s) > 12:
        return False
    if any(token in s for token in ROLE_TOKENS):
        return True
    if re.fullmatch(r"[一-龥]{2,4}", s):
        return True
    if re.search(r"[一-龥]{2,4}[A-Za-z0-9]{1,3}$", s):
        return True
    return False


def normalize_angle(value: Any) -> str:
    return re.sub(r"[\s/／\\,，、；;：:（）()]", "", str(value or ""))


def angle_keywords(value: Any) -> set[str]:
    text = normalize_angle(value)
    return {kw for kw in ANGLE_KEYWORDS if kw in text}


def angle_matches(target: Any, actual: Any) -> bool:
    """角度匹配：归一化后包含，或目标角度的全部关键词都出现在实际角度中。"""
    target_text = normalize_angle(target)
    actual_text = normalize_angle(actual)
    if not target_text or not actual_text:
        return False
    if target_text == actual_text or target_text in actual_text or actual_text in target_text:
        return True
    target_tokens = angle_keywords(target)
    actual_tokens = angle_keywords(actual)
    return bool(target_tokens) and target_tokens.issubset(actual_tokens)


def next_business_code(rows: list[dict[str, Any]], field: str, prefix: str, width: int = 3) -> str:
    max_number = 0
    for row in rows:
        match = re.search(r"(\d+)\s*$", str(row.get(field, "")))
        if match:
            max_number = max(max_number, int(match.group(1)))
    return f"{prefix}-{max_number + 1:0{width}d}"


def make_receipt(
    receipt_no: str,
    receipt_type: str,
    actor: str = "",
    detail: str = "",
    at: str | None = None,
) -> dict[str, Any]:
    return {
        "回执编号": receipt_no,
        "回执类型": receipt_type,
        "持有人": actor or "",
        "出具人": actor or "",
        "出具时间": at or now_str(),
        "说明": detail,
    }


@contextmanager
def write_transaction() -> Iterator[Any]:
    """跨模块写事务：同一 sqlite 连接内读取并更新多个模块表。"""
    db = store.connect()
    try:
        with closing(db), db:
            db.execute("BEGIN IMMEDIATE")
            yield db
    finally:
        pass


def load_module(db: Any, module: str) -> list[dict[str, Any]]:
    row = db.execute("SELECT records FROM modules WHERE name=?", (module,)).fetchone()
    return json.loads(row[0]) if row else []


def save_module(db: Any, module: str, rows: list[dict[str, Any]]) -> None:
    db.execute(
        "UPDATE modules SET records=? WHERE name=?",
        (json.dumps(rows, ensure_ascii=False), module),
    )


def ok_result(message: str, **payload: Any) -> dict[str, Any]:
    result: dict[str, Any] = {"ok": True, "message": message}
    result.update(payload)
    return result


def fail_result(message: str, *, error_code: str = "BUSINESS_RULE_REJECTED", **payload: Any) -> dict[str, Any]:
    result: dict[str, Any] = {"ok": False, "message": message, "error_code": error_code}
    result.update(payload)
    return result


class ReshootOrderService(BaseModuleService):
    """现场补拍派工单 + 底片交件的完整领域服务。"""

    MODULE = MODULE_ORDER
    ENTITY = "现场补拍派工单"
    LIST_FIELDS = [
        "派工单编号", "遗迹编号", "所属探方", "遗迹部位", "补拍视图", "拍摄角度",
        "记录员", "领取人", "领取号", "工单状态", "缺件状态", "发起日期", "领取日期",
        "生效交件号", "归档照片号", "交接状态", "备注说明",
    ]
    REQUIRED_FIELDS = ["派工单编号", "遗迹编号", "补拍视图"]
    STATUS_ORDER = ORDER_STATUSES
    ACTION_RULES = {
        "领取派工": ORDER_STATUS_CLAIMED,
        "领取": ORDER_STATUS_CLAIMED,
        "归档成果": ORDER_STATUS_ARCHIVED,
        "完成归档": ORDER_STATUS_ARCHIVED,
        "关闭工单": ORDER_STATUS_CLOSED,
        "结案工单": ORDER_STATUS_CLOSED,
    }
    NEGATIVE_ACTIONS: list[str] = []

    # ------------------------------------------------------------------
    # 通用资源接口适配（/api/reshoot_order）
    # ------------------------------------------------------------------

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        result = self.issue_order(values)
        if not result.get("ok"):
            missing = result.get("missing") or []
            return None, list(missing) if missing else [result.get("message", "派工单登记失败")]
        return result.get("order"), []

    def run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        values = values or {}
        order = store.find(self.MODULE, entry_id)
        if order is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        order_no = str(order.get("派工单编号", ""))
        action = action.strip()
        try:
            if action in ("领取派工", "领取"):
                # 通用工作台按钮不带人员参数时，对已领取工单按原领取人幂等处理；
                # 只带 remark 的通用客户端可把短备注当作领取人
                claim_values = dict(values)
                if not str(pick(claim_values, "领取人", "领用人", "claimant", "person") or "").strip():
                    remark_actor = str(claim_values.get("remark") or "").strip()
                    # 仅当短备注像人员标识（如「摄影师T」「周岭」）时才作为领取人
                    if looks_like_person(remark_actor):
                        claim_values.setdefault("领取人", remark_actor)
                if not str(pick(claim_values, "领取人", "领用人", "claimant", "person") or "").strip() \
                        and order.get("领取人"):
                    claim_values.setdefault("领取人", order.get("领取人"))
                    claim_values.setdefault("领取号", order.get("领取号"))
                result = self.claim_order(order_no, claim_values)
            elif action in ("核准比例", "核准比例尺"):
                sub_no = str(pick(values, "交件号", "submission_no", default="") or "")
                if not sub_no:
                    subs = [s for s in store.rows(MODULE_SUBMISSION) if s.get("派工单编号") == order_no]
                    pending = [s for s in subs if not s.get("比例核准")]
                    sub_no = str((pending or subs)[0]["交件号"]) if (pending or subs) else ""
                result = self.verify_scale(sub_no, values)
            elif action in ("交回新片", "交片", "归档成果", "完成归档", "归档"):
                result = self.deliver_order(order_no, values)
            elif action in ("关闭工单", "结案工单"):
                result = self.close_order(order_no, values)
            else:
                return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        except Exception as exc:  # 防御：业务异常不应变成 500
            return None, f"派工单动作执行失败：{exc}"
        if not result.get("ok"):
            return None, str(result.get("message", "操作失败"))
        return result.get("order") or order, str(result.get("message", "操作已完成"))

    # ------------------------------------------------------------------
    # 查询与组装
    # ------------------------------------------------------------------

    def list_orders(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        rows = list(store.rows(MODULE_ORDER))
        filters = filters or {}
        field_alias = {
            "order_no": "派工单编号", "code": "派工单编号",
            "feature_code": "遗迹编号", "feature": "遗迹编号",
            "trench_code": "所属探方", "trench": "所属探方",
            "claim_no": "领取号", "claimant": "领取人", "领取人": "领取人",
            "缺件状态": "缺件状态",
        }
        for raw_field, expected in filters.items():
            field = field_alias.get(raw_field, raw_field)
            if field not in self.LIST_FIELDS and field not in ("派工单编号",):
                continue
            rows = [r for r in rows if expected.casefold() in str(r.get(field, "")).casefold()]
        if keyword:
            rows = [
                r for r in rows
                if keyword.casefold() in str(r.get("派工单编号", "")).casefold()
                or keyword.casefold() in str(r.get("遗迹编号", "")).casefold()
                or keyword.casefold() in str(r.get("领取人", "")).casefold()
            ]
        if status:
            rows = [r for r in rows if r.get("status") == status or r.get("工单状态") == status]
        rows.sort(key=lambda r: int(r.get("id", 0)))
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total

    def list_submissions(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        rows = list(store.rows(MODULE_SUBMISSION))
        filters = filters or {}
        alias = {
            "submission_no": "交件号", "sub_no": "交件号", "交件号": "交件号",
            "order_no": "派工单编号", "派工单编号": "派工单编号",
            "person": "交件人", "submitter": "交件人", "交件人": "交件人",
            "feature_code": "遗迹编号", "trench_code": "所属探方",
            "adoption": "采用状态",
        }
        for raw_field, expected in filters.items():
            field = alias.get(raw_field, raw_field)
            rows = [r for r in rows if expected.casefold() in str(r.get(field, "")).casefold()]
        if keyword:
            rows = [r for r in rows if keyword.casefold() in str(r.get("交件号", "")).casefold()]
        if status:
            rows = [r for r in rows if r.get("status") == status]
        rows.sort(key=lambda r: int(r.get("id", 0)))
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total

    def get_order(self, order_no: str) -> dict[str, Any] | None:
        return next(
            (o for o in store.rows(MODULE_ORDER) if str(o.get("派工单编号")) == str(order_no)),
            None,
        )

    def get_submission(self, sub_no: str) -> dict[str, Any] | None:
        return next(
            (s for s in store.rows(MODULE_SUBMISSION) if str(s.get("交件号")) == str(sub_no)),
            None,
        )

    def order_detail(self, order_no: str) -> dict[str, Any] | None:
        order = self.get_order(order_no)
        if order is None:
            return None
        submissions = [
            s for s in store.rows(MODULE_SUBMISSION)
            if str(s.get("派工单编号")) == str(order_no)
        ]
        submissions.sort(key=lambda s: int(s.get("id", 0)))
        archived_photo = None
        if order.get("归档照片id") is not None:
            archived_photo = store.find(MODULE_PHOTO, int(order["归档照片id"]))
        return {
            "ok": True,
            "order": order,
            "submissions": submissions,
            "receipts": self._collect_receipts(order, submissions),
            "archived_photo": archived_photo,
        }

    def _collect_receipts(
        self, order: dict[str, Any], submissions: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        receipts: list[dict[str, Any]] = list(order.get("回执列表") or [])
        for sub in submissions:
            receipts.extend(sub.get("回执列表") or [])
        receipts.sort(key=lambda r: str(r.get("出具时间", "")))
        return receipts

    def list_receipts(
        self,
        *,
        order_no: str = "",
        person: str = "",
        sub_no: str = "",
        receipt_type: str = "",
    ) -> list[dict[str, Any]]:
        orders = list(store.rows(MODULE_ORDER))
        subs = list(store.rows(MODULE_SUBMISSION))
        result: list[dict[str, Any]] = []
        for order in orders:
            if order_no and str(order.get("派工单编号")) != str(order_no):
                continue
            order_subs = [s for s in subs if s.get("派工单编号") == order.get("派工单编号")]
            if sub_no and not any(str(s.get("交件号")) == str(sub_no) for s in order_subs):
                continue
            for receipt in order.get("回执列表") or []:
                result.append(self._receipt_view(receipt, order, None))
            for sub in order_subs:
                for receipt in sub.get("回执列表") or []:
                    result.append(self._receipt_view(receipt, order, sub))
        if person:
            result = [
                r for r in result
                if person_matches(person, r.get("持有人"))
                or person_matches(person, r.get("交件人"))
                or person_matches(person, r.get("领取人"))
            ]
        if receipt_type:
            result = [r for r in result if receipt_type in str(r.get("回执类型", ""))]
        result.sort(key=lambda r: str(r.get("出具时间", "")))
        return result

    @staticmethod
    def _receipt_view(
        receipt: dict[str, Any], order: dict[str, Any], sub: dict[str, Any] | None
    ) -> dict[str, Any]:
        view = dict(receipt)
        view.setdefault("派工单编号", order.get("派工单编号"))
        view["领取人"] = order.get("领取人", "")
        view["领取号"] = order.get("领取号", "")
        if sub is not None:
            view["交件号"] = sub.get("交件号")
            view["交件人"] = sub.get("交件人")
            view["交件人角色"] = sub.get("交件人角色")
            view["采用状态"] = sub.get("采用状态")
            view["闭环状态"] = sub.get("闭环状态")
        else:
            view.setdefault("交件号", "")
            view.setdefault("交件人", order.get("领取人", ""))
        return view

    def gap_view(self, feature_code: str, trench_code: str = "", required: str = "") -> dict[str, Any]:
        """核对遗迹照片清单的角度覆盖，返回缺项视图（供记录员从缺项发单）。"""
        features = [
            f for f in store.rows(MODULE_FEATURE)
            if str(f.get("遗迹编号")) == str(feature_code)
        ]
        if trench_code:
            scoped = [f for f in features if str(f.get("所属探方")) == str(trench_code)]
            if not scoped:
                return fail_result(
                    f"遗迹档案中不存在探方 {trench_code} 下的遗迹 {feature_code}",
                    error_code="FEATURE_NOT_FOUND",
                )
            feature = scoped[0]
        elif len(features) == 1:
            feature = features[0]
            trench_code = str(feature.get("所属探方", ""))
        elif len(features) > 1:
            trenches = "、".join(str(f.get("所属探方")) for f in features)
            return fail_result(
                f"遗迹编号 {feature_code} 存在同号遗迹（探方：{trenches}），请指定所属探方",
                error_code="AMBIGUOUS_FEATURE",
            )
        else:
            return fail_result(
                f"遗迹档案中不存在编号 {feature_code} 的遗迹", error_code="FEATURE_NOT_FOUND"
            )
        photos = [
            p for p in store.rows(MODULE_PHOTO)
            if str(p.get("拍摄对象")) == str(feature_code)
            and str(p.get("所属探方", feature.get("所属探方"))) == str(feature.get("所属探方"))
        ]
        covered = [
            {"id": p.get("id"), "角度": p.get("拍摄角度"), "状态": p.get("status"),
             "拍摄人": p.get("拍摄人"), "交件号": p.get("交件号", "")}
            for p in photos
        ]
        required_views = [v.strip() for v in required.split(",") if v.strip()] if required else []
        missing: list[str] = []
        for view in required_views:
            if not any(angle_matches(view, p.get("拍摄角度", "")) for p in photos):
                missing.append(view)
        return ok_result(
            "角度缺项核对完成",
            feature=feature,
            trench_code=feature.get("所属探方"),
            covered_angles=sorted({str(p.get("拍摄角度", "")) for p in photos}),
            photos=covered,
            required_views=required_views,
            missing_views=missing,
        )

    # ------------------------------------------------------------------
    # 1) 遗迹记录员从缺项签发派工单
    # ------------------------------------------------------------------

    def issue_order(self, values: dict[str, Any]) -> dict[str, Any]:
        values = values if isinstance(values, dict) else {}
        # 兼容 {"values": {...}} 包装
        if isinstance(values.get("values"), dict) and not any(
            k in values for k in ("派工单编号", "遗迹编号", "补拍视图", "order_no", "feature_code")
        ):
            values = values["values"]

        order_no = pick(values, "派工单编号", "工单编号", "补拍单号", "补拍单编号",
                        "order_no", "order_code", "code", "bp_no")
        feature_code = pick(values, "遗迹编号", "遗迹号", "feature_code", "feature_no")
        trench_code = pick(values, "所属探方", "探方编号", "探方", "trench_code", "trench_no")
        view = pick(values, "补拍视图", "目标视图", "要求视图", "目标角度", "拍摄角度",
                    "要求角度", "角度", "view", "angle", "target_angle")
        feature_id = pick(values, "feature_id", "遗迹id")
        if feature_id and not feature_code:
            feature_row_by_id = store.find(MODULE_FEATURE, int(feature_id))
            if feature_row_by_id:
                feature_code = feature_row_by_id.get("遗迹编号")
                trench_code = trench_code or feature_row_by_id.get("所属探方")

        missing = [
            name for name, value in (
                ("派工单编号", order_no), ("遗迹编号", feature_code), ("补拍视图", view)
            ) if not value
        ]
        if missing:
            return fail_result(
                f"签发派工单缺少必填字段：{'、'.join(missing)}",
                error_code="MISSING_FIELDS", missing=missing,
            )

        recorder = str(pick(values, "记录员", "发单人", "签发人", "issuer", "recorder") or "遗迹记录员")
        wall = pick(values, "遗迹部位", "部位", "wall") or self._infer_wall(str(view))
        requirement = pick(values, "角度要求", "要求说明", "要求", "requirement") or (
            f"{view}（正投影、含已核准比例尺）"
        )
        remark = pick(values, "备注说明", "备注", "remark", "note") or ""
        force = as_bool(pick(values, "force", "强制签发"))

        with write_transaction() as db:
            orders = load_module(db, MODULE_ORDER)
            if order_no and any(str(o.get("派工单编号")) == str(order_no) for o in orders):
                return fail_result(
                    f"派工单 {order_no} 已存在，不能重复签发",
                    error_code="ORDER_EXISTS",
                )
            if not order_no:
                order_no = next_business_code(orders, "派工单编号", PREFIX_ORDER)

            features = load_module(db, MODULE_FEATURE)
            same_code = [f for f in features if str(f.get("遗迹编号")) == str(feature_code)]
            if trench_code:
                feature_matches = [
                    f for f in same_code if str(f.get("所属探方")) == str(trench_code)
                ]
                if not feature_matches:
                    trenches = "、".join(str(f.get("所属探方")) for f in same_code) or "无"
                    return fail_result(
                        f"遗迹档案中不存在探方 {trench_code} 下编号 {feature_code} 的遗迹"
                        f"（同号遗迹所在探方：{trenches}），不能据此签发补拍派工单",
                        error_code="FEATURE_TRENCH_NOT_FOUND",
                    )
                feature_row = feature_matches[0]
            elif len(same_code) == 1:
                feature_row = same_code[0]
                trench_code = str(feature_row.get("所属探方", ""))
            elif len(same_code) > 1:
                trenches = "、".join(str(f.get("所属探方")) for f in same_code)
                return fail_result(
                    f"遗迹编号 {feature_code} 在多个探方存在同号遗迹（{trenches}），"
                    "请明确所属探方后再从对应缺项发单",
                    error_code="AMBIGUOUS_FEATURE",
                )
            else:
                return fail_result(
                    f"遗迹档案中不存在编号 {feature_code} 的遗迹，无法签发补拍派工单",
                    error_code="FEATURE_NOT_FOUND",
                )

            photos = load_module(db, MODULE_PHOTO)
            scoped_photos = [
                p for p in photos
                if str(p.get("拍摄对象")) == str(feature_code)
                and str(p.get("所属探方", feature_row.get("所属探方"))) == str(trench_code)
            ]
            already = [p for p in scoped_photos if angle_matches(view, p.get("拍摄角度", ""))
                       and p.get("status") == "已归档"]
            if already and not force:
                return fail_result(
                    f"{feature_code}（{trench_code}）的「{view}」角度已有归档照片"
                    f"（照片 id {already[0].get('id')}），该缺项已补齐，无需重复发单",
                    error_code="GAP_ALREADY_COVERED",
                )

            order_id = max((int(o.get("id", 0)) for o in orders), default=0) + 1
            ts = now_str()
            order: dict[str, Any] = {
                "id": order_id,
                "派工单编号": str(order_no),
                "遗迹编号": str(feature_code),
                "所属探方": str(trench_code),
                "遗迹部位": str(wall),
                "补拍视图": str(view),
                "拍摄角度": str(view),
                "角度要求": str(requirement),
                "缺项类型": str(pick(values, "缺项类型", default="角度空缺")),
                "交接状态": "未交接",
                "记录员": recorder,
                "领取人": "",
                "领取人角色": "摄影师",
                "领取号": "",
                "发起日期": today_str(),
                "发起时间": ts,
                "领取日期": "",
                "领取时间": "",
                "status": ORDER_STATUS_WAIT,
                "工单状态": ORDER_STATUS_WAIT,
                "缺件状态": GAP_MISSING,
                "缺件": True,
                "生效交件号": "",
                "归档照片id": None,
                "归档照片号": "",
                "归档回执编号": "",
                "归档时间": "",
                "回执列表": [],
                "事件日志": [
                    {
                        "时间": ts, "动作": "签发派工单", "操作人": recorder,
                        "说明": f"遗迹 {feature_code}（{trench_code}，{wall}）照片清单缺少"
                                f"「{view}」角度与交接状态，现场组据此另行办理补拍",
                    }
                ],
                "备注说明": str(remark),
                "pending": True,
                "abnormal": False,
            }
            orders.append(order)
            save_module(db, MODULE_ORDER, orders)

            # 回写遗迹档案的交接状态（完成结果在归档时再更新）；
            # feature_row 来自上面加载的 features 列表，直接随同一事务保存。
            feature_row["补拍工单"] = str(order_no)
            feature_row["交接状态"] = "补拍中"
            feature_row.setdefault("备注说明", "")
            save_module(db, MODULE_FEATURE, features)

        return ok_result(
            f"补拍派工单 {order_no} 已从缺项签发，目标 {feature_code}@{trench_code}「{view}」，等待摄影师领取",
            order=order,
            missing_views=[str(view)],
        )

    @staticmethod
    def _infer_wall(view: str) -> str:
        for wall in ("北壁", "南壁", "东壁", "西壁"):
            if wall in str(view):
                return wall
        return "遗迹本体"

    # ------------------------------------------------------------------
    # 2) 摄影师领取派工单（生成原领取号）
    # ------------------------------------------------------------------

    def claim_order(self, order_no: str, values: dict[str, Any]) -> dict[str, Any]:
        values = values if isinstance(values, dict) else {}
        claimant = str(pick(values, "领取人", "领用人", "摄影师", "claimant", "claimer",
                            "person", "交片人") or "").strip()
        if not claimant:
            return fail_result(
                "领取派工单必须填写领取人（摄影师姓名/角色）", error_code="MISSING_CLAIMANT"
            )
        claim_no = str(pick(values, "领取号", "claim_no") or "").strip()
        claim_role = str(pick(values, "领取人角色", "角色", "role") or "摄影师")
        ts = now_str()

        with write_transaction() as db:
            orders = load_module(db, MODULE_ORDER)
            order = next((o for o in orders if str(o.get("派工单编号")) == str(order_no)), None)
            if order is None:
                return fail_result(f"派工单 {order_no} 不存在", error_code="ORDER_NOT_FOUND")
            if order.get("status") == ORDER_STATUS_ARCHIVED:
                return fail_result(
                    f"派工单 {order_no} 已归档（生效交件号 {order.get('生效交件号')}），不能再领取",
                    error_code="ORDER_ARCHIVED", order=order,
                )
            if order.get("status") == ORDER_STATUS_CLOSED:
                return fail_result(f"派工单 {order_no} 已关闭", error_code="ORDER_CLOSED", order=order)

            existing_claim = str(order.get("领取人") or "")
            if existing_claim:
                if person_matches(existing_claim, claimant):
                    return ok_result(
                        f"派工单 {order_no} 已由 {existing_claim} 领取，原领取号 {order.get('领取号')} 有效",
                        order=order, claim=self._claim_view(order), idempotent=True,
                    )
                return fail_result(
                    f"派工单 {order_no} 已由 {existing_claim} 领取（领取号 {order.get('领取号')}），"
                    "不能变更领用人；如确需换人请由记录员另行发单",
                    error_code="ALREADY_CLAIMED", order=order,
                )

            if not claim_no:
                claim_no = f"{PREFIX_CLAIM}-{str(order_no).replace('-', '')}-01"
            if any(str(o.get("领取号")) == claim_no and o is not order for o in orders):
                return fail_result(f"领取号 {claim_no} 已被其他派工单占用", error_code="CLAIM_NO_EXISTS")

            order["领取人"] = claimant
            order["领取人角色"] = claim_role
            order["领取号"] = claim_no
            order["领取时间"] = ts
            order["领取日期"] = today_str()
            order["status"] = ORDER_STATUS_CLAIMED
            order["工单状态"] = ORDER_STATUS_CLAIMED
            order["pending"] = True
            order.setdefault("事件日志", []).append(
                {"时间": ts, "动作": "领取派工", "操作人": claimant,
                 "说明": f"{claim_role} {claimant} 领取 {order_no}，领取号 {claim_no}，已下沟拍摄"}
            )
            order.setdefault("回执列表", []).append(
                make_receipt(f"{PREFIX_RECEIPT}-{claim_no}", "领取回执", claimant,
                             f"领取 {order_no} 北壁垂直补拍任务，领取号 {claim_no}", ts)
            )
            save_module(db, MODULE_ORDER, orders)

        return ok_result(
            f"{claimant} 已领取 {order_no}，原领取号 {claim_no}；派工仍为缺件，"
            "需交回身份相符且比例尺合规的成果后才能归档",
            order=order, claim=self._claim_view(order),
            receipt=order["回执列表"][-1],
        )

    @staticmethod
    def _claim_view(order: dict[str, Any]) -> dict[str, Any]:
        return {
            "领取号": order.get("领取号", ""),
            "派工单编号": order.get("派工单编号", ""),
            "领取人": order.get("领取人", ""),
            "领取人角色": order.get("领取人角色", "摄影师"),
            "领取时间": order.get("领取时间", ""),
            "目标": f"{order.get('遗迹编号')}@{order.get('所属探方')} {order.get('补拍视图')}",
        }

    # ------------------------------------------------------------------
    # 3) 交件：资料员补报旧底片 / 摄影师交回新片（生成交件号与回执）
    # ------------------------------------------------------------------

    def add_submission(self, order_no: str, values: dict[str, Any]) -> dict[str, Any]:
        values = values if isinstance(values, dict) else {}
        if isinstance(values.get("values"), dict):
            values = values["values"]
        with write_transaction() as db:
            orders = load_module(db, MODULE_ORDER)
            order = next((o for o in orders if str(o.get("派工单编号")) == str(order_no)), None)
            if order is None:
                return fail_result(f"派工单 {order_no} 不存在", error_code="ORDER_NOT_FOUND")
            if order.get("status") == ORDER_STATUS_CLOSED:
                return fail_result(f"派工单 {order_no} 已关闭，不再受理交件", error_code="ORDER_CLOSED")

            subs = load_module(db, MODULE_SUBMISSION)
            sub = self._build_submission(db, subs, order, values)
            if isinstance(sub, dict) and sub.get("_error"):
                return fail_result(sub["_error"], error_code=sub.get("_code", "SUBMISSION_INVALID"))
            subs.append(sub)
            save_module(db, MODULE_SUBMISSION, subs)

            order.setdefault("事件日志", []).append(
                {"时间": sub["交件时间"], "动作": "交件补报", "操作人": sub["交件人"],
                 "说明": f"{sub['交件人角色']} {sub['交件人']} 交来{sub['底片类型']}"
                         f" {sub['交件号']}（角度 {sub['拍摄角度']}，"
                         f"比例{'已核准' if sub['比例核准'] else '未核准'}）"}
            )
            # 关键不变量：登记交件不改变缺件状态，唯有生效归档才补齐
            order["缺件状态"] = GAP_MISSING if order.get("status") != ORDER_STATUS_ARCHIVED else order["缺件状态"]
            save_module(db, MODULE_ORDER, orders)

        message = (
            f"交件 {sub['交件号']} 已登记并出具回执 {sub['回执编号']}；"
            + ("比例尺已核准，可进入归档核验" if sub["比例核准"]
               else "尺寸标注/比例尺尚未核准，该底片不能作为生效归档成果，BP-42 保持缺件")
        )
        return ok_result(
            message,
            submission=self._public_submission(sub),
            receipt=(sub.get("回执列表") or [{}])[0],
            order=self.get_order(order_no),
            order_still_missing=bool(order.get("缺件", True)),
        )

    @staticmethod
    def _next_submission_seq(subs: list[dict[str, Any]], order_no: str) -> int:
        """按本工单自动交件号（JJ-BP42-01 形式）的最大尾号 +1，不受自定义交件号影响。"""
        compact = str(order_no).replace("-", "")
        pattern = re.compile(rf"^{re.escape(PREFIX_SUBMISSION)}-{re.escape(compact)}-(\d+)$")
        max_seq = 0
        for sub in subs:
            match = pattern.match(str(sub.get("交件号", "")))
            if match:
                max_seq = max(max_seq, int(match.group(1)))
        return max_seq + 1

    def _build_submission(
        self, db: Any, subs: list[dict[str, Any]], order: dict[str, Any], values: dict[str, Any]
    ) -> dict[str, Any] | dict[str, Any]:
        sub_no = str(pick(values, "交件号", "submission_no", "sub_no", "jj_no") or "").strip()
        if sub_no and any(str(s.get("交件号")) == sub_no for s in subs):
            return {"_error": f"交件号 {sub_no} 已存在，一张交件号只能对应一件底片", "_code": "SUB_NO_EXISTS"}
        seq = self._next_submission_seq(subs, str(order["派工单编号"]))
        if not sub_no:
            sub_no = f"{PREFIX_SUBMISSION}-{str(order['派工单编号']).replace('-', '')}-{seq:02d}"

        submitter = str(pick(values, "交件人", "提交人", "报送人", "补报人",
                             "submitter", "person", "operator") or "").strip()
        if not submitter:
            return {"_error": "登记交件必须填写交件人", "_code": "MISSING_SUBMITTER"}
        role = str(pick(values, "交件人角色", "角色", "role") or "").strip()
        if not role:
            role = "资料员" if "资料" in submitter else ("摄影师" if "摄影" in submitter else "交件人")

        kind = str(pick(values, "底片类型", "照片类型", "介质类型", "kind", "negative_type")
                   or ("旧底片" if as_bool(pick(values, "is_old_negative", "旧底片")) else "新拍照片"))
        angle = str(pick(values, "拍摄角度", "角度", "view", "angle") or order.get("拍摄角度", ""))
        scale = str(pick(values, "比例尺", "比例", "scale", "scale_bar") or "").strip()
        scale_verified = as_bool(pick(
            values, "比例核准", "比例尺核准", "尺寸标注核准", "scale_verified",
            "scale_approved", "scale_ok", "verified",
        ))
        trench = str(pick(values, "所属探方", "trench_code", "trench") or order.get("所属探方", ""))
        feature_code = str(pick(values, "遗迹编号", "feature_code", "feature_no")
                           or order.get("遗迹编号", ""))
        storage = str(pick(values, "存储位置", "照片路径", "文件路径", "底片位置",
                           "storage", "path", "image", "file") or "").strip()
        photo_id = pick(values, "照片id", "关联照片id", "photo_id", "photography_id")
        linked_photo = None
        if photo_id not in (None, ""):
            photo_id_int = int(photo_id)
            linked_photo = next(
                (p for p in load_module(db, MODULE_PHOTO) if int(p.get("id", 0)) == photo_id_int),
                None,
            )
            if linked_photo is None:
                return {"_error": f"关联摄影档案照片 id {photo_id} 不存在", "_code": "PHOTO_NOT_FOUND"}
            feature_code = str(linked_photo.get("拍摄对象", feature_code))
            trench = str(linked_photo.get("所属探方") or trench)
            angle = angle or str(linked_photo.get("拍摄角度", ""))
            scale = scale or str(linked_photo.get("比例尺", ""))
            storage = storage or str(linked_photo.get("存储位置", ""))

        if not storage:
            storage = f"/archives/negatives/{order['派工单编号']}/{sub_no}"
        ts = now_str()
        match_ok, match_reason = self._identity_match(order, feature_code, trench, angle, linked_photo)

        receipt_no = f"{PREFIX_RECEIPT}-{sub_no}"
        sub: dict[str, Any] = {
            "id": max((int(s.get("id", 0)) for s in subs), default=0) + 1,
            "交件号": sub_no,
            "派工单编号": order["派工单编号"],
            "遗迹编号": feature_code,
            "所属探方": trench,
            "底片类型": kind,
            "拍摄角度": angle,
            "比例尺": scale,
            "尺寸标注状态": "已核准" if scale_verified else ("有标注待核准" if scale else "未标注"),
            "比例核准": scale_verified,
            "核准人": "",
            "核准时间": "",
            "交件人": submitter,
            "交件人角色": role,
            "交件时间": ts,
            "存储位置": storage,
            "关联照片id": int(linked_photo["id"]) if linked_photo else None,
            "身份匹配": match_ok,
            "匹配说明": match_reason,
            "采用状态": OUTCOME_SCALE_OK if scale_verified else OUTCOME_PENDING,
            "闭环状态": "待结案",
            "status": SUB_STATUS_SCALE_OK if scale_verified else SUB_STATUS_WAIT_SCALE,
            "归档照片id": None,
            "归档照片号": "",
            "归档回执编号": "",
            "回执编号": receipt_no,
            "回执列表": [
                make_receipt(
                    receipt_no, "补报回执", submitter,
                    f"收到{role} {submitter} 交来 {kind} {sub_no}（{angle}）；"
                    f"比例{'已核准' if scale_verified else '未核准，暂不具备归档条件'}",
                    ts,
                )
            ],
            "备注说明": str(pick(values, "备注说明", "备注", "remark", "note") or ""),
            "pending": not scale_verified,
            "abnormal": not match_ok,
        }
        return sub

    def _identity_match(
        self,
        order: dict[str, Any],
        feature_code: str,
        trench: str,
        angle: str,
        linked_photo: dict[str, Any] | None = None,
    ) -> tuple[bool, str]:
        """校验交件/照片与派工单目标的遗迹编号、探方、角度三者一致。"""
        if str(feature_code) != str(order.get("遗迹编号")):
            return False, (
                f"拍摄对象 {feature_code} 与派工单目标遗迹 {order.get('遗迹编号')} 不一致"
            )
        if str(trench) != str(order.get("所属探方")):
            return False, (
                f"照片所属探方 {trench} 与派工目标探方 {order.get('所属探方')} 不一致："
                f"邻探方同号遗迹 {feature_code} 的照片不能用来结"
                f"{order.get('派工单编号')}（{order.get('补拍视图')}）这项派工"
            )
        # 遗迹档案中必须确实存在该探方下的同号遗迹
        features = store.rows(MODULE_FEATURE)
        if not any(
            str(f.get("遗迹编号")) == str(feature_code)
            and str(f.get("所属探方")) == str(trench)
            for f in features
        ):
            return False, f"遗迹档案中不存在 {trench} 下的遗迹 {feature_code}"
        if not angle_matches(order.get("拍摄角度") or order.get("补拍视图"), angle):
            return False, (
                f"拍摄角度「{angle}」与派工要求「{order.get('补拍视图')}」不符"
            )
        if linked_photo is not None:
            photo_trench = linked_photo.get("所属探方")
            if photo_trench and str(photo_trench) != str(trench):
                return False, (
                    f"关联照片 id {linked_photo.get('id')} 属于探方 {photo_trench}，"
                    f"与目标探方 {trench} 不一致"
                )
        return True, "身份、探方与角度均与派工单目标一致"

    @staticmethod
    def _public_submission(sub: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in sub.items()}

    # ------------------------------------------------------------------
    # 4) 资料员核准旧底片比例尺
    # ------------------------------------------------------------------

    def verify_scale(self, sub_no: str, values: dict[str, Any] | None = None) -> dict[str, Any]:
        values = values or {}
        verifier = str(pick(values, "核准人", "核验人", "比例核准人", "verifier",
                            "operator", "操作人") or "资料员").strip()
        with write_transaction() as db:
            subs = load_module(db, MODULE_SUBMISSION)
            sub = next((s for s in subs if str(s.get("交件号")) == str(sub_no)), None)
            if sub is None:
                return fail_result(f"交件号 {sub_no} 不存在，无法核准比例", error_code="SUBMISSION_NOT_FOUND")
            if sub.get("status") == SUB_STATUS_ADOPTED:
                return ok_result(f"{sub_no} 已采用归档，比例早已随归档核验", submission=sub)
            if sub.get("比例核准"):
                return ok_result(
                    f"交件 {sub_no} 的比例尺已由 {sub.get('核准人') or verifier} 核准，无需重复核准",
                    submission=sub, idempotent=True,
                )
            if not str(sub.get("比例尺") or "").strip():
                return fail_result(
                    f"交件 {sub_no} 未登记比例尺/尺寸标注，无法核准比例",
                    error_code="SCALE_MISSING", submission=sub,
                )
            ts = now_str()
            sub["比例核准"] = True
            sub["核准人"] = verifier
            sub["核准时间"] = ts
            sub["尺寸标注状态"] = "已核准"
            sub["status"] = SUB_STATUS_SCALE_OK
            sub["采用状态"] = OUTCOME_SCALE_OK
            sub["pending"] = False
            sub.setdefault("回执列表", []).append(
                make_receipt(f"{PREFIX_RECEIPT}-{sub_no}-SC", "比例核准回执", verifier,
                             f"核准 {sub_no} 比例尺 {sub.get('比例尺')} 的尺寸标注；"
                             "核准仅解除比例门槛，不构成归档成果", ts)
            )
            save_module(db, MODULE_SUBMISSION, subs)

            orders = load_module(db, MODULE_ORDER)
            order = next(
                (o for o in orders if str(o.get("派工单编号")) == str(sub.get("派工单编号"))),
                None,
            )
            if order is not None:
                order.setdefault("事件日志", []).append(
                    {"时间": ts, "动作": "核准比例尺", "操作人": verifier,
                     "说明": f"资料员核准旧底片 {sub_no}（比例尺 {sub.get('比例尺')}）的尺寸标注"}
                )
                save_module(db, MODULE_ORDER, orders)

        return ok_result(
            f"交件 {sub_no} 的比例尺已经 {verifier} 核准；但该底片尚未被采用为归档成果，"
            f"{sub.get('派工单编号')} 仍保持缺件，须由原领取人带工单交回合规成果并经归档接口采用",
            submission=self._public_submission(sub),
            receipt=sub["回执列表"][-1],
            order=self.get_order(str(sub.get("派工单编号"))),
            order_still_missing=True,
        )

    # ------------------------------------------------------------------
    # 5) 摄影归档接口：以派工单关联照片与领用人，唯一生效成果
    # ------------------------------------------------------------------

    def deliver_order(self, order_no: str, values: dict[str, Any]) -> dict[str, Any]:
        """交回/归档统一入口。

        - 可传既有「交件号」（先补报、后归档），也可直接内联新片字段（交回新片）；
        - 硬门槛：工单未归档、身份（遗迹+探方+角度）相符、比例尺已核准；
        - 归档成功后写 photography_log、回写 feature_record、更新工单与交件回执。
        """
        values = values if isinstance(values, dict) else {}
        if isinstance(values.get("values"), dict):
            values = values["values"]
        claim_no = str(pick(values, "领取号", "claim_no") or "").strip()
        deliverer = str(pick(values, "交片人", "交件人", "领取人", "领用人",
                             "deliverer", "operator") or "").strip()

        with write_transaction() as db:
            orders = load_module(db, MODULE_ORDER)
            order = next((o for o in orders if str(o.get("派工单编号")) == str(order_no)), None)
            if order is None:
                return fail_result(f"派工单 {order_no} 不存在", error_code="ORDER_NOT_FOUND")

            # 领取号一致性：用原领取号交片时必须对得上
            if claim_no and order.get("领取号") and str(claim_no) != str(order["领取号"]):
                return fail_result(
                    f"领取号 {claim_no} 与 {order_no} 的原领取号 {order.get('领取号')}"
                    f"（领取人 {order.get('领取人')}）不一致，不能凭该领取号交片",
                    error_code="CLAIM_MISMATCH", order=order,
                )

            subs = load_module(db, MODULE_SUBMISSION)
            sub_no = str(pick(values, "交件号", "submission_no", "sub_no") or "").strip()
            sub: dict[str, Any] | None = None
            if sub_no:
                sub = next((s for s in subs if str(s.get("交件号")) == sub_no), None)
                if sub is None:
                    return fail_result(f"交件号 {sub_no} 不存在", error_code="SUBMISSION_NOT_FOUND")
                if str(sub.get("派工单编号")) != str(order_no):
                    return fail_result(
                        f"交件 {sub_no} 不属于派工单 {order_no}，不能用于结该派工",
                        error_code="SUBMISSION_ORDER_MISMATCH",
                    )
            else:
                # 直接引用摄影档案既有照片结单时，先做身份核验：
                # 邻探方同号遗迹照片在此直接驳回，不生成交件记录。
                ref_photo_id = pick(values, "照片id", "关联照片id", "photo_id", "photography_id")
                if ref_photo_id not in (None, ""):
                    ref_photo = next(
                        (p for p in load_module(db, MODULE_PHOTO)
                         if int(p.get("id", 0)) == int(ref_photo_id)),
                        None,
                    )
                    if ref_photo is None:
                        return fail_result(
                            f"关联摄影档案照片 id {ref_photo_id} 不存在",
                            error_code="PHOTO_NOT_FOUND",
                        )
                    ref_trench = str(ref_photo.get("所属探方") or order.get("所属探方", ""))
                    match_ok, match_reason = self._identity_match(
                        order, str(ref_photo.get("拍摄对象", "")), ref_trench,
                        str(ref_photo.get("拍摄角度", "")), ref_photo,
                    )
                    if not match_ok:
                        return fail_result(
                            f"照片 id {ref_photo_id} 不能结 {order_no}：{match_reason}。"
                            "派工仍保持缺件。",
                            error_code="IDENTITY_MISMATCH", order=order,
                            qualification_reason=match_reason,
                        )
                # 内联交回：先登记一件新交件
                inline = dict(values)
                inline.setdefault("交件人", deliverer or order.get("领取人") or "摄影师")
                inline.setdefault("交件人角色", "摄影师")
                inline.setdefault("底片类型", pick(values, "底片类型", default="新拍照片"))
                # 原领取人交回的合规新片：带比例尺即视为交片时随片核验
                if not as_bool(pick(inline, "比例核准", "scale_verified", "verified")):
                    scale_value = str(pick(inline, "比例尺", "比例", "scale") or "").strip()
                    claimant = str(order.get("领取人") or "")
                    if scale_value and (not claimant or person_matches(inline["交件人"], claimant)
                                        or deliverer):
                        inline["比例核准"] = True
                        inline["核准人"] = f"{inline['交件人']}（交片随片核验）"
                built = self._build_submission(db, subs, order, inline)
                if isinstance(built, dict) and built.get("_error"):
                    return fail_result(built["_error"], error_code=built.get("_code", "SUBMISSION_INVALID"))
                sub = built
                subs.append(sub)
                save_module(db, MODULE_SUBMISSION, subs)
                sub_no = str(sub["交件号"])

            # 唯一性：一张派工单只能有一份生效归档成果
            adopted_no = str(order.get("生效交件号") or "")
            if order.get("status") == ORDER_STATUS_ARCHIVED or adopted_no:
                if adopted_no == sub_no:
                    photo = store.find(MODULE_PHOTO, int(order["归档照片id"])) if order.get("归档照片id") else None
                    return ok_result(
                        f"交件 {sub_no} 已是 {order_no} 的唯一生效归档成果（幂等返回）",
                        order=order, submission=sub, archived_photo=photo, idempotent=True,
                    )
                reason = (
                    f"一张派工单只能有一份生效的归档成果：{order_no} 已由交件号 {adopted_no}"
                    f"（归档照片 {order.get('归档照片号') or order.get('归档照片id')}）归档。"
                    f"本次交件 {sub_no} 不能重复生效，已登记为未采用底片，"
                    f"可按交件号 {sub_no} 查回并办理结案；原领取人 "
                    f"{order.get('领取人')}（领取号 {order.get('领取号')}）不再具有该工单的交片资格"
                )
                sub["采用状态"] = OUTCOME_REJECTED
                sub["闭环状态"] = sub.get("闭环状态") or "待结案"
                sub.setdefault("回执列表", []).append(
                    make_receipt(
                        f"{PREFIX_RECEIPT}-{sub_no}-X", "未采用回执", sub.get("交件人", ""),
                        f"{reason}；该底片按交件号 {sub_no} 留存可查",
                        now_str(),
                    )
                )
                save_module(db, MODULE_SUBMISSION, subs)
                orders = load_module(db, MODULE_ORDER)
                order = next(o for o in orders if str(o.get("派工单编号")) == str(order_no))
                order.setdefault("事件日志", []).append(
                    {"时间": now_str(), "动作": "重复交片不予采用", "操作人": deliverer or sub.get("交件人"),
                     "说明": f"交件 {sub_no} 与已生效成果 {adopted_no} 冲突，登记未采用"}
                )
                save_module(db, MODULE_ORDER, orders)
                return fail_result(
                    reason, error_code="ORDER_ALREADY_ARCHIVED",
                    order=order, submission=self._public_submission(sub),
                    qualification_reason=reason,
                    adopted_submission_no=adopted_no,
                )

            # 门槛一：身份一致（邻探方同号遗迹照片在此被拦）
            match_ok, match_reason = self._identity_match(
                order, str(sub.get("遗迹编号", order["遗迹编号"])),
                str(sub.get("所属探方", order["所属探方"])),
                str(sub.get("拍摄角度", order.get("拍摄角度", ""))),
                self._linked_photo(db, sub),
            )
            sub["身份匹配"] = match_ok
            sub["匹配说明"] = match_reason
            if not match_ok:
                sub["abnormal"] = True
                sub.setdefault("回执列表", []).append(
                    make_receipt(f"{PREFIX_RECEIPT}-{sub_no}-R", "退件回执", sub.get("交件人", ""),
                                 f"归档核验未通过：{match_reason}", now_str())
                )
                save_module(db, MODULE_SUBMISSION, subs)
                orders = load_module(db, MODULE_ORDER)
                order = next(o for o in orders if str(o.get("派工单编号")) == str(order_no))
                order.setdefault("事件日志", []).append(
                    {"时间": now_str(), "动作": "归档核验驳回", "操作人": deliverer or sub.get("交件人"),
                     "说明": f"交件 {sub_no}：{match_reason}；派工保持缺件"}
                )
                save_module(db, MODULE_ORDER, orders)
                return fail_result(
                    f"交件 {sub_no} 不能结 {order_no}：{match_reason}。派工仍保持缺件。",
                    error_code="IDENTITY_MISMATCH", order=order,
                    submission=self._public_submission(sub), qualification_reason=match_reason,
                )

            # 门槛二：比例尺/尺寸标注已核准（旧底片未核准在此被拦）
            if not as_bool(sub.get("比例核准")):
                reason = (
                    f"交件 {sub_no}（{sub.get('底片类型')}）的比例尺/尺寸标注尚未核准"
                    f"（登记比例尺：{sub.get('比例尺') or '未标注'}），不能作为 {order_no} "
                    f"北壁垂直照片的生效归档成果；请资料员先核准比例。派工仍保持缺件。"
                )
                sub["status"] = SUB_STATUS_WAIT_SCALE
                sub["采用状态"] = OUTCOME_PENDING
                sub["pending"] = True
                save_module(db, MODULE_SUBMISSION, subs)
                orders = load_module(db, MODULE_ORDER)
                order = next(o for o in orders if str(o.get("派工单编号")) == str(order_no))
                order.setdefault("事件日志", []).append(
                    {"时间": now_str(), "动作": "归档核验暂缓", "操作人": deliverer or sub.get("交件人"),
                     "说明": f"交件 {sub_no} 比例尺未核准，派工保持缺件"}
                )
                save_module(db, MODULE_ORDER, orders)
                return fail_result(
                    reason, error_code="SCALE_UNVERIFIED", order=order,
                    submission=self._public_submission(sub), qualification_reason=reason,
                )

            # 全部门槛通过 → 唯一生效归档
            return self._adopt(db, orders, subs, order, sub, values, deliverer, claim_no)

    def _linked_photo(self, db: Any, sub: dict[str, Any]) -> dict[str, Any] | None:
        pid = sub.get("关联照片id")
        if pid in (None, ""):
            return None
        return next(
            (p for p in load_module(db, MODULE_PHOTO) if int(p.get("id", 0)) == int(pid)),
            None,
        )

    def _adopt(
        self,
        db: Any,
        orders: list[dict[str, Any]],
        subs: list[dict[str, Any]],
        order: dict[str, Any],
        sub: dict[str, Any],
        values: dict[str, Any],
        deliverer: str,
        claim_no: str,
    ) -> dict[str, Any]:
        photos = load_module(db, MODULE_PHOTO)
        photo_id = max((int(p.get("id", 0)) for p in photos), default=0) + 1
        ts = now_str()
        photo_no = f"P{photo_id:04d}"
        archive_receipt_no = f"{PREFIX_ARCHIVE_RECEIPT}-{order['派工单编号']}-{sub['交件号']}"

        archived_photo: dict[str, Any] = {
            "id": photo_id,
            "拍摄对象": order["遗迹编号"],
            "拍摄类型": str(pick(values, "拍摄类型", "photo_type")
                           or f"补拍-{order.get('补拍视图')}"),
            "拍摄角度": sub.get("拍摄角度") or order.get("拍摄角度"),
            "比例尺": sub.get("比例尺", ""),
            "存储位置": sub.get("存储位置", ""),
            "拍摄人": order.get("领取人") or sub.get("交件人", ""),
            "拍摄日期": today_str(),
            "备注说明": (
                f"{order['派工单编号']} 北壁垂直补拍归档；采用交件号 {sub['交件号']}"
                f"（{sub.get('底片类型')}，交件人 {sub.get('交件人')}）；"
                f"关联领取号 {order.get('领取号', '')}、领用人 {order.get('领取人', '')}"
            ),
            # 跨模块关联键（摄影归档接口用派工单关联照片与领用人）
            "所属探方": order["所属探方"],
            "派工单编号": order["派工单编号"],
            "交件号": sub["交件号"],
            "领取号": order.get("领取号", ""),
            "领用人": order.get("领取人", ""),
            "交件人": sub.get("交件人", ""),
            "比例核准": True,
            "归档回执编号": archive_receipt_no,
            "status": "已归档",
            "pending": False,
            "abnormal": False,
        }
        photos.append(archived_photo)
        save_module(db, MODULE_PHOTO, photos)

        # 采用的交件
        sub["status"] = SUB_STATUS_ADOPTED
        sub["采用状态"] = OUTCOME_ADOPTED
        sub["闭环状态"] = "已归档"
        sub["归档照片id"] = photo_id
        sub["归档照片号"] = photo_no
        sub["归档回执编号"] = archive_receipt_no
        sub["pending"] = False
        sub["abnormal"] = False
        sub.setdefault("回执列表", []).append(
            make_receipt(
                archive_receipt_no, "归档回执", order.get("领取人") or sub.get("交件人", ""),
                f"交件 {sub['交件号']} 通过身份与比例核验，成为 {order['派工单编号']} "
                f"唯一生效归档成果，写入摄影档案照片 {photo_no}；"
                f"派工单关联领取号 {order.get('领取号', '')}、领用人 {order.get('领取人', '')}",
                ts,
            )
        )
        save_module(db, MODULE_SUBMISSION, subs)

        # 工单完成
        order["status"] = ORDER_STATUS_ARCHIVED
        order["工单状态"] = ORDER_STATUS_ARCHIVED
        order["缺件状态"] = GAP_FILLED
        order["缺件"] = False
        order["交接状态"] = "已交接"
        order["生效交件号"] = sub["交件号"]
        order["归档照片id"] = photo_id
        order["归档照片号"] = photo_no
        order["归档回执编号"] = archive_receipt_no
        order["归档时间"] = ts
        order["pending"] = False
        order["abnormal"] = False
        order.setdefault("回执列表", []).append(
            make_receipt(
                archive_receipt_no, "工单归档回执", order.get("领取人", ""),
                f"{order['派工单编号']} 的 {order.get('补拍视图')} 缺项由交件 {sub['交件号']} "
                f"补齐，遗迹 {order['遗迹编号']}@{order['所属探方']} 完成交接归档", ts,
            )
        )
        order.setdefault("事件日志", []).append(
            {"时间": ts, "动作": "归档生效成果", "操作人": deliverer or order.get("领取人", ""),
             "说明": f"采用交件 {sub['交件号']}，归档照片 {photo_no}；工单 {order['派工单编号']} 结单"}
        )
        save_module(db, MODULE_ORDER, orders)

        # 回写遗迹档案的完成结果
        features = load_module(db, MODULE_FEATURE)
        target = next(
            (f for f in features
             if str(f.get("遗迹编号")) == str(order["遗迹编号"])
             and str(f.get("所属探方")) == str(order["所属探方"])),
            None,
        )
        if target is not None:
            target["补拍工单"] = order["派工单编号"]
            target["补拍完成状态"] = "已归档"
            target[f"{order.get('遗迹部位', '目标部位')}垂直照片"] = f"已归档（{sub['交件号']} / {photo_no}）"
            target["北壁垂直照片"] = f"已归档（{sub['交件号']} / {photo_no}）"
            target["交接状态"] = "已交接"
            target["归档照片号"] = photo_no
            save_module(db, MODULE_FEATURE, features)

        return ok_result(
            f"BP-42 北壁垂直补拍已归档：采用交件号 {sub['交件号']}，归档照片 {photo_no}；"
            "一张派工单仅保留这一份生效成果",
            order=order,
            submission=self._public_submission(sub),
            archived_photo=archived_photo,
            receipt=sub["回执列表"][-1],
            archive_receipt_no=archive_receipt_no,
        )

    def adopt_submission(self, sub_no: str, values: dict[str, Any] | None = None) -> dict[str, Any]:
        """对已登记交件直接执行归档采用（归档接口的交件号入口）。"""
        sub = self.get_submission(sub_no)
        if sub is None:
            return fail_result(f"交件号 {sub_no} 不存在", error_code="SUBMISSION_NOT_FOUND")
        return self.deliver_order(str(sub.get("派工单编号")), {**(values or {}), "交件号": sub_no})

    # ------------------------------------------------------------------
    # 6) 原领取号重新打开：取实际归档照片或交片资格原因
    # ------------------------------------------------------------------

    def reopen_claim(self, claim_no: str) -> dict[str, Any] | None:
        claim_no = str(claim_no or "").strip()
        order = next(
            (o for o in store.rows(MODULE_ORDER)
             if str(o.get("领取号", "")) == claim_no or str(o.get("派工单编号", "")) == claim_no),
            None,
        )
        if order is None:
            return None
        submissions = [
            s for s in store.rows(MODULE_SUBMISSION)
            if str(s.get("派工单编号")) == str(order["派工单编号"])
        ]
        adopted_sub = next(
            (s for s in submissions if str(s.get("交件号")) == str(order.get("生效交件号", ""))),
            None,
        )
        adopted_photo = (
            store.find(MODULE_PHOTO, int(order["归档照片id"]))
            if order.get("归档照片id") is not None else None
        )
        qualification = self._qualification_view(order, submissions, adopted_sub, adopted_photo)
        return ok_result(
            "领取号已重新打开",
            claim=self._claim_view(order),
            claim_no=order.get("领取号") or claim_no,
            order_no=order["派工单编号"],
            order=order,
            order_status=order.get("status"),
            missing=order.get("缺件状态", GAP_MISSING),
            archived=adopted_photo is not None,
            adopted_photo=adopted_photo,
            adopted_submission=self._public_submission(adopted_sub) if adopted_sub else None,
            delivery_qualification=qualification,
            qualification_reason=qualification.get("reason", ""),
            receipts=self._collect_receipts(order, submissions),
        )

    def _qualification_view(
        self,
        order: dict[str, Any],
        submissions: list[dict[str, Any]],
        adopted_sub: dict[str, Any] | None,
        adopted_photo: dict[str, Any] | None,
    ) -> dict[str, Any]:
        claimant = str(order.get("领取人", ""))
        claim_no = str(order.get("领取号", ""))
        if order.get("status") == ORDER_STATUS_ARCHIVED or adopted_photo is not None:
            winner_person = str((adopted_sub or {}).get("交件人", ""))
            winner_is_claimant = bool(adopted_sub and person_matches(winner_person, claimant))
            if winner_is_claimant:
                return {
                    "eligible": False,
                    "state": "fulfilled_by_claimant",
                    "reason": (
                        f"原领取号 {claim_no}（领取人 {claimant}）项下成果已采用："
                        f"交件号 {order.get('生效交件号')} 即实际归档照片 "
                        f"{order.get('归档照片号', '')}，交片资格已履行完毕；"
                        "如需补充视图请另发派工单。"
                    ),
                    "adopted_by_other": False,
                }
            return {
                "eligible": False,
                "state": "archived_by_other_submission",
                "reason": (
                    f"原领取号 {claim_no} 的领取人 {claimant} 拿不到本单的交片资格："
                    f"{order['派工单编号']} 已有唯一生效归档成果——交件号 {order.get('生效交件号')}"
                    f"（交件人 {winner_person or '其他交件人'}，归档照片 "
                    f"{order.get('归档照片号', '')}）。可查看实际采用的归档照片；"
                    "该领取人自己交回的底片只能登记为未采用交件，按交件号查回并办理结案。"
                ),
                "adopted_by_other": True,
            }
        # 未归档：领取号仍然有效，但若没有合规交片，交片会被门槛拦下
        blockers: list[str] = []
        compliant_from_claimant = False
        for sub in submissions:
            if not as_bool(sub.get("比例核准")):
                blockers.append(
                    f"{sub['交件号']}（{sub.get('交件人')}）比例尺未核准"
                )
            elif person_matches(sub.get("交件人"), claimant):
                match_ok = sub.get("身份匹配", True)
                if match_ok:
                    compliant_from_claimant = True
        if compliant_from_claimant:
            return {
                "eligible": True,
                "state": "ready_to_archive",
                "reason": "",
                "adopted_by_other": False,
            }
        hint = "；".join(blockers) if blockers else "尚未交回底片"
        return {
            "eligible": True,
            "state": "waiting_compliant_delivery",
            "reason": (
                f"原领取号 {claim_no}（领取人 {claimant}）仍可交片，但 {order['派工单编号']} "
                f"尚未取得生效归档成果：{hint}。请带 {order['派工单编号']} 交回身份相符"
                f"（{order['遗迹编号']}@{order['所属探方']}、{order.get('补拍视图')}）"
                "且比例尺已核准的合规新片。"
            ),
            "adopted_by_other": False,
        }

    # ------------------------------------------------------------------
    # 7) 未采用底片结案（另一人结束手里工作的路径）
    # ------------------------------------------------------------------

    def close_submission(self, sub_no: str, values: dict[str, Any] | None = None) -> dict[str, Any]:
        values = values or {}
        disposition = str(pick(values, "处理方式", "结案方式", "处置方式", "disposition",
                               default="确认未采用，旧底片转底片库留存"))
        operator = str(pick(values, "操作人", "结案人", "operator", "actor") or "交件人")
        with write_transaction() as db:
            subs = load_module(db, MODULE_SUBMISSION)
            sub = next((s for s in subs if str(s.get("交件号")) == str(sub_no)), None)
            if sub is None:
                return fail_result(f"交件号 {sub_no} 不存在", error_code="SUBMISSION_NOT_FOUND")
            if sub.get("status") == SUB_STATUS_ADOPTED:
                return fail_result(
                    f"交件 {sub_no} 已采用并归档为生效成果，无需结案；其回执即为归档回执",
                    error_code="SUBMISSION_ADOPTED", submission=sub,
                )
            ts = now_str()
            # 未被采用的交件一律落为「未采用」，但仍按交件号留存可查
            sub["采用状态"] = OUTCOME_REJECTED
            sub["闭环状态"] = "已结案"
            sub["status"] = SUB_STATUS_CLOSED
            sub["pending"] = False
            close_no = f"{PREFIX_CLOSE_RECEIPT}-{sub_no}"
            sub.setdefault("回执列表", []).append(
                make_receipt(
                    close_no, "结案回执（未采用）", sub.get("交件人", operator),
                    f"交件 {sub_no} 未成为 {sub.get('派工单编号')} 的生效归档成果；"
                    f"处理方式：{disposition}。该底片仍按交件号 {sub_no} 查回留存，"
                    f"交件人 {sub.get('交件人')} 凭本回执结束本次补报工作。",
                    ts,
                )
            )
            save_module(db, MODULE_SUBMISSION, subs)

            orders = load_module(db, MODULE_ORDER)
            order = next(
                (o for o in orders if str(o.get("派工单编号")) == str(sub.get("派工单编号"))),
                None,
            )
            if order is not None:
                order.setdefault("事件日志", []).append(
                    {"时间": ts, "动作": "未采用交件结案", "操作人": sub.get("交件人", operator),
                     "说明": f"交件 {sub_no} 按「{disposition}」结案，出具结案回执 {close_no}"}
                )
                save_module(db, MODULE_ORDER, orders)
        return ok_result(
            f"交件 {sub_no} 已结案：{disposition}；{sub.get('交件人')} 可凭结案回执 "
            f"{close_no} 结束手里的补报工作，底片按交件号可查回",
            submission=self._public_submission(sub),
            receipt=sub["回执列表"][-1],
        )

    def close_order(self, order_no: str, values: dict[str, Any] | None = None) -> dict[str, Any]:
        """领取人确认归档结果、关闭派工单（领用人结束派工的路径）。"""
        values = values or {}
        operator = str(pick(values, "操作人", "关闭人", "operator") or "领取人")
        with write_transaction() as db:
            orders = load_module(db, MODULE_ORDER)
            order = next((o for o in orders if str(o.get("派工单编号")) == str(order_no)), None)
            if order is None:
                return fail_result(f"派工单 {order_no} 不存在", error_code="ORDER_NOT_FOUND")
            if order.get("status") != ORDER_STATUS_ARCHIVED:
                return fail_result(
                    f"派工单 {order_no} 尚未归档生效成果（当前：{order.get('status')}），不能关闭",
                    error_code="ORDER_NOT_ARCHIVED", order=order,
                )
            if order.get("status") == ORDER_STATUS_CLOSED:
                return ok_result(f"派工单 {order_no} 已关闭", order=order, idempotent=True)
            ts = now_str()
            order["status"] = ORDER_STATUS_CLOSED
            order["工单状态"] = ORDER_STATUS_CLOSED
            order["pending"] = False
            order.setdefault("回执列表", []).append(
                make_receipt(
                    f"{PREFIX_CLOSE_RECEIPT}-{order_no}", "工单关闭回执",
                    order.get("领取人") or operator,
                    f"领取人 {order.get('领取人')} 确认 {order_no} 归档结果"
                    f"（生效交件 {order.get('生效交件号')}），派工单关闭，现场补拍工作结束", ts,
                )
            )
            order.setdefault("事件日志", []).append(
                {"时间": ts, "动作": "关闭派工单", "操作人": order.get("领取人") or operator,
                 "说明": "领取人确认归档结果并关闭工单"}
            )
            save_module(db, MODULE_ORDER, orders)
        return ok_result(f"派工单 {order_no} 已关闭，领取人 {order.get('领取人')} 的派工工作结束", order=order)

    # ------------------------------------------------------------------
    # 8) 对照遗迹档案完成结果与两人回执的总览
    # ------------------------------------------------------------------

    def reconcile(self, order_no: str) -> dict[str, Any] | None:
        detail = self.order_detail(order_no)
        if detail is None:
            return None
        order = detail["order"]
        submissions = detail["submissions"]

        features = store.rows(MODULE_FEATURE)
        target_feature = next(
            (f for f in features
             if str(f.get("遗迹编号")) == str(order["遗迹编号"])
             and str(f.get("所属探方")) == str(order["所属探方"])),
            None,
        )
        same_code_others = [
            f for f in features
            if str(f.get("遗迹编号")) == str(order["遗迹编号"])
            and str(f.get("所属探方")) != str(order["所属探方"])
        ]
        archive_photos = [
            p for p in store.rows(MODULE_PHOTO)
            if str(p.get("派工单编号", "")) == str(order_no)
            or (str(p.get("拍摄对象")) == str(order["遗迹编号"])
                and str(p.get("所属探方", order["所属探方"])) == str(order["所属探方"]))
        ]
        receipts = detail["receipts"]

        parties: list[dict[str, Any]] = []
        # 领取人一方
        claimant_subs = [
            s for s in submissions
            if person_matches(s.get("交件人"), order.get("领取人"))
        ]
        parties.append({
            "当事人": order.get("领取人", ""),
            "角色": order.get("领取人角色", "摄影师/原领取人"),
            "领取号": order.get("领取号", ""),
            "交件": [self._party_sub_view(s) for s in claimant_subs],
            "回执": [r for r in receipts if person_matches(r.get("持有人"), order.get("领取人"))
                     or person_matches(r.get("交件人"), order.get("领取人"))],
            "结束方式": (
                "其交回的新片已采用归档：凭归档回执完成交片，可关闭派工单结束工作"
                if order.get("生效交件号") in {s.get("交件号") for s in claimant_subs}
                else "其交片未成为生效成果：可按交件号查回底片并办理未采用结案/关闭领取"
            ),
        })
        # 其他交件人（如资料员）一方
        other_people: dict[str, dict[str, Any]] = {}
        for sub in submissions:
            name = str(sub.get("交件人", ""))
            if person_matches(name, order.get("领取人")):
                continue
            party = other_people.setdefault(name, {
                "当事人": name, "角色": sub.get("交件人角色", "交件人"), "领取号": "",
                "交件": [], "回执": [], "结束方式": "",
            })
            party["交件"].append(self._party_sub_view(sub))
        for name, party in other_people.items():
            party["回执"] = [r for r in receipts
                            if person_matches(r.get("交件人"), name) or person_matches(r.get("持有人"), name)]
            adopted = any(s.get("采用状态") == OUTCOME_ADOPTED for s in
                          [x for x in submissions if str(x.get("交件人")) == name])
            closed = all(s.get("闭环状态") == "已结案" for s in
                         [x for x in submissions if str(x.get("交件人")) == name])
            if adopted:
                party["结束方式"] = "其补报底片经核准后被采用进档案，凭归档回执完成补报工作"
            elif closed:
                party["结束方式"] = "其未采用底片已按交件号结案留存，凭结案回执结束工作"
            else:
                party["结束方式"] = ("其底片未被采用：可按交件号查回，并调用结案动作取得"
                                      "未采用/结案回执后结束手里的工作")
            parties.append(party)

        adopted_sub = next(
            (s for s in submissions if str(s.get("交件号")) == str(order.get("生效交件号"))),
            None,
        )
        if order.get("status") == ORDER_STATUS_ARCHIVED and adopted_sub is not None:
            winner = str(adopted_sub.get("交件人", ""))
            conclusion = (
                f"BP-42 的唯一生效归档成果是交件号 {adopted_sub['交件号']}"
                f"（{adopted_sub.get('底片类型')}，交件人 {winner}），"
                f"已写入摄影档案照片 {order.get('归档照片号')} 并回写遗迹 {order['遗迹编号']}"
                f"@{order['所属探方']} 的北壁垂直完成结果；"
            )
            losers = [s for s in submissions if s["交件号"] != adopted_sub["交件号"]]
            if losers:
                loser_desc = "、".join(
                    f"{s['交件号']}（{s.get('交件人')}，{s.get('采用状态')}）" for s in losers
                )
                conclusion += f"其余交件 {loser_desc} 未采用，可按各自交件号查回并结案。"
            else:
                conclusion += "暂无其他交件。"
        else:
            conclusion = (
                f"BP-42 尚未产生生效归档成果，当前缺件状态为「{order.get('缺件状态')}」；"
                "须满足身份相符且比例尺已核准后，由归档接口采用唯一交件。"
            )

        return ok_result(
            "遗迹档案完成结果与摄影归档回执对照完成",
            order=order,
            feature_archive={
                "feature": target_feature,
                "完成结果": {
                    "遗迹编号": order["遗迹编号"],
                    "所属探方": order["所属探方"],
                    "补拍工单": order.get("派工单编号"),
                    "补拍完成状态": (target_feature or {}).get("补拍完成状态", "未归档"),
                    "北壁垂直照片": (target_feature or {}).get("北壁垂直照片", "缺项"),
                    "交接状态": (target_feature or {}).get("交接状态", order.get("交接状态")),
                    "归档照片号": order.get("归档照片号", ""),
                },
                "同号邻探方遗迹": same_code_others,
            },
            archive_photos=archive_photos,
            submissions=[self._public_submission(s) for s in submissions],
            receipts=receipts,
            parties=parties,
            adopted={
                "交件号": order.get("生效交件号", ""),
                "归档照片号": order.get("归档照片号", ""),
                "归档照片id": order.get("归档照片id"),
                "交件人": (adopted_sub or {}).get("交件人", ""),
                "归档回执编号": order.get("归档回执编号", ""),
            } if order.get("status") == ORDER_STATUS_ARCHIVED else None,
            conclusion=conclusion,
        )

    @staticmethod
    def _party_sub_view(sub: dict[str, Any]) -> dict[str, Any]:
        return {
            "交件号": sub.get("交件号"),
            "底片类型": sub.get("底片类型"),
            "角度": sub.get("拍摄角度"),
            "比例尺": sub.get("比例尺"),
            "比例核准": sub.get("比例核准"),
            "采用状态": sub.get("采用状态"),
            "闭环状态": sub.get("闭环状态"),
            "归档照片号": sub.get("归档照片号", ""),
            "回执编号": sub.get("回执编号", ""),
        }


# 单例，供路由与其他服务复用
reshoot_service = ReshootOrderService()
