# AGENTS.md — AI Agent 项目接入指引

> 本文件是给任何 AI Agent（Antigravity / Claude Code / Cursor / Codex / Gemini 等）的公共接入上下文。
> 会话开始时先读完本文件，再按「文档阅读清单」按需深入。

## 冷启动口令

新会话开场标准句：

> 「先读取 AGENTS.md 和 HANDOVER.md，然后按需读 docs/cards/ 里最新一张卡，汇报理解后等我派活。」

## 项目一句话

企业级 AI 合同风险审查系统（**v2.0.40 发版候选 + T81~T85 全量落地**）：上传合同 → 合同主任务多版本迭代与最终生效版标记（同版原地 `recheck` 重审） → 规则 + AI 语义双审查 →
法规引用 + Word/PDF 批注回写（含字符级底纹高亮与扫描件 OCR 夹心层批注） + Web 风险清单一键复制/免登录只读分享 + 双版本防暗改比对历史留存与回看 +
流式法务问答（三档推理深度 + 多轮上下文记忆 + 补充附件提取 + 停止/重新生成 + 答后 AI 追问推荐）+ 问答历史会话持久化 + bcrypt 生产级账号密码 + 多部门/业务线管理与三角色分权（`specialist`/`dept_admin`/`admin`）+
`token_version` 令牌吊销 + 个人模型配置与自定义计价 + 审计 + 法条/模板知识库网页端热管理 + 任务协作式中断 + 顶栏完成通知 + 固定侧栏四套外观切换。

## 当前基线（改动前的第一验收线）

- 后端：**420 项 pytest 核心回归基线**（V1.0 核心 81 项零回归 + V2 全栈 339 项，含 T77 4 项 / T78 4 项 / T80 6 项 / T82 1 组综合测试 / T83 4 项 / T84 4 项 / T85 4 项；V1 Streamlit 工作台 `app.py` 与其 7 条旧测试 `tests/test_app.py` 已于 v2.0.38 下线移除）；
  - 注：`config/models.yaml` 当前 `default_env: prod`（`PRIVATE_API_KEY`），离线本机未配 `PRIVATE_API_KEY` 时执行 `.venv\Scripts\python -m pytest tests/ -q` 预期为 **`415 passed` + 5 项既有环境密钥依赖**（`test_gateway.py::test_default_env` 与 `test_react_agent.py::test_react_invalid_params_raise` 4 组）。
- 前端：`vue-tsc --noEmit && vite build` 零错误零警告（1877 模块）；
- 压测：15 份合成语料并发压测 15/15（PostgreSQL + Redis 容器化实测：端到端 ~1.5s，吞吐 ~10 任务/秒）。

## 文档阅读清单（按需深入）

1. `HANDOVER.md` —— **必读**：唯一交接主文档（当前版本、基线、架构、运行入口、环境变量、生产清单、工程红线与当前待办 T43）；
2. `INTERFACE.md` —— 函数签名与数据类契约（**严禁修改既有签名**）；
3. `FRONTEND.md` —— 前端工程约定（Element Plus 深路径按需引入规范）；
4. `docs/cards/` —— 当前迭代与已定稿任务卡（如 `T77~T85`）；
5. `docs/ops/新服务器部署手册.md` —— Debian 12 裸机初始化、升级回退与 ESXi 手册；
6. `docs/delivery/客户演示脚本.md` / `docs/delivery/演示前准备与答问手册.md` —— 演示动线与答问口径；
7. `docs/archive/` —— 按需查历史档案：`HANDOVER_V2_T62_T76_ARCHIVE.md`（T62~T76 详稿）、`HANDOVER_V2_TASK_ARCHIVE.md`（T52~T61）、`HANDOVER_V2_ARCHIVE.md`（v2.0.1~v2.0.18）、`HANDOVER_V1_ARCHIVE.md`（V1 实测与架构决策）。

## 目录速记

