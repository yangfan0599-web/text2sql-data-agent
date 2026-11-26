# text2sql-data-agent

> 一个用于探索 **Text2SQL / Data Agent** 的最小原型：自然语言问题 → LLM 生成 SQL → 只读沙箱执行 → 回收结果。
> Text2SQL 部分由命令行实验 `src/text2sql.py` 承担；`src/main.py` 的 `/ask` 只是最小 LLM 链路（聊天 → JSON），暂未接入查询执行。
> 当前定位是 **原型与实验**，不是可交付产品。已完成与规划中的能力在下方明确区分。

[![Python](https://img.shields.io/badge/python-3.11%2B-blue)](#快速开始)
[![Status](https://img.shields.io/badge/status-prototype-orange)](#已实现-vs-规划中)

---

## 这个项目想回答的问题

让大模型把"昨天二次元类目有多少篇新文章"变成一条能跑的 SQL，难点是什么？

直觉答案是"模型不知道表长什么样"，所以把建表语句（DDL）塞进 Prompt 就行了——这叫 **Schema 注入**。
但实测下来，Schema 注入只解决了第一层问题。这个仓库用一组对照实验把边界打出来：

> **Schema 注入解决"有什么表"，解决不了"怎么算"。**
> 时间口径（"最近7天"含不含今天）、指标定义、SQL 方言——这些必须显式定义，不能靠模型推断。

## 已实现 vs 规划中

| 能力 | 状态 | 说明 |
|---|---|---|
| 最小 LLM 链路（FastAPI `/ask`） | ✅ 已实现 | 验证请求 → 读配置 → 调模型 → 返回 JSON |
| Prompt 结构化输出与兜底清洗 | ✅ 已实现 | `temperature=0`、代码块剥离、异常降级 |
| 四版 Prompt 对照实验（V1~V4） | ✅ 已实现 | 16 次生成，命令可重跑，每次输出存档到 `docs/results/`，见 [`docs/实验记录.md`](docs/实验记录.md) |
| 生成 SQL 的只读沙箱执行 | ✅ 已实现 | 语句白名单 + 只读连接 + authorizer + 步数/长度上限 |
| 单元测试 | ✅ 已实现 | 23 个离线用例，不依赖网络与密钥 |
| 配置化语义层（口径按需检索） | ⬜ 规划中 | 当前口径硬写在 Prompt 里，已验证有膨胀上限 |
| Function Calling 循环 | ⬜ 规划中 | 让模型自己决定何时调用查询工具 |
| 多轮追问 / 指代消解 | ⬜ 规划中 | — |
| 评测集与准确率指标 | ⬜ 规划中 | 目前只有可执行性检查，没有语义正确率 |
| Web 界面 / 在线演示 | ⬜ 规划中 | 当前只提供 API 与命令行实验 |

## 实验结论（有真实输出支撑）

同一组 4 个问题、同一份表结构，只改 Prompt，共 16 次生成，**只有 6 条 SQL 能执行通过**：

| 版本 | 通过 | 观察到的问题 |
|---|---|---|
| **V1** 裸奔 | 0/4 | 编造表名（`articles` / `posts` / `dwd_content`），SQL 里混入中文解释，方言随机 |
| **V2** 注入 Schema | 1/4 | 表名、字段名对了；但时间函数用 MySQL 的 `DATE_SUB(... INTERVAL ...)`，SQLite 直接报语法错 |
| **V3** Schema + 约束 | 1/4 | 安全约束生效（有 LIMIT、不写库）；时间方言仍错——约束没有解决"怎么算" |
| **V4** + 口径规范 | 4/4 | 把方言和口径写成规则后全部跑通，"最近7天"确实是 7 行 |

> 数字直接由结果文件汇总生成，不是手抄。完整表格见 [`docs/results/`](docs/results/)。
> 模型输出不保证逐字一致（即使 `temperature=0`），不同次运行的具体 SQL 会有差异；本仓库归档每次运行的原始结果。

一个具体对照（问题 2「最近7天每天的发文量趋势」）：

```sql
-- V2：逻辑对，方言错 → 执行失败 near "6": syntax error
WHERE dt >= DATE_SUB(CURRENT_DATE, INTERVAL 6 DAY)

-- V4：同一份表结构，唯一差别是 Prompt 里写死了方言和口径 → 跑通，返回 7 行
WHERE dt >= date('now', '-6 day') AND dt <= date('now')
```

**三点结论**（也是后续路线的动机）：

1. **Schema 解决"有什么"，口径解决"怎么算"**——两者是不同层次的问题。
2. **"执行通过"不等于"业务正确"**。本仓库只能自动判定前者；口径错误（比如算成 8 天）需要人工核对。
3. **把口径硬写进 Prompt 有天花板**：V4 的 Prompt 比 V3 长约 27%（相对 V2 约 47%），已经明显开始膨胀；
   真实数仓有几百个指标、几十种时间口径，不可能全塞进去 → 需要配置化语义层 + 按需检索。

完整原始输出（每条 SQL + 错误信息）：[`docs/results/`](docs/results)。

## 快速开始

需要 Python 3.11+（本项目在 3.14 上验证）。

```powershell
git clone <this-repo>
cd text2sql-data-agent

py -m venv venv
venv\Scripts\activate          # macOS/Linux: source venv/bin/activate
pip install -r requirements.txt

# 配置模型（OpenAI 兼容接口，示例用 DeepSeek）
copy .env.example .env         # macOS/Linux: cp .env.example .env
# 编辑 .env，填入你自己的 API_KEY / BASE_URL / MODEL

# 1) 生成模拟数仓数据（SQLite 单文件，可随时重建）
py src\init_db.py

# 2) 跑四版 Prompt 对比实验，结果写入 docs/results/
py src\text2sql.py

# 3) 只生成 SQL、不执行
py src\text2sql.py --no-run

# 4) 起最小 API
uvicorn main:app --app-dir src --reload
# 打开 http://127.0.0.1:8000/docs 调试 /ask
```

跑测试（完全离线，不需要密钥）：

```powershell
py -m unittest discover -s tests -v
```

## 目录结构

```
.
├── src/
│   ├── main.py        # FastAPI /ask：最小 LLM 链路
│   ├── prompts.py     # Prompt 五种调用模式实验（问答/摘要/分类/结构化/温度）
│   ├── text2sql.py    # 四版 Prompt 对比实验主程序
│   ├── sql_runner.py  # SQL 清洗 + 只读沙箱执行
│   ├── init_db.py     # 生成模拟数据
│   └── schema.sql     # 建表语句，同时作为塞进 Prompt 的"数据字典"
├── tests/             # 离线单元测试
└── docs/
    ├── 实验记录.md      # D2/D3 的结论与失败案例整理
    ├── 路线图.md        # 规划中的能力与设计思路
    └── results/        # 每次实验的原始输出（md + json）
```

## 数据说明

`schema.sql` 是**参照内容社区业务场景构造的模拟数仓**（`dwd_article` / `dwd_author` / `dwd_interaction` / `dim_cate`），字段命名遵循常见数仓习惯（`dwd_`/`dim_` 前缀 + `dt` 分区），并刻意埋了几个真实场景常见的坑：

| 表 | 埋的坑 |
|---|---|
| `dwd_article` | 类目字段叫 `cate_name`，模型容易写成 `category` |
| `dwd_author` | `is_active` 是 0/1 整数，模型容易写成 `'Y'/'N'` |
| `dwd_interaction` | `dt` 是互动发生时间，与 `dwd_article.dt`（发布时间）**同名不同义** |
| `dim_cate` | 只有这张用 `dim_` 前缀，命名不一致（当前 4 个实验问题没有用到它） |

数据全部由程序随机生成（固定随机种子，可复现分布形状；`dt` 取自运行当天，因此不同日期生成的具体日期不同），不包含任何真实业务数据。

## 设计取舍

- **`temperature=0`**：生成 SQL 要稳定可复现，不能有随机性（注：服务端仍不保证跨请求完全一致）。
- **不信任模型输出**：代码块、前置解释语、多余分号都在 `clean_sql` 里清洗；解析失败不抛给用户，而是记录为失败项。
- **执行必须是只读的**，三层防御：语句白名单（只允许 `SELECT`/`WITH`）→ SQLite `mode=ro` → authorizer 回调拒绝除读以外的一切操作。
  另有步数预算（默认 500 万步）防死循环，以及单行 10MB 长度上限防内存失控。
- **资源路径基于 `__file__`**：`schema.sql` / 数据库不依赖当前工作目录，任何目录下都能跑。

## 已知局限

- 只做了 4 个问题、16 次生成，样本量不足以支撑准确率结论。
- 只判断"能否执行"，**不判断业务口径是否正确**；SQLite 里的模拟数据也只覆盖 30 天。
- V1 的失败在本次归档里全部来自方言/语法错误（MySQL 的 `DATE_SUB ... INTERVAL`），
  不是解释文字导致的；但 V1 的输出确实会残留解释文字，属于另一类"输出不可信"的问题。
- `clean_sql` 只清洗前置解释语，模型把说明写在 SQL **后面**时会残留（V1 的输出里能看到）。
- 没有 Web UI，本地演示需要跑命令或看 `docs/results/` 的存档。

这些局限本身就是下一步要解决的问题，见 [`docs/路线图.md`](docs/路线图.md)。
