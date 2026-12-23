"""
城市消费数据映射模块
提供预计算的城市消费中位数数据（景点/餐厅/酒店）

设计模式参考: cuisine_food_mapping.py
数据来源: city_consumption_reference.json (通过 generate_city_consumption_data.py 生成)
"""

import json
import os

# 全局缓存（避免重复读取文件）
_CITY_CONSUMPTION_DATA = None


def get_city_consumption_data() -> dict:
    """
    获取所有城市的消费数据（懒加载+缓存）
    
    Returns:
        {
            'beijing': {
                'attraction': {'min': X, 'avg': Y, 'max': Z, 'median': M, ...},
                'restaurant': {'min': X, 'avg': Y, 'max': Z, 'median': M},
                'hotel': {'min': X, 'avg': Y, 'max': Z, 'median': M}
            },
            ...
        }
    """
    global _CITY_CONSUMPTION_DATA
    
    if _CITY_CONSUMPTION_DATA is not None:
        return _CITY_CONSUMPTION_DATA
    
    # 读取预计算的JSON文件
    json_path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        'city_consumption_reference.json'
    )
    
    try:
        with open(json_path, 'r', encoding='utf-8') as f:
            _CITY_CONSUMPTION_DATA = json.load(f)
        return _CITY_CONSUMPTION_DATA
    except FileNotFoundError:
        print(f"[城市消费数据] ⚠️ 文件未找到: {json_path}")
        print(f"[城市消费数据] 请运行: python chinatravel/agent/tpc_agent/generate_city_consumption_data.py")
        _CITY_CONSUMPTION_DATA = {}
        return {}
    except json.JSONDecodeError as e:
        print(f"[城市消费数据] ⚠️ JSON解析失败: {e}")
        _CITY_CONSUMPTION_DATA = {}
        return {}


def get_city_median_prices(city: str) -> dict:
    """
    获取指定城市的中位数价格
    
    Args:
        city: 城市名称（拼音，如 'beijing', 'shanghai'）
    
    Returns:
        {
            'attraction': int,  # 景点门票中位数（元）
            'restaurant': int,  # 餐厅人均中位数（元）
            'hotel': int        # 酒店每晚中位数（元）
        }
        
        如果城市不存在，返回空字典 {}
    """
    data = get_city_consumption_data()
    city_data = data.get(city, {})
    
    if not city_data:
        return {}
    
    return {
        'attraction': city_data.get('attraction', {}).get('median', 0),
        'restaurant': city_data.get('restaurant', {}).get('median', 0),
        'hotel': city_data.get('hotel', {}).get('median', 0)
    }


def get_city_price_range(city: str, poi_type: str) -> dict:
    """
    获取指定城市某类POI的价格范围
    
    Args:
        city: 城市名称（拼音）
        poi_type: POI类型 ('attraction', 'restaurant', 'hotel')
    
    Returns:
        {'min': X, 'avg': Y, 'max': Z, 'median': M}
        
        如果不存在，返回空字典 {}
    """
    data = get_city_consumption_data()
    city_data = data.get(city, {})
    
    return city_data.get(poi_type, {})


def get_attraction_free_rate(city: str) -> float:
    """
    获取城市的免费景点占比
    
    Args:
        city: 城市名称（拼音）
    
    Returns:
        免费景点占比（0.0-1.0），如果数据不存在返回0.5（保守估计）
    """
    data = get_city_consumption_data()
    city_data = data.get(city, {})
    attr_data = city_data.get('attraction', {})
    
    free_count = attr_data.get('free_count', 0)
    total_count = attr_data.get('total_count', 1)
    
    if total_count == 0:
        return 0.5  # 保守估计
    
    return free_count / total_count


# 🔧 中文城市名到拼音的映射（便于用户使用）
CITY_NAME_PINYIN = {
    '北京': 'beijing',
    '成都': 'chengdu',
    '重庆': 'chongqing',
    '广州': 'guangzhou',
    '杭州': 'hangzhou',
    '南京': 'nanjing',
    '上海': 'shanghai',
    '深圳': 'shenzhen',
    '苏州': 'suzhou',
    '武汉': 'wuhan',
}


def get_city_median_prices_cn(city_cn: str) -> dict:
    """
    获取指定城市的中位数价格（支持中文城市名）
    
    Args:
        city_cn: 中文城市名（如 '北京', '上海'）
    
    Returns:
        同 get_city_median_prices()
    """
    city_pinyin = CITY_NAME_PINYIN.get(city_cn, city_cn.lower())
    return get_city_median_prices(city_pinyin)


# 示例用法
if __name__ == '__main__':
    # 测试：获取北京的消费数据
    beijing_medians = get_city_median_prices('beijing')
    print(f"北京中位数价格: {beijing_medians}")
    
    # 测试：获取上海餐厅的价格范围
    shanghai_restaurant = get_city_price_range('shanghai', 'restaurant')
    print(f"上海餐厅价格范围: {shanghai_restaurant}")
    
    # 测试：获取杭州的免费景点占比
    hangzhou_free_rate = get_attraction_free_rate('hangzhou')
    print(f"杭州免费景点占比: {hangzhou_free_rate:.2%}")
    
    # 测试：中文城市名
    beijing_cn = get_city_median_prices_cn('北京')
    print(f"北京（中文）中位数价格: {beijing_cn}")