`core/`=审查内核（解析/切分/规则/语义/RAG/ReAct/Redline/立场/编排）·
`backend/`=FastAPI 服务层（11 张表/Redis 可选队列与缓存/SSE/13 组路由/bcrypt 鉴权/三角色隔离与部门治理/合同主任务多版本与最终版/双版本比对历史/免登录分享/审计）·
`frontend/`=Vue3 业务模块（含部门与账号管理 `/users`、改密页与公开分享页 `/share/:token`）·
`config/`=规则与模型配置（已卷挂载，改 yaml 即时生效）· `scripts/`=压测/迁移/清库/改密/试用账号开通脚本 ·
`tests/`=420 项测试 · `data/knowledge/`=法条库与模板 · `data/uploads/`=运行时上传。

## 铁律（每一条都是踩过的坑）

1. **既有 420 项核心测试零回归**——改任何代码后必须全量跑通（离线缺 `PRIVATE_API_KEY` 时 415 passed + 5 项既有环境配置依赖）；
2. **签名与数据类严禁修改**（`core/interfaces.py`、`INTERFACE.md` 锁定）；
3. **有外键约束的字段不信任前端传参**——服务端从 Bearer token 解析；
4. **面向用户控制台的清单/脚本一律纯 ASCII**（GBK 代码页下中文注释会炸 pip）；
5. **bat 脚本**：CRLF 换行 + `if (...)` 块内 echo 文本禁裸括号（`)` 会提前闭合块）；
6. **测试写文件用 `write_text(..., newline='\n')`**（Windows `\r\n` 会污染计数断言）；
7. **Element Plus 深路径按需引入**：禁止从根 barrel 导入 `ElMessage` 等；新增嵌套子组件需在 `vite.config.ts` 的 `EL_PLUS_PARENT_FALLBACK` 登记；
8. **后端测试隔离**：`create_app(session_factory=..., worker=..., auto_init_db=False)` + tmp 库，严禁污染生产库 `data/enterprise.db`；
9. **运行环境**：PowerShell 5.1 不支持 `&&`（命令拆行）；系统代理开启会劫持本机请求报 502（联调前关代理或设 `NO_PROXY`）；
10. **pytest 正确姿势**：`.venv\Scripts\python -m pytest tests/ -q`（裸 `pytest` 走系统 Python 且不加项目根到搜索路径）；
11. **每次验收或新增/修改功能必须附带「原理 + 位置 + 领导汇报口径」**：无论是功能验收还是新增、修改任意特性，交付答复中**必须清晰说明是怎么实现的、改在/放在代码的哪个位置（具体文件与核心函数），并给出可直接向领导解释清楚的通俗说明**；
12. **禁止对自定义红线规则加数量上限**：部门自定义规则的三种模式（关键词/必备项、数值阈值、AI 自然语言语义红线）一律**不设条数限制**，开发与重构时不得引入或恢复类似的硬性数量上限校验；
13. **改文件前先报备清单 + 一卡一 commit（并自原 CLAUDE.md）**：动手修改或删除文件前须先报备改动文件清单并经用户确认后再执行；每完成一张任务卡做一次一卡一存档（一卡一 commit），**严禁未经用户确认自行 `git commit` 或 `git amend`**。
14. **版本号冻结与发版纪律**：日常功能开发、缺陷修复与任务卡验收一律不递增 `backend/version.py` 等版本号；仅在用户明确要求打包部署包/发版时，才统一递增版本号并同步 Compose 镜像 tag、`frontend/package.json`、`install.sh` 与离线包名。

## 运行与部署

```bash
# 方式 A·本地（双终端或单端口）
.venv/Scripts/python -m uvicorn backend.main:app --port 8000   # 浏览器开 127.0.0.1:8000
# 方式 B·容器化
docker compose up --build -d
```

演示账号：`specialist / 123456` · `admin / admin123`（生产部署前必须改，并设置独立 `AUTH_SECRET`、关闭演示开关 `SHOW_DEMO_LOGIN=0`、`SHOW_ROADMAP=0`、`SEED_DEMO_DATA=0`）。

## 协作模式

架构/验收 AI 出任务卡与验收存档，实现 AI 按卡编码，用户实测驱动；一卡一存档（一卡一 commit）。
`.workbuddy/` 属工具私有记忆（不入库），`AGENTS.md` + `HANDOVER.md` + `docs/cards/` 才是所有 Agent 的公共事实源。
