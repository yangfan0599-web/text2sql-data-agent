-- 仿内容社区数仓的样例表结构
-- 用途：这份 DDL 会作为"数据字典"塞进 Prompt，让模型知道表长什么样
-- 注意：字段名和命名规范刻意贴近真实数仓习惯（dwd_/dim_ 前缀、dt 分区）

-- ============================================================
-- 表 1：dwd_article —— 文章明细表（事实表）
-- 核心用途：统计发文量
-- 埋的坑：类目字段叫 cate_name，模型容易写成 category / cate
-- ============================================================
CREATE TABLE dwd_article (
    article_id    TEXT,     -- 文章 ID
    dt            TEXT,     -- 分区日期，格式 'YYYY-MM-DD'，含义 = 文章发布时间
    author_id     TEXT,     -- 作者 ID
    cate_name     TEXT,     -- 类目名，如 '二次元' / '摄影' / '同人' / '游戏'
    content_type  TEXT,     -- 内容类型，取值 '图文' 或 '视频'
    publish_time  TEXT      -- 发布时刻，格式 'YYYY-MM-DD HH:MM:SS'
);

-- ============================================================
-- 表 2：dwd_author —— 作者维表
-- 核心用途：统计活跃作者数
-- 埋的坑：is_active 是 0/1 整数，模型容易写成 'Y'/'N' 或 True/False
-- ============================================================
CREATE TABLE dwd_author (
    author_id     TEXT,     -- 作者 ID
    author_name   TEXT,     -- 作者昵称
    reg_date      TEXT,     -- 注册日期 'YYYY-MM-DD'
    cate_name     TEXT,     -- 主攻类目
    is_active     INTEGER   -- 是否活跃：1 = 活跃，0 = 不活跃
);

-- ============================================================
-- 表 3：dwd_interaction —— 互动表
-- 核心用途：算互动量、热度、互动率
-- 埋的坑：这里的 dt 是"互动发生时间"，与 dwd_article.dt 语义不同！
--        同名不同义，模型极容易搞混
-- ============================================================
CREATE TABLE dwd_interaction (
    article_id    TEXT,     -- 文章 ID，关联 dwd_article.article_id
    dt            TEXT,     -- 分区日期 'YYYY-MM-DD'，含义 = 互动发生时间
    like_cnt      INTEGER,  -- 当日点赞数
    comment_cnt   INTEGER,  -- 当日评论数
    collect_cnt   INTEGER   -- 当日收藏数
);

-- ============================================================
-- 表 4：dim_cate —— 类目维表
-- 核心用途：类目层级下钻
-- 埋的坑：这张用 dim_ 前缀，其余用 dwd_，模型可能困惑命名不一致
-- ============================================================
CREATE TABLE dim_cate (
    cate_id       TEXT,     -- 类目 ID
    cate_name     TEXT,     -- 类目名
    parent_cate   TEXT      -- 上级类目名，顶层类目此字段为空
);
