"""
菜系→菜名映射词库
从餐馆数据库自动生成，包含所有城市餐馆的推荐菜品
"""

# 菜系→菜名列表的完整映射
import json
from pathlib import Path

with Path(__file__).with_name('cuisine_foods_from_db.json').open(encoding='utf-8') as f:
    CUISINE_FOODS_MAPPING = json.load(f)


def get_cuisine_food_mapping():
    """
    获取菜系→菜名映射字典
    
    返回：
    {
        "菜系名": ["菜名1", "菜名2", ...]
    }
    """
    return CUISINE_FOODS_MAPPING


def get_food_cuisine_mapping():
    """
    获取菜名→菜系映射字典（反向映射）
    
    返回：
    {
        "菜名": ["菜系1", "菜系2", ...]
    }
    """
    food_to_cuisines = {}
    for cuisine, foods in CUISINE_FOODS_MAPPING.items():
        for food in foods:
            if food not in food_to_cuisines:
                food_to_cuisines[food] = []
            food_to_cuisines[food].append(cuisine)
    return food_to_cuisines


def resolve_food_to_cuisine(food_name, target_city, food_mapping=None):
    """
    将菜名映射到菜系，优先考虑目标城市的地方菜
    
    参数：
    - food_name: 菜名（如"西湖醋鱼"）
    - target_city: 目标城市（如"杭州"）
    - food_mapping: 菜名→菜系映射字典（可选，不传则自动生成）
    
    返回：菜系名称 或 None
    """
    if food_mapping is None:
        food_mapping = get_food_cuisine_mapping()
    
    if food_name not in food_mapping:
        return None
    
    cuisines = food_mapping[food_name]
    
    if len(cuisines) == 0:
        return None
    
    if len(cuisines) == 1:
        return cuisines[0]
    
    # 多个菜系，根据目标城市优先选择
    city_cuisine_priority = {
        "北京": "北京菜",
        "上海": "本帮菜",
        "杭州": "江浙菜",
        "南京": "江浙菜",
        "苏州": "江浙菜",
        "成都": "川菜",
        "重庆": "川菜",
        "广州": "粤菜",
        "深圳": "粤菜",
        "武汉": "湖北菜",
    }
    
    preferred_cuisine = city_cuisine_priority.get(target_city)
    if preferred_cuisine and preferred_cuisine in cuisines:
        return preferred_cuisine
    
    # 无优先级，返回第一个
    return cuisines[0]
