"""Pure, conservative repairs based on query evidence (no LLM / solver imports).

Entity linking handles aliases later. Here we only recover a positively requested
exact catalog name and remove unsupported category generalizations. OR branches
are deliberately not globally repaired without branch-local evidence.
"""
from copy import deepcopy
import re

CITY_CUISINE_MAP = {
    "北京": "北京菜", "上海": "本帮菜", "杭州": "江浙菜", "南京": "江浙菜",
    "苏州": "江浙菜", "成都": "川菜", "重庆": "川菜", "广州": "粤菜",
    "深圳": "粤菜", "武汉": "湖北菜", "长沙": "湘菜",
}
_CITY_ALIASES = dict(zip(
    ("beijing", "shanghai", "hangzhou", "nanjing", "suzhou", "chengdu", "chongqing", "guangzhou", "shenzhen", "wuhan", "changsha"),
    CITY_CUISINE_MAP,
))
_LOCAL_FOOD = re.compile(r"(?:当地|本地|地方)(?:的)?(?:特色(?:菜肴|菜|美食)|美食|菜(?:肴|系)?|风味菜)|特色美食")
_LOCAL_BARE = re.compile(r"(?:品尝|尝尝|体验|吃|尝试)(?:一下|一些|点)?(?:当地|本地|地方)(?:的)?特色(?=$|[，。；,;！!])")
_NEGATIVE = re.compile(r"不(?:想|要|去|看|吃|尝试|参观|游览|打卡|喜欢|需要)|避免|拒绝|禁止|别(?:去|看|吃)|无需|不能|不必")
_OR = re.compile(r"任意(?:一|[个项])|任选|满足其一|以下之一|下列之一|其中之一|二选一|或者|或是|或")
_SPLIT = re.compile(r"[，,。；;！？!?\n]")
_VISIT_PREFIX = re.compile(r"(?:参观|游览|打卡|游玩|欣赏|看看|去|逛|看)(?:一下|一趟|一去|一看)?\s*$")
_TYPES = {
    "历史古迹": ("历史古迹", "历史景点", "历史遗迹", "历史遗址", "历史文化遗产", "历史文化", "历史底蕴", "历史人文", "名胜古迹", "古代遗迹", "古迹"),
    "人文景观": ("人文景观", "人文景点", "人文风光"),
    "公园": ("公园", "园林"),
    "自然风光": ("自然风光", "自然风景", "自然景观", "山水风光"),
    "博物馆/纪念馆": ("博物馆", "纪念馆", "展览馆"),
    "商业街区": ("商业街区", "商业街", "购物", "逛街"),
    "游乐园/体育娱乐": ("游乐园", "体育娱乐", "主题乐园", "游乐场"),
    "红色景点": ("红色景点", "红色旅游", "革命遗址"),
    "大学校园": ("大学校园", "校园"),
    "文化旅游区": ("文化旅游区", "文化景区", "文化旅游"),
}

def normalize_city(city):
    city = str(city or "").strip()
    if city.endswith("市"):
        city = city[:-1]
    return _CITY_ALIASES.get(city.lower(), city)


def has_local_food_intent(text):
    # Require a non-negated food phrase. Do not infer local cuisine just from
    # the target city or a vague generic restaurant request.
    for clause in _SPLIT.split(text):
        for match in list(_LOCAL_FOOD.finditer(clause)) + list(_LOCAL_BARE.finditer(clause)):
            if _NEGATIVE.search(clause[:match.start()] + match.group(0)):
                continue
            # Explicit local snacks/hotpot are category constraints, not a
            # generic request for a local cuisine. Leave them to extraction.
            suffix = clause[match.end():]
            if suffix.startswith(("小吃", "火锅", "烧烤", "甜点", "快餐")):
                continue
            return True
    return False


def _str_list(value):
    return [x for x in value if isinstance(x, str) and x] if isinstance(value, list) else ([value] if isinstance(value, str) and value else [])


def positive_exact_attractions(text, names):
    """Detect whole, positively requested catalog names, conservatively."""
    matches = []
    for name in sorted(set(n for n in names if isinstance(n, str) and len(n) >= 2), key=lambda n: (-len(n), n)):
        for clause in _SPLIT.split(text):
            for match in re.finditer(re.escape(name), clause):
                prefix, suffix = clause[:match.start()], clause[match.end():]
                if not _VISIT_PREFIX.search(prefix) or _NEGATIVE.search(prefix):
                    continue
                if re.match(r"(?:这样|这类|之类|类型|一类|附近|周边)", suffix):
                    continue
                if any(name in known for known in matches):
                    continue
                matches.append(name)
    return matches


def repair_constraints(main, branches, query, attraction_names=()):
    """Repair only evidenced fields, synchronize AND main/branch, preserve OR.

    Returns copies. No labels or official DSL are read, and no unknown entity
    is invented. Existing unmentioned types outside the recognized alias set
    are kept rather than guessed; broader coverage belongs in regression tests.
    """
    main, branches = deepcopy(main), deepcopy(branches)
    if not isinstance(main, dict) or not isinstance(branches, list):
        return main, branches
    text = str(query.get("nature_language") or "")
    if main.get("all_satisfy") is False or len(branches) > 1 or _OR.search(text):
        return main, branches
    if branches and not isinstance(branches[0], dict):
        return main, branches
    previous = branches[0] if branches else {}
    updates = {}
    removed = set()
    names = positive_exact_attractions(text, attraction_names)
    if names:
        existing = _str_list(main.get("must_see_attraction", previous.get("must_see_attraction")))
        denied = set(_str_list(main.get("must_not_see_attraction", previous.get("must_not_see_attraction"))))
        names = [n for n in names if n not in denied]
        wanted = list(dict.fromkeys(existing + names))
        if names and (wanted != existing or main.get("must_see_attraction") != wanted or previous.get("must_see_attraction") != wanted):
            updates["must_see_attraction"] = wanted
        # Do not mistake a type word inside the entity's proper name as its
        # own independent category preference (e.g., 中山公园).
        type_context = text
        for n in names:
            type_context = type_context.replace(n, "")
        old = _str_list(main.get("must_see_attraction_type", previous.get("must_see_attraction_type")))
        kept = [t for t in old if t not in _TYPES or any(alias in type_context for alias in _TYPES[t])]
        if names and kept != old:
            if kept:
                updates["must_see_attraction_type"] = kept
            else:
                removed.add("must_see_attraction_type")
    cuisine = CITY_CUISINE_MAP.get(normalize_city(query.get("target_city")))
    if cuisine and has_local_food_intent(text):
        denied = set(_str_list(main.get("must_not_visit_restaurant_type", previous.get("must_not_visit_restaurant_type"))))
        if cuisine not in denied:
            old = _str_list(main.get("must_visit_restaurant_type", previous.get("must_visit_restaurant_type")))
            # Remove generic/wrong inferred local categories, but preserve other
            # explicit cuisines and specialized preferences independently.
            local = set(CITY_CUISINE_MAP.values()) | {"其他中餐"}
            kept = [t for t in old if t not in local or t in text]
            values = list(dict.fromkeys(kept + [cuisine]))
            if main.get("must_visit_restaurant_type") != values or previous.get("must_visit_restaurant_type") != values:
                updates["must_visit_restaurant_type"] = values
    if not updates and not removed:
        return main, branches
    if not branches:
        branches = [dict(main)]
    for key in removed:
        main.pop(key, None)
        branches[0].pop(key, None)
    for key, value in updates.items():
        main[key] = deepcopy(value)
        branches[0][key] = deepcopy(value)
    print(f"[Deterministic repair] set={updates}, remove={sorted(removed)}")
    return main, branches
