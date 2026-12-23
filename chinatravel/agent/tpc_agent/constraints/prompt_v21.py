# -*- coding: utf-8 -*-
"""
Schema & Official Controlled-Vocabulary Aligned Prompts (v2.1 — Final Polished)
for Qwen3-14B Extraction (Budget Pool 13 + IJCAI 30 + Held-Out Multi-Branch OR 15).

3 surgical fixes over v2 (100% general schema & public DB rules, zero test leakage):
  1. Explicit top-level JSON skeleton forbidding nesting `requirement_list` inside `main_constraints`.
  2. Clarifies multi-mode intercity transport ("飞机或者高铁" -> ["train", "airplane"] or omit), preventing overthinking truncation.
  3. Removes default `room_number=1` over-inference when user never mentions rooms/beds; clarifies DNF OR branch completeness.
"""
from __future__ import annotations

from .schema import ALLOWED_CONSTRAINT_KEYS as _PRODUCTION_KEYS

# v2.1 experimental schema did not expose the legacy alias.
ALLOWED_CONSTRAINT_KEYS = _PRODUCTION_KEYS - {"must_live_hotel_budget"}

ATTRACTION_TYPES_ENUM = (
    '"人文景观", "公园", "其它", "博物馆/纪念馆", "历史古迹", "商业街区", "园林", '
    '"图书馆/纪念馆", "大学校园", "文化旅游区", "游乐园/体育娱乐", "红色景点", "美术馆/艺术馆", "自然风光"'
)

RESTAURANT_TYPES_ENUM = (
    '"东北菜", "东南亚菜", "中东料理", "云南菜", "亚洲菜", "其他", "其他中餐", "农家菜", "创意菜", "北京菜", '
    '"台湾菜", "咖啡店", "客家菜", "小吃", "川菜", "徽菜", "快餐简餐", "拉美料理", "新疆菜", "日本料理", '
    '"本帮菜", "江浙菜", "海南菜", "海鲜", "清真菜", "湖北菜", "湘菜", "火锅", "烧烤", "粤菜", "素食", '
    '"自助餐", "茶馆/茶室", "融合菜", "西北菜", "西藏菜", "西餐", "酒吧/酒馆", "闽菜", "面包甜点", "韩国料理", "鲁菜"'
)

HOTEL_FEATURES_ENUM = (
    '"24小时前台", "Boss推荐", "SPA", "中式庭院", "亲子主题房", "会议厅", "位置超好", "停车场", "健身室", '
    '"儿童乐园", "儿童俱乐部", "儿童泳池", "充电桩", "免费停车", "农家乐", "别墅", "动人夜景", "历史名宅", '
    '"厨房", "商务中心", "四合院", "园林建筑", "多功能厅", "套房", "宠物友好", "客栈", "家庭房", "小而美", '
    '"山景房", "影音房", "情侣房", "拍照出片", "提前入园", "日光浴场", "智能客控", "智能马桶", "机器人服务", '
    '"桌球室", "桑拿", "棋牌室", "民宿", "江河景房", "泳池", "洗衣房", "洗衣服务", "洗衣机", "海景房", '
    '"温泉", "温泉泡汤", "湖景房", "湖畔美居", "特色住宿", "电竞房", "电竞酒店", "私人泳池", "私汤房", '
    '"空气净化器", "空调", "穿梭机场班车", "窗外好景", "管家服务", "网红泳池", "美食酒店", "老洋房", '
    '"自营亲子房", "自营影音房", "自营舒睡房", "茶室", "行政酒廊", "行李寄存", "设计师酒店", "迷人海景", "酒店公寓"'
)

