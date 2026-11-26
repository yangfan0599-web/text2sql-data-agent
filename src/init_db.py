"""
生成模拟数据，写入 SQLite 数据库 analytics.db。

为什么要这个文件？
    生成 SQL 的实验要能"真的执行"，就必须有真数据；
    只有建表语句没有数据，只能看语法对不对，看不到结果对不对。
    所以先建表 + 造数据。

为什么用 SQLite？
    单文件数据库，不用装服务、不用配账号，删掉 analytics.db 就重来。

运行：
    py src/init_db.py
"""

import os
import random
import sqlite3
from datetime import date, datetime, timedelta

from sql_runner import DB_PATH, SCHEMA_PATH

# ------------------------------------------------------------
# 基础设定：造数据用的取值范围
# ------------------------------------------------------------
CATEGORIES = ["二次元", "摄影", "同人", "游戏"]

# 类目层级：用于 dim_cate 表（顶层类目 + 子类目）
CATE_TREE = {
    "二次元": ["动漫", "漫画"],
    "摄影": ["人像摄影", "风光摄影"],
    "同人": ["同人小说", "同人绘画"],
    "游戏": ["手游", "端游"],
}

# 造多少天的数据。取 30 天，够支撑"最近7天""上周"这类时间范围的查询
DAYS = 30
N_ARTICLES = 2000  # 文章数
N_AUTHORS = 400  # 作者数


def build_connect():
    """连数据库。删掉旧文件，保证每次跑都是干净的数据。"""
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)
    conn = sqlite3.connect(DB_PATH)
    return conn


def create_tables(conn):
    """
    建表。
    问题：建表语句写在 schema.sql 里，Python 怎么用？
    解法：读文件内容，一次 execute 执行多条语句。
    【注意：这份 schema.sql 后面会原样塞进 Prompt，一物两用】
    """
    with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
        schema_sql = f.read()

    # executescript 可以一次执行多条用分号分隔的 SQL
    conn.executescript(schema_sql)
    conn.commit()
    print(f"✅ 建表完成，来自 {SCHEMA_PATH}")


def gen_authors():
    """
    生成作者数据。
    注意 is_active 用 1/0 —— 这是 schema 里声明的 INTEGER 类型，
    也是我们故意埋的坑（模型容易写成 'Y'/'N'）。
    """
    authors = []
    for i in range(N_AUTHORS):
        author_id = f"u{i + 1:05d}"
        # 注册日期：过去 3 年内的随机一天
        reg = date(2023, 1, 1) + timedelta(days=random.randint(0, 1000))
        # 约 70% 的作者是活跃的
        is_active = 1 if random.random() < 0.7 else 0
        authors.append(
            (
                author_id,
                f"用户_{author_id[-4:]}",
                reg.isoformat(),
                random.choice(CATEGORIES),
                is_active,
            )
        )
    return authors


def gen_articles(author_ids):
    """
    生成文章数据。

    关键：让数据有"趋势"和"分布特征"，不是纯随机 ——
    否则你问"发文量趋势"时得到一条平线，看不出效果。
    """
    articles = []
    today = date.today()

    for i in range(N_ARTICLES):
        # 最近 30 天里挑一天，越近的日期发文越多（模拟增长趋势）
        days_ago = random.choices(
            range(DAYS),
            weights=[DAYS - d for d in range(DAYS)],  # 越近权重越大
        )[0]
        d = today - timedelta(days=days_ago)

        # 类目分布不均：二次元最多，游戏最少（模拟真实不均）
        cate = random.choices(
            CATEGORIES,
            weights=[40, 25, 22, 13],
        )[0]

        # 图文比视频多
        content_type = random.choices(["图文", "视频"], weights=[72, 28])[0]

        hour = random.randint(0, 23)
        minute = random.randint(0, 59)
        publish_time = f"{d.isoformat()} {hour:02d}:{minute:02d}:00"

        articles.append(
            (
                f"a{i + 1:06d}",
                d.isoformat(),
                random.choice(author_ids),
                cate,
                content_type,
                publish_time,
            )
        )
    return articles


def gen_interactions(articles):
    """
    生成互动数据。
    注意 dt 这里是"互动发生时间"，通常是文章发布后若干天。
    【这就是埋的坑：同名不同义的 dt】
    """
    interactions = []
    for art in articles:
        article_id, pub_dt = art[0], art[1]
        pub_date = date.fromisoformat(pub_dt)

        # 每篇文章有 0~3 天的互动记录（多数是发布当天和次日）
        for offset in range(random.randint(0, 3)):
            d = pub_date + timedelta(days=offset)
            if d > date.today():
                continue
            # 热度衰减：越晚的互动越少
            decay = max(1, 10 - offset * 3)
            interactions.append(
                (
                    article_id,
                    d.isoformat(),
                    random.randint(0, 50 * decay),
                    random.randint(0, 20 * decay),
                    random.randint(0, 15 * decay),
                )
            )
    return interactions


def gen_cates():
    """生成类目维表：顶层类目 + 子类目两层。"""
    cates = []
    idx = 1
    for top, children in CATE_TREE.items():
        # 顶层类目：parent_cate 为空字符串
        cates.append((f"c{idx:03d}", top, ""))
        idx += 1
        for child in children:
            cates.append((f"c{idx:03d}", child, top))
            idx += 1
    return cates


def main():
    random.seed(42)  # 固定随机种子 —— 每次跑生成的数据完全一样，方便复现问题

    conn = build_connect()
    create_tables(conn)

    authors = gen_authors()
    articles = gen_articles([a[0] for a in authors])
    interactions = gen_interactions(articles)
    cates = gen_cates()

    conn.executemany("INSERT INTO dwd_author VALUES (?,?,?,?,?)", authors)
    conn.executemany("INSERT INTO dwd_article VALUES (?,?,?,?,?,?)", articles)
    conn.executemany("INSERT INTO dwd_interaction VALUES (?,?,?,?,?)", interactions)
    conn.executemany("INSERT INTO dim_cate VALUES (?,?,?)", cates)
    conn.commit()

    # 打印各表行数，确认数据写进去了
    print(f"✅ dwd_author      {len(authors):>6} 行")
    print(f"✅ dwd_article     {len(articles):>6} 行")
    print(f"✅ dwd_interaction {len(interactions):>6} 行")
    print(f"✅ dim_cate        {len(cates):>6} 行")

    # 顺便做个抽样验证，确认数据长得对
    print("\n--- 抽样检查 dwd_article 前 3 行 ---")
    for row in conn.execute("SELECT * FROM dwd_article LIMIT 3"):
        print("  ", row)

    print("\n--- 抽样检查：数据日期范围 ---")
    row = conn.execute("SELECT MIN(dt), MAX(dt) FROM dwd_article").fetchone()
    print(f"   文章 dt 从 {row[0]} 到 {row[1]}")

    conn.close()
    print(f"\n数据库已生成：{os.path.abspath(DB_PATH)}")


if __name__ == "__main__":
    main()
