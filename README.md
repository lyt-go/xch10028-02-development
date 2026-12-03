# 考古发掘资料管理系统

考古学家、发掘技师和文物修复师共同管理考古发掘探方，记录出土遗物遗存，鉴定修复后按发掘规程编制报告归档。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/views/ReshootView.vue     现场补拍派工台专用视图（/reshoot）
│   ├── src/data/modules.ts              18个业务模块配置（另含补拍派工单、底片交件）
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/routers/reshoot.py  现场补拍派工单专用工作流接口（含别名路由）
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/reshoot_order.py  BP 派工单/交件/核准/归档/回执/对照领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 遗址登记 | `site_register` | 遗址档案 | 遗址编号、遗址名称、所属年代 |
| 探方布设 | `trench_layout` | 探方档案 | 探方编号、所属遗址、边长尺寸 |
| 地层记录 | `stratum_record` | 地层档案 | 所属探方、层位编号、土层描述 |
| 遗物登记 | `artifact_register` | 遗物档案 | 遗物编号、出土地点、出土层位 |
| 遗迹记录 | `feature_record` | 遗迹档案 | 遗迹编号、所属探方、遗迹类型 |
| 摄影记录 | `photography_log` | 照片档案 | 拍摄对象、拍摄类型、拍摄角度 |
| 补拍派工单 | `reshoot_order` | 现场补拍派工单（BP 单号、领取号、缺件状态、唯一生效交件） | 派工单编号、遗迹编号、所属探方、补拍视图、领取人、领取号 |
| 底片交件 | `photo_submission` | 底片交件记录（JJ 交件号、比例核准、采用/结案、回执） | 交件号、派工单编号、交件人、底片类型、拍摄角度、比例尺、比例核准、采用状态 |
| 绘图档案 | `drawing_archive` | 绘图记录 | 绘图编号、绘图对象、绘图类型 |
| 土样采集 | `soil_sample_tag` | 土样档案 | 样品编号、取样探方、取样层位 |
| 测年鉴定 | `dating_test` | 测年记录 | 送检样品、测年方法、测年结果 |
| 文物修复 | `restoration_record` | 修复档案 | 修复对象、病害类型、修复方法 |
| 保存环境 | `conservation_env` | 环境记录 | 保存空间、温度读数、湿度读数 |
| 陶器类型学 | `ceramic_typology` | 类型记录 | 器物编号、器型类型、纹饰描述 |
| 发掘日志 | `daily_journal` | 日志档案 | 发掘日期、所属探方、工作内容 |
| 测绘记录 | `survey_mapping` | 测绘数据 | 测绘对象、测绘方法、控制点数量 |
| 田野报告 | `field_report` | 报告档案 | 报告编号、所属遗址、报告章节 |
| 学术论文 | `academic_paper` | 论文档案 | 论文标题、研究遗址、作者团队 |
| 合作团队 | `cooperation_team` | 团队档案 | 团队名称、所属机构、参与人员 |
| 公众传播 | `public_outreach` | 传播资料 | 资料名称、传播主题、目标受众 |

## 现场补拍派工工作流（FEAT-0042 / BP-42）

摄影清单里的角度缺项由「补拍派工单」闭环：遗迹记录员从缺项发单（`BP-` 单号）→
摄影师领取（`LQ-` 领取号）→ 交件人提交底片（`JJ-` 交件号、`HZ-` 回执）→
比例尺核准 → 原领取人交回合规新片并由摄影归档接口采用 → 回写遗迹完成结果与两人回执。
种子数据已布置到故事中段：`BP-42`（`FEAT-0042@TREN-0042` 北壁垂直照片）已被
`摄影师T` 凭 `LQ-BP-42-01` 领取；`资料员U` 补报同角度旧底片 `JJ-BP42-01`
（比例尺 1:50，**比例未核准**）；邻探方 `TREN-0041` 存在同号遗迹 `FEAT-0042`
及其北壁垂直归档照片（摄影记录 id=19），该照片不能用于结 BP-42。

核心不变量（由 `app/services/reshoot_order.py` 强制）：

- 交件/照片必须同时匹配派工单的**遗迹编号 + 所属探方 + 角度**；邻探方同号遗迹照片一律驳回。
- 比例尺/尺寸标注未核准的交件不能归档，派工单始终保持「缺件」。
- 一张派工单只有一份生效归档成果；重复归档返回 `ORDER_ALREADY_ARCHIVED`，
  被拒交件登记为「未采用」并可按各自 `交件号` 查回、结案（`JA-` 结案回执）。
- 归档时在 `photography_log` 新建已归档照片，并用派工单关联 `派工单编号/交件号/领取号/领用人`，
  同时回写 `feature_record` 的北壁垂直完成结果与交接状态。
- 原领取号重开（`GET /api/reshoot/claims/{claim_no}`）返回实际采用的归档照片；
  若无成果或资格已被其他交件占用，则在 `delivery_qualification.reason` /
  `qualification_reason` 中返回该领取人拿不到交片资格的具体原因。

专用接口（主路径 `/api/reshoot`，并提供 `/api/reshoot-orders`、`/api/photo-submissions`、
`/api/claims` 别名；业务失败沿用全站约定返回 HTTP 200 + `{ok:false,message,error_code}`）：

| 方法与路径 | 作用 |
| --- | --- |
| `GET /api/reshoot/orders` / `POST /api/reshoot/orders` | 派工单列表 / 从缺项签发（支持中文字段与 `order_no` 等英文别名） |
| `GET /api/reshoot/orders/{order_no}` | 工单详情（含交件、回执、归档照片） |
| `POST /api/reshoot/orders/{order_no}/claim` | 摄影师领取，body：`{领取人, 领取号?}` |
| `GET/POST /api/reshoot/orders/{order_no}/submissions` | 交件列表 / 登记底片交件（自动生成 JJ 交件号与 HZ 回执） |
| `POST /api/reshoot/submissions/{sub_no}/verify-scale` | 资料员核准比例尺，body：`{核准人?}` |
| `POST /api/reshoot/orders/{order_no}/deliver`（或 `/archive`） | 摄影归档接口：传 `{交件号}` 归档既有交件，或内联新片字段直接交回 |
| `POST /api/reshoot/submissions/{sub_no}/close` | 未采用底片结案，交件人凭结案回执结束工作 |
| `GET /api/reshoot/claims/{claim_no}` | 原领取号重开：取归档照片或交片资格原因 |
| `GET /api/reshoot/receipts?order_no=&person=&sub_no=` | 两人/工单的全部回执 |
| `GET /api/reshoot/orders/{order_no}/reconcile` | 对照遗迹档案完成结果、归档照片、双方回执与收尾方式 |
| `GET /api/reshoot/gaps?feature_code=&trench_code=&required=北壁垂直` | 角度覆盖与缺项核对 |

通用资源路由同样可用：`/api/reshoot_order` 与 `/api/photo_submission`
（列表/登记/动作 `领取派工`、`核准比例`、`确认采用`、`结案` 等，动作 body 支持
`values` 携带人员等参数）。前端专用视图为「补拍派工台」`/reshoot`
（`frontend/src/views/ReshootView.vue`），两个新模块也已加入共享工作台配置与左侧导航。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
