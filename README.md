# Contract-Review-Agent

第三方合同风险审查 Agent —— 数据零依赖、开箱即用的企业法务 AI 初审工具。

核心机制：**红线判断由确定性规则引擎完成（零 token、可复现），大模型只负责条款语义抽取与修改建议生成，且每条结论必须通过原文 quote 溯源校验。**

## 架构（五层）

```
⑤ 应用层      Streamlit 审查工作台 / Word 报告导出 / 规则管理
④ Agent层     单 Agent 多角色状态机（orchestrator）：解析→切分→规则→LLM→质检→报告
③ 确定性引擎   规则引擎（15条红线）· 金额一致性校验
② 模型网关     llm_gateway（配置驱动，demo=云端API / prod=私有化，一键切换）
① 数据层      config/rules.yaml · 法规库 · 审查历史 · 评测集
```

## 模块与分工

| 模块 | 文件 | 状态 | 实现方 |
|---|---|---|---|
| 共享数据结构 | `core/interfaces.py` | ✅ 已定稿 | — |
| 文档解析 | `core/parser.py` | 🔲 stub | Gemini-Flash (T1) |
| 条款切分 | `core/splitter.py` | 🔲 stub | Gemini-Pro (T2) |
| 规则引擎 | `core/rule_engine.py` | 🔲 stub | Gemini-Pro (T3) |
| 模型网关 | `core/llm_gateway.py` | 🔲 stub | Gemini-Flash (T5) |
| 溯源校验 | `core/quote_verifier.py` | 🔲 stub | Gemini-Pro (T6) |
| 状态机主循环 | `core/orchestrator.py` | 🔲 stub | Gemini-Pro (T4) |

stub 文件内的 docstring 与注释即实现规格，**接口签名不得修改**。

## 快速开始

```bash
pip install -r requirements.txt
python -m pytest tests/ -v        # 跑测试
python run_review.py <合同文件>    # 命令行审查（T4 完成后可用）
streamlit run app.py              # Web 工作台（W3）
```

## 排期

W1 确定性链路 → W2 LLM 接入与防幻觉 → W3 工作台 → W4 评测回归与上架。
KPI 三板斧：15 份盲测 100% 出报告 / 单份 <60s 且 <0.15 元 / 15 条红线召回率 ≥90%。
