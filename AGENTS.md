# AGENTS.md — AI Agent 项目接入指引

> 本文件是给任何 AI Agent（Claude Code / Cursor / Codex / Gemini 等）的自动上下文。
> 会话开始时先读完本文件，再按「文档阅读清单」按需深入。

## 项目一句话

企业级 AI 合同风险审查系统（**v2.0.37 已发版**）：上传合同 → 规则 + AI 语义双审查 →
法规引用 + Word/PDF 批注回写（含扫描件 OCR 夹心层批注） + 流式法务问答（三档推理深度 + 答后 AI 追问推荐）+
问答历史会话持久化 + bcrypt 生产级账号密码 + 多租户 + 审计 + 法条/模板知识库网页端热管理 +
任务协作式中断 + 顶栏完成通知。

## 当前基线（改动前的第一验收线）

- 后端 **394 项 pytest 全绿**（含 V1.0 的 88 项零回归）——**任何改动的第一验收线**；
- 前端 `vue-tsc --noEmit && vite build` 零错误零警告；
- 15 份合成语料并发压测 15/15（PostgreSQL + Redis 容器化实测：端到端 ~1.5s，吞吐 ~10 任务/秒）。

## 文档阅读清单（按需深入）

1. `HANDOVER_V2.md` —— **必读**：当前版本、基线、架构、运行入口、
   生产清单、工程红线与当前待办；
2. `INTERFACE.md` —— 函数签名与数据类契约（**严禁修改既有签名**）；
3. `FRONTEND.md` —— 前端工程约定（Element Plus 深路径按需引入规范）；
4. `HANDOVER_V2_TASK_ARCHIVE.md` —— 按需读：修改 T52~T58 已落地功能前，
   先查对应任务卡的目标、关键改动与验收结论；
5. `HANDOVER_V1_ARCHIVE.md` —— 按需读：查 V1 历史、实测数据与架构决策；
6. `HANDOVER_V2_ARCHIVE.md` —— 按需读：查 v2.0.1~v2.0.18 发版过程、
   旧任务卡与踩坑档案；
7. `docs/客户演示脚本.md` / `docs/冷启动口令.md` —— 演示动线与双 AI 协作细节。

## 目录速记

`core/`=审查内核（解析/切分/规则/语义/RAG/ReAct/Redline/编排）·
`backend/`=FastAPI 服务层（8 张表/Redis 可选队列与缓存/SSE/8 组路由/bcrypt 鉴权/审计）·
`frontend/`=Vue3 九大业务模块 + 改密页 · `config/`=规则与模型配置（已卷挂载，改 yaml 即时生效）·
`tests/`=394 项测试 · `data/knowledge/`=法条库与模板 · `data/uploads/`=运行时上传。

## 铁律（每一条都是踩过的坑）

1. **既有 394 项测试零回归**——改任何代码后必须全量跑通；
2. **签名与数据类严禁修改**（`core/interfaces.py`、`INTERFACE.md` 锁定）；
3. **有外键约束的字段不信任前端传参**——服务端从 Bearer token 解析；
4. **面向用户控制台的清单/脚本一律纯 ASCII**（GBK 代码页下中文注释会炸 pip）；
5. **bat 脚本**：CRLF 换行 + `if (...)` 块内 echo 文本禁裸括号（`)` 会提前闭合块）；
6. **测试写文件用 `write_text(..., newline='\n')`**（Windows \r\n 会污染计数断言）；
7. **Element Plus 深路径按需引入**：禁止从根 barrel 导入 ElMessage 等；新增嵌套
   子组件需在 `vite.config.ts` 的 `EL_PLUS_PARENT_FALLBACK` 登记；
8. **后端测试隔离**：`create_app(session_factory=..., worker=..., auto_init_db=False)`
   + tmp 库，严禁污染生产库 `data/enterprise.db`；
9. **运行环境**：PowerShell 5.1 不支持 `&&`（命令拆行）；系统代理开启会劫持本机
   请求报 502（联调前关代理或设 `NO_PROXY`）；
10. **pytest 正确姿势**：`.venv\Scripts\python -m pytest tests/ -q`
    （裸 `pytest` 走系统 Python 且不加项目根到搜索路径）；
11. **每次验收或新增/修改功能必须附带「原理 + 位置 + 领导汇报口径」**：无论是功能验收还是新增、修改任意特性，交付答复中**必须清晰说明是怎么实现的、改在/放在代码的哪个位置（具体文件与核心函数），并给出可直接向领导解释清楚的通俗说明**；
12. **禁止对自定义红线规则加数量上限**：部门自定义规则的三种模式（关键词/必备项、数值阈值、AI 自然语言语义红线）一律**不设条数限制**，开发与重构时不得引入或恢复类似的硬性数量上限校验。

## 运行与部署

```bash
# 方式 A·本地（双终端或单端口）
.venv/Scripts/python -m uvicorn backend.main:app --port 8000   # 浏览器开 127.0.0.1:8000
# 方式 B·容器化
docker compose up --build -d
```

演示账号：specialist / 123456 · admin / admin123（生产部署前必须改，
并设置独立 AUTH_SECRET）。

## 协作模式（历史约定）

架构/验收 AI（WorkBuddy/Claude）出任务卡与验收存档，实现 AI（Gemini/Codex）按卡编码，
用户实测驱动；一卡一存档（一卡一 commit）。`.workbuddy/` 是 WorkBuddy 私有记忆
（不入库），本文件 + 仓库文档才是所有 agent 的公共事实源。
