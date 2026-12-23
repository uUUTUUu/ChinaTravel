"""Prompt construction independent of orchestration and model backend."""
from .legacy_prompt import build_legacy_prompt
from .prompt_v21 import build_messages as build_v21_messages

INVARIANTS = """
【最高优先级：实体名称保真与确定性映射】
1. 明确指定的具体景点（例如“想看黄鹤楼”），必须保留原文实体名称：must_see_attraction:["黄鹤楼"]；不能仅输出 must_see_attraction_type:["历史古迹"]，也不要额外推导类别约束。用户另外明确要求一种景点类别时才单独输出类别。“不去某景点”是具体负向名称约束。
2. “当地的特色菜/当地特色菜/本地美食”不是“其他中餐”。以结构化目标城市为准映射本地菜系；武汉对应湖北菜。如果用户明确指定了菜系或小吃等类别，保留该明确要求。
3. 明确的单一城际交通方式且未单独区分返程时按既有往返语义补全；如果明确区分去程和返程，不能覆盖。
4. OR 的选项必须独立：不把某一分支的实体、菜系或交通条件传播到其他分支。
"""

def build_constraint_messages(query, profile="v2.1"):
    if profile == "v2.1":
        messages = build_v21_messages(query, "budget_schema_v21")
        return [dict(m, content=m["content"] + "\n" + INVARIANTS) if m["role"] == "system" else m for m in messages]
    if profile == "legacy":
        return [{"role": "user", "content": build_legacy_prompt(query) + "\n" + INVARIANTS}]
    raise ValueError("Unknown constraint prompt profile: " + str(profile))

def generate_constraints(llm, query, profile):
    messages = build_constraint_messages(query, profile)
    if hasattr(llm, "generate_messages"):
        return llm.generate_messages(messages, json_mode=True)
    return llm.generate("\n\n".join(m["content"] for m in messages), json_mode=True)
