"""
城市消费数据生成脚本
从数据库中计算每个城市的景点/餐厅/酒店的价格中位数，并保存为JSON文件

使用方法：
python generate_city_consumption_data.py
"""

import os
import json
import pandas as pd
from pathlib import Path


def calculate_city_consumption_stats(base_path: str, cities: list) -> dict:
    """
    计算所有城市的消费统计数据
    
    Args:
        base_path: 数据库根目录路径
        cities: 城市列表
    
    Returns:
        {
            'beijing': {
                'attraction': {'min': X, 'avg': Y, 'max': Z, 'median': M, 'free_count': N, 'total_count': T},
                'restaurant': {'min': X, 'avg': Y, 'max': Z, 'median': M},
                'hotel': {'min': X, 'avg': Y, 'max': Z, 'median': M}
            },
            ...
        }
    """
    consumption_data = {}
    
    for city in cities:
        city_data = {}
        print(f"处理城市: {city}")
        
        # 🔧 景点门票价格统计
        try:
            attr_path = os.path.join(base_path, f'attractions/{city}/attractions.csv')
            if os.path.exists(attr_path):
                df_attr = pd.read_csv(attr_path)
                prices = df_attr['price']
                paid_prices = prices[prices > 0]  # 排除免费景点
                
                if len(prices) > 0:
                    city_data['attraction'] = {
                        'min': int(paid_prices.min()) if len(paid_prices) > 0 else 0,
                        'avg': int(paid_prices.mean()) if len(paid_prices) > 0 else 0,
                        'max': int(prices.max()),
                        'median': int(paid_prices.median()) if len(paid_prices) > 0 else 0,
                        'free_count': int((prices == 0).sum()),
                        'total_count': len(prices)
                    }
                    print(f"  - 景点: {len(prices)}个 (免费{city_data['attraction']['free_count']}个), 中位数={city_data['attraction']['median']}元")
        except Exception as e:
            print(f"  ⚠️ 景点数据读取失败: {e}")
        
        # 🔧 餐厅人均消费统计
        try:
            rest_path = os.path.join(base_path, f'restaurants/{city}/restaurants_{city}.csv')
            if os.path.exists(rest_path):
                df_rest = pd.read_csv(rest_path)
                prices = df_rest['price']
                
                if len(prices) > 0:
                    city_data['restaurant'] = {
                        'min': int(prices.min()),
                        'avg': int(prices.mean()),
                        'max': int(prices.max()),
                        'median': int(prices.median())
                    }
                    print(f"  - 餐厅: {len(prices)}个, 中位数={city_data['restaurant']['median']}元")
        except Exception as e:
            print(f"  ⚠️ 餐厅数据读取失败: {e}")
        
        # 🔧 酒店每晚价格统计
        try:
            hotel_path = os.path.join(base_path, f'accommodations/{city}/accommodations.csv')
            if os.path.exists(hotel_path):
                df_hotel = pd.read_csv(hotel_path)
                prices = df_hotel['price']
                
                if len(prices) > 0:
                    city_data['hotel'] = {
                        'min': int(prices.min()),
                        'avg': int(prices.mean()),
                        'max': int(prices.max()),
                        'median': int(prices.median())
                    }
                    print(f"  - 酒店: {len(prices)}个, 中位数={city_data['hotel']['median']}元")
        except Exception as e:
            print(f"  ⚠️ 酒店数据读取失败: {e}")
        
        if city_data:
            consumption_data[city] = city_data
    
    return consumption_data


def main():
    # 🔧 获取数据库路径（相对于当前脚本）
    script_dir = Path(__file__).parent
    base_path = script_dir.parent / 'chinatravel/environment/database'
    base_path = base_path.resolve()
    
    print(f"数据库路径: {base_path}\n")
    
    # 🔧 城市列表（支持的10个城市）
    cities = [
        'beijing', 'chengdu', 'chongqing', 'guangzhou', 'hangzhou',
        'nanjing', 'shanghai', 'shenzhen', 'suzhou', 'wuhan'
    ]
    
    # 计算消费统计数据
    print("="*60)
    print("开始计算城市消费数据...")
    print("="*60 + "\n")
    
    consumption_data = calculate_city_consumption_stats(str(base_path), cities)
    
    # 保存为JSON文件
    output_path = script_dir.parent / 'chinatravel/agent/tpc_agent/resources/city_consumption_reference.json'
    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(consumption_data, f, ensure_ascii=False, indent=2)
    
    print("\n" + "="*60)
    print(f"✅ 数据已保存到: {output_path}")
    print(f"✅ 共处理 {len(consumption_data)} 个城市")
    print("="*60)
    
    # 打印汇总统计
    print("\n汇总统计:")
    for city, data in consumption_data.items():
        print(f"\n{city}:")
        if 'attraction' in data:
            print(f"  景点中位数: {data['attraction']['median']}元 (共{data['attraction']['total_count']}个)")
        if 'restaurant' in data:
            print(f"  餐厅中位数: {data['restaurant']['median']}元")
        if 'hotel' in data:
            print(f"  酒店中位数: {data['hotel']['median']}元")


if __name__ == '__main__':
    main()

