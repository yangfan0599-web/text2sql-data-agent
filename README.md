# text2sql-data-agent

[![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

> 一个**可运行**的问数 Data Agent：自然语言问题 → 检索指标口径 → 生成只读 SQL → 沙箱执行 → 给出结论并可多轮追问。
> 数据是程序生成的模拟数仓，不包含任何真实业务数据；没有 API key 也能以回放模式完整体验。

---

## 它能做什么

打开页面问「最近 7 天各品类发文量」，Agent 会：

```
1. search_metrics("最近7天 发文量 品类")   → 取回口径定义（时间范围 / 指标表达式 / 维度字段）
2. query_database(SELECT cate_name, COUNT(*) ...) → 只读沙箱执行
3. submit_answer(结论 + 支撑 SQL)          → 页面展示 SQL、结果表、结论
   追问「那互动量呢」                      → 继承上轮的时间与维度，只换指标
```

这不是「一次 Prompt 出一段文字」，而是模型在工具之间自己决策、代码在边界上强制执行。

## 演示

![Text2SQL DataAgent 演示](assets/demo.png)

打开 `/?demo=1` 会自动执行第一个预置问题；没有 API key 也能看到完整的工具调用与真实查询结果。

## 架构

```
浏览器（web/index.html，原生 JS）
   │ POST /api/chat
   ▼
FastAPI (src/app.py) ── SessionStore（多轮上下文，30 分钟过期）
   │
   ▼
AgentLoop (src/agent.py)  ← 最多 8 轮工具调用
   ├─ search_metrics   → 语义层 YAML 检索（只给相关的 2~3 条口径）
   ├─ describe_table   → schema.sql 解析出的表结构
   ├─ query_database   → 白名单 + 单语句 + 强制 LIMIT + 只读沙箱
   └─ submit_answer    → 声明结论与支撑 SQL，绑定真实查询结果
```

### 为什么用「提交答案」而不是直接结束

模型通常会执行多条查询（探索 → 汇总）。如果只取最后一条，会得出错误结论；
`submit_answer` 要求模型显式声明**哪条 SQL 支撑这个结论**，
且该 SQL 必须真的执行过——声明了没执行过的 SQL，不会返回任何数据。

## 已经实现 vs 规划中

| 能力 | 状态 |
|---|---|
| 工具调用循环（3 个工具 + 提交答案契约） | ✅ |
| 配置化语义层（指标 / 时间口径 / 维度）+ 按问题检索 | ✅ |
| 多轮会话（继承时间与维度） | ✅ |
| 只读执行沙箱（白名单 / 只读连接 / authorizer / LIMIT / 步数与长度上限） | ✅ |
| 20 条评测集 + 四项指标 + 结果归档 | ✅ |
| 无密钥回放模式 | ✅ |
| 单页聊天界面（SQL + 结果表 + 结论） | ✅ |
| 意图路由（问数之外的元数据问答 / 拒答分类） | ⬜ 规划中 |
| SQL 生成后的静态自检与自动重试策略 | ⬜ 规划中 |
| 图表输出、Docker、公网部署 | ⬜ 规划中 |

## 评测结果

20 条问题（17 条可回答 + 3 条超范围），期望值由**人工编写的标准 SQL**计算，不经模型：

| 指标 | 数值 |
|---|---|
| 工具调用率 | 95% |
| 执行成功率 | 95% |
| 结果一致率（可回答问题） | 100%（17/17） |
| 拒答正确率（超范围问题） | 67%（2/3） |

完整明细与未通过项：[`docs/eval/`](docs/eval/)。

**未通过项也值得说清楚**：超范围问题「这个月的用户留存率怎么样」，
Agent 没有明确说明"数据不支持"，而是反复尝试查询直到耗完 8 轮，
最后返回的是"未能生成可执行查询"。评测把它记为失败——没有把"跑失败"当成"拒答正确"。
拒答判定本身是关键词启发式，换措辞会失真，这是已知局限。

## 快速开始

需要 Python 3.11+（在 3.14 上验证）。

```powershell
git clone <this-repo>
cd text2sql-data-agent

py -m venv venv
venv\Scripts\activate            # macOS/Linux: source venv/bin/activate
pip install -r requirements.txt

py src\init_db.py                # 生成模拟数仓（SQLite 单文件）

# 想用真实模型：复制配置并填 key；不填则自动进入回放模式
copy .env.example .env

uvicorn server:app --app-dir src --reload
# 打开 http://127.0.0.1:8000
```

**回放模式**：没有 `API_KEY` 时，页面顶部标注「回放模式」，
预置问题会走完整的工具调用与真实查询（只是结论文本来自录制）。
配置 key 后自动切换为实时模型，任意问题都可回答。

跑测试（完全离线，不需要密钥）：

```powershell
py -m unittest discover -s tests -v
```

跑评测（需要真实模型）：

```powershell
py scripts\evaluate.py --delay 1
```

## 语义层：口径不是写在 Prompt 里

```yaml
# config/metrics.yaml
- name: 活跃作者数
  aliases: [活跃作者, 活跃人数]
  table: dwd_author
  expr: COUNT(DISTINCT author_id)
  filters: [is_active = 1]
```

```yaml
# config/time_ranges.yaml
- name: 最近7天
  aliases: [近7天, 过去一周]
  expr: "dt >= date('now','-6 day') AND dt <= date('now')"
```

提问时按名称/别名检索，只把命中的 2~3 条注入上下文——这是四版 Prompt 实验
（见 [`docs/实验记录.md`](docs/实验记录.md)）得出的结论：口径全塞进 Prompt 会膨胀到出错。

## 安全边界在代码里

| 闸门 | 实现 |
|---|---|
| 只能查允许的表 | SQLite authorizer 在**编译期**校验表名，引号/子查询/逗号连接/CTE 都绕不过 |
| 只能读 | 只读连接 + authorizer 拒绝写入、PRAGMA、ATTACH、load_extension |
| 结果有上限 | 没有 LIMIT 自动补 `LIMIT 200`；已有 LIMIT 不重复添加 |
| 防死循环 | 默认 500 万步执行预算 |
| 防内存失控 | 单行 10MB 上限 |
| 结论可追溯 | `submit_answer` 必须绑定实际执行过的 SQL，否则不给结果 |

这些行为都有测试（`tests/test_tools.py`），不依赖模型自觉遵守提示词。

## 目录结构

```
src/
  server.py       # 服务入口：有 key 用真实模型，没有则回放
  app.py          # FastAPI：/api/chat、/api/health、/api/reset
  agent.py        # 工具调用循环 + submit_answer 契约
  tools.py        # search_metrics / describe_table / query_database
  semantic.py     # YAML 加载与口径检索
  llm.py          # OpenAI 兼容客户端
  replay.py       # 回放客户端
  session.py      # 多轮会话
  sql_runner.py   # 只读执行沙箱
  init_db.py      # 生成模拟数据
  schema.sql      # 建表语句 + 数据字典
  main.py         # 最小 LLM 链路（早期验证用，保留）
  prompts.py      # Prompt 调用模式实验
  text2sql.py     # 四版 Prompt 对照实验
config/           # 指标、时间口径、维度
web/index.html    # 单页界面
fixtures/         # 回放脚本
tests/            # 单元测试 + 评测集
scripts/evaluate.py
docs/             # 实验记录、路线图、评测与实验归档
```

## 已知局限

- 只支持这一套模拟数仓（4 张表、30 天数据），换真实库需要重写配置与元数据。
- 语义层用别名匹配，说法差异特别大时召回弱；没有做向量检索。
- 会话存内存，重启即丢；多进程部署需要换存储。
- 评测的结果比对基于「期望值落在某一行」，多行聚合类结论（如分日后求和）仍可能误判。
- 拒答判定是关键词启发式；超范围问题目前靠模型自行判断，没有做意图路由与工具调用熔断，
  模型可能反复尝试直到轮次耗尽（见上文 r03）。
- 模型输出不保证逐字一致（`temperature=0` 也一样），评测数字是**某一次运行**的结果，
  命令可重跑、原始记录已归档。
- 没有登录与限流，不适合直接公网暴露。

## 设计依据：四版 Prompt 实验

项目第一阶段的实验仍在仓库里（`src/text2sql.py`、`docs/实验记录.md`）：
同一份表结构、四个 Prompt 版本、16 次生成，只有 6 条能执行。
结论是 **Schema 注入解决「有什么表」，解决不了「怎么算」**，
所以有了现在的语义层与按需检索。

## License

MIT
