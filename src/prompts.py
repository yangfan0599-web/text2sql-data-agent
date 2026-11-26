"""
Prompt 调用模式实验：问答、摘要、分类、结构化输出、温度对比。

重点不在"能聊天"，而在让模型输出【程序能直接用的结构化数据】，
以及解析失败时怎么兜底。

运行方式：
    py src/prompts.py
"""

import json
import os
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

# 从项目根目录的 .env 读配置；没有 .env 也不报错，留给真正调用时再提示
BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR.parent / ".env")

MODEL = os.getenv("MODEL", "deepseek-chat")
_client = None


def get_client() -> OpenAI:
    """延迟创建客户端。

    原因：模块导入时不依赖密钥。否则 clone 下来的人只要 import 就会崩，
    也没办法在没配 .env 的机器上跑不调模型的单元测试。
    """
    global _client
    if _client is None:
        api_key = os.getenv("API_KEY")
        if not api_key:
            raise RuntimeError("未读取到 API_KEY，请在项目根目录创建 .env（参考 .env.example）")
        _client = OpenAI(api_key=api_key, base_url=os.getenv("BASE_URL"))
    return _client


# ============================================================
# 工具函数：一次性的"调模型"动作，避免每个任务重复写一遍
# ============================================================
def chat(system: str, user: str, temperature: float = 0.0, json_mode: bool = False) -> str:
    """
    问题：每个任务都要写一遍 client.chat.completions.create(...)，重复且容易写错。
    解决：包一层。以后只管传 system 和 user，细节不用管。

    参数说明：
        system      : 角色设定（岗位说明书），同一类任务固定不变
        user        : 这一次的具体需求，每次换
        temperature : 温度。默认 0 = 要稳定、可复现。生成 JSON/SQL 时必须是 0
        json_mode   : 是否开启 API 的 JSON 模式（三层保险的第 3 层）
    """
    kwargs = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": temperature,
    }
    # 第 3 层保险：从模型层面强制输出 JSON 对象
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}

    resp = get_client().chat.completions.create(**kwargs)
    return resp.choices[0].message.content


def safe_json(text: str) -> dict | None:
    """
    问题：就算加了三层保险，模型偶尔还是会输出脏东西
          （比如前面加一句"好的，结果是："，或者包一层 ```json 代码块）。
          直接 json.loads() 会崩。
    解决：兜底 —— 先直接解析；失败则从文本里"抠"出最外层的 { ... } 再解析。
          还失败就返回 None，让调用方决定怎么办（重试 or 报错）。

    【这是个重要设计思路：不要相信模型的输出，永远兜底。】
    """
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # 退一步：找第一个 { 和最后一个 }，把中间那段抠出来再试
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            pass

    return None


# ============================================================
# 任务 1：问答
# ============================================================
def task_qa():
    """
    问题：最基础的用法 —— 问一句答一句。
    要点：system 设定"你是数据领域助手"，让回答聚焦在这个领域。
    """
    answer = chat(
        system="你是一个数据领域助手，回答简洁准确，不超过三句话。",
        user="什么是数据仓库？",
    )
    print("【任务1 问答】")
    print(answer)
    print()


# ============================================================
# 任务 2：摘要
# ============================================================
def task_summarize():
    """
    问题：长文本要压缩成短摘要。
    要点：在 user 里明确"输出多少字、要哪些要素"，否则模型自由发挥。
    """
    long_text = """
    某内容社区昨日共产生文章 12.8 万篇，其中图文类 9.2 万篇，视频类 3.6 万篇。
    按品类看，二次元类目发文 4.1 万篇位居第一，占比 32%；摄影类目 2.7 万篇，
    占比 21%；同人类目 2.2 万篇，占比 17%。与上周同期相比，整体发文量增长 8.3%，
    其中视频类目增长最快，达到 15.2%。活跃作者数 3.4 万人，环比增长 2.1%。
    """

    summary = chat(
        system="你是一个数据分析助手，擅长把数据描述压缩成要点。",
        user=f"把下面这段数据描述总结成不超过 50 字的摘要，只保留最关键的结论：\n{long_text}",
    )
    print("【任务2 摘要】")
    print(summary)
    print()


# ============================================================
# 任务 3：分类
# ============================================================
def task_classify():
    """
    问题：把文本归到固定几个类别里。
    要点：类别必须【明确列在 prompt 里】，否则模型会自己发明类别。
          这是个真实教训 —— 你不说有哪些选项，它就自由发挥。
    """
    categories = ["二次元", "摄影", "同人", "游戏"]
    text = "今天拍了一组胶片风格的人像，后期调了下色调，感觉氛围感很强。"

    result = chat(
        system=(
            "你是内容分类器。只能输出给定的类别名，不要输出任何其他文字。"
            f"可选类别：{'、'.join(categories)}"
        ),
        user=text,
    )
    print("【任务3 分类】")
    print(f"原文：{text}")
    print(f"分类结果：{result}")
    print()


# ============================================================
# 任务 4：结构化输出（今天最重要）
# ============================================================
def task_structured():
    """
    问题：把一句自然语言问数，转成程序能用的 JSON。
          这是 Text2SQL 的地基 —— 必须做稳。
    做法：三层保险全开
          ① system 里强调只能输出 JSON
          ② 给一个示例（Few-shot），让模型模仿格式
          ③ json_mode=True 开启 API 强制
    并配合 safe_json() 兜底。
    """
    system_prompt = """你是一个数据分析助手，负责把用户的自然语言问题解析成结构化查询意图。

只输出 JSON，不要输出任何解释文字、不要用 markdown 代码块包裹。

输出格式固定为：
{
  "metric": "要统计的指标",
  "dimension": "分组维度，没有则为空字符串",
  "time_range": "时间范围，没有则为空字符串",
  "filters": ["筛选条件列表，没有则为空数组"]
}

示例：
输入：上周各类目的发文量
输出：{"metric": "发文量", "dimension": "类目", "time_range": "上周", "filters": []}
"""

    questions = [
        "昨天二次元类目有多少篇新文章？",
        "最近7天每天的发文量趋势",
        "统计一下摄影类目的活跃作者数",
    ]

    print("【任务4 结构化输出】")
    for q in questions:
        raw = chat(system=system_prompt, user=q, temperature=0.0, json_mode=True)
        parsed = safe_json(raw)
        if parsed is None:
            # 兜底：解析失败时不崩，而是明确报出来
            print(f"输入：{q}")
            print(f"  ⚠️ 解析失败，原始输出：{raw}")
        else:
            print(f"输入：{q}")
            print(f"  解析成功：{parsed}")
    print()


# ============================================================
# 对比实验：温度对结果稳定性的影响
# ============================================================
def compare_temperature():
    """
    问题：怎么直观看到 temperature 的作用？
    做法：同一个问题，分别用 0 和 1.5 各问两次，看结果是否一致。
    预期：temp=0 的两次回答基本一致；temp=1.5 的两次差别明显。
    """
    q = "给这个内容社区想一个活动名称"
    print("【对比实验：温度的影响】")
    for temp in (0.0, 1.5):
        print(f"  temperature={temp}")
        for i in range(2):
            ans = chat(system="你是活动策划。", user=q, temperature=temp)
            print(f"    第{i + 1}次：{ans.strip()[:60]}")
    print()


if __name__ == "__main__":
    task_qa()
    task_summarize()
    task_classify()
    task_structured()
    compare_temperature()