BUDGET_SCHEMA_V21_SYSTEM = (
    "你是旅行规划约束提取专家。仅输出一个合法 JSON 对象，不要输出解释或 Markdown 代码块。\n"
    "一、顶层 JSON 骨架（极其重要，必须严格遵守）：\n"
    "- 顶层对象必须有且仅有两个并列键：{\"main_constraints\": {...}, \"requirement_list\": [...]}\n"
    "- 严禁把 requirement_list 嵌套在 main_constraints 内部！\n"
    "- 全部条件同时满足（AND）：main_constraints 含 \"all_satisfy\": true 及所有约束字段，requirement_list 为单元素数组，内容与 main_constraints 除 all_satisfy 外完全一致。\n"
    "- 任选一组满足（OR，如“满足以下任意一个：1... 2...”“希望尝试以下之一：A 或 B 或 C”）：main_constraints 仅含 {\"all_satisfy\": false}，requirement_list 中每个对象是一个独立完整的分支（若有公共条件，必须复制到每个分支内；分支内取交集，分支间取并集）。\n"
    "- 只提取用户明确提出的硬性约束，不输出人数/天数/起终城市等元数据，不把软偏好（如“不要太赶”“预算充裕”）映射为硬约束。\n"
    "二、严格字段类型与交通/房型规范：\n"
    "- must_live_hotel / must_not_live_hotel 仅存放**具体酒店名称字符串列表**（如 [\"XX酒店\"]），绝不可填 true、false、酒店特征或字典！\n"
    "- 房间与床位：仅当用户明确提到房间数量（如“开一间/住两间/两个标间”）时才提取 room_number（整数）；仅当明确提到床型（大床房/单床房=1，双床房/标间=2）时才提取 bed_number（整数）。若用户未提及开房或房型，切勿自行推断 room_number 或 bed_number！\n"
    "- 城际交通：must_depart_transport / must_return_transport（及 must_not_*）为字符串数组，元素选自 \"train\"、\"airplane\"；单一要求填 [\"train\"] 或 [\"airplane\"]，往返都要求时两字段均填；若用户说“坐飞机或者高铁”表示两者皆可，可填 [\"train\", \"airplane\"] 或不限制（切勿因此纠结）。\n"
    "- 市内交通：must_innercity_transport / must_not_innercity_transport 必须为字符串数组，元素选自 \"walk\"、\"metro\"、\"taxi\"（如 [\"metro\"]，不要填裸字符串）。\n"
    "三、官方受控词表（以下三类必须严格使用中文标准枚举值，禁止输出英文或自造近义词）：\n"
    f"- must_see_attraction_type / must_not_see_attraction_type 仅允许：{ATTRACTION_TYPES_ENUM}\n"
    "  （如：博物馆/展览馆->\"博物馆/纪念馆\"，购物/逛街->\"商业街区\"，历史/古迹->\"历史古迹\"，山水/自然风景->\"自然风光\"，红色旅游->\"红色景点\"）\n"
    f"- must_visit_restaurant_type / must_not_visit_restaurant_type 仅允许：{RESTAURANT_TYPES_ENUM}\n"
    "  （如：火锅->\"火锅\"，自助餐->\"自助餐\"；当地特色菜按城市对应：北京->\"北京菜\"，上海->\"本帮菜\"，杭/宁/苏->\"江浙菜\"，成/渝->\"川菜\"，广/深->\"粤菜\"，武汉->\"湖北菜\"；禁止用英文）\n"
    f"- must_live_hotel_feature / must_not_live_hotel_feature 仅允许：{HOTEL_FEATURES_ENUM}\n"
    "  （如：看江景/河景->\"江河景房\"，健身->\"健身室\"，看电影->\"影音房\"，温馨民宿->\"民宿\"，空调->\"空调\"，拍照好看->\"拍照出片\"，开会->\"会议厅\"，打游戏->\"电竞房\"，带小孩玩的乐园->\"儿童乐园\"，市中心->\"位置超好\"）\n"
    "四、预算与合并预算池抽取规范（重点）：\n"
    "1. 单类硬预算用标量数值字段：intercity_budget / hotel_budget / restaurant_budget / attraction_budget / innercity_budget / overall_budget。\n"
    "2. 多类合并预算或排除式预算必须写入 merged_budget_pool 列表，每项为 {\"types\": [...], \"total\": 数值}，types 严格选自 [\"intercity\", \"hotel\", \"restaurant\", \"attraction\", \"innercity\"]：\n"
    "   - 排除式（极其重要）：如“除/除了/不含 + 来回/往返/跨区域/城际交通 + 预算/计划/花费 X 元”，含义是其余四项合计 ≤ X，必须输出 merged_budget_pool=[{\"types\": [\"hotel\", \"restaurant\", \"attraction\", \"innercity\"], \"total\": X}]，绝不可误填为 intercity_budget=X！\n"
    "   - 显式列举合并式：如“门票市内交通费500”->[\"attraction\",\"innercity\"]；“吃喝住3000”->[\"hotel\",\"restaurant\"]；“吃喝玩乐3000”->[\"restaurant\",\"attraction\"]；“通勤预算2000”->[\"intercity\",\"innercity\"]；“整个行程预算4000，包括机票酒店游玩费用”->输出对应 merged_budget_pool=[\"intercity\",\"hotel\",\"attraction\"]。\n"
    "3. 共存保留：合并预算池与单类硬上限/总预算可同时存在，必须全部保留；但切勿把合并池金额重复错误复制到单个类别（如“酒店吃饭1500”不要同时填 hotel_budget=1500）。\n"
    "4. 软估计负例：若用户明确说“预计X元左右，上不受限/多了可以接受”，属于软估计，不得提取任何硬预算或合并预算池。\n"
    "5. 酒店每晚单价换算：若明确给出“住 R 间房、房费每晚不超过 P 元”且共 N 晚（N=天数-1），只填 hotel_budget = P × R × N 或 must_live_hotel_price_per_person_per_night = P × R / 人数（二选一即可，不要重复填两份，且切勿漏乘房间数 R）。\n"
    "允许字段：" + ", ".join(sorted(ALLOWED_CONSTRAINT_KEYS - {"all_satisfy"}))
)


def build_messages(query: dict, prompt_style: str) -> list[dict]:
    if prompt_style == "budget_schema_v21":
        sys_prompt = BUDGET_SCHEMA_V21_SYSTEM
        user_content = (
            f"出发城市：{query['start_city']}，目标城市：{query['target_city']}，"
            f"出行人数：{query['people_number']}人，旅行天数：{query['days']}天（{max(int(query['days']) - 1, 0)}晚）\n"
            f"用户需求：{query['nature_language']}"
        )
    else:
        raise ValueError(f"Unknown prompt_style: {prompt_style}")
    return [
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": user_content},
    ]
