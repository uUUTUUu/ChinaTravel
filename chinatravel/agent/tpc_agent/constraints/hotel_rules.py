"""Constraint processing component (assembled by ConstraintPipeline)."""
import re

class HotelRulesMixin:
    def _fix_room_type_extraction(self, main_constraints: dict, requirement_list: list, nature_language: str) -> tuple:
        """
        修正房型约束的错误提取
        
        问题：LLM可能将"双床房"/"大床房"提取为must_live_hotel_feature
        修正：将其转换为bed_number + room_number
        """
        def fix_room_constraint_dict(c: dict) -> dict:
            """修正单个约束字典"""
            if not isinstance(c, dict):
                return c
            
            # 检查是否有错误的hotel_feature
            if "must_live_hotel_feature" in c and isinstance(c["must_live_hotel_feature"], list):
                room_type_keywords = ["双床房", "大床房", "单人房", "标准间", "双人房"]
                valid_features = []
                
                for feature in c["must_live_hotel_feature"]:
                    # 如果是房型关键词，转换为bed_number
                    if any(kw in feature for kw in room_type_keywords):
                        if "双床" in feature or "标准间" in feature:
                            c["bed_number"] = 2
                            print(f"[自动修正] '{feature}' 从hotel_feature移至bed_number: 2")
                        elif "大床" in feature or "单人" in feature:
                            c["bed_number"] = 1
                            print(f"[自动修正] '{feature}' 从hotel_feature移至bed_number: 1")
                    else:
                        # 保留真正的酒店设施
                        valid_features.append(feature)
                
                # 更新hotel_feature列表
                if valid_features:
                    c["must_live_hotel_feature"] = valid_features
                else:
                    c.pop("must_live_hotel_feature", None)
            
            # 从自然语言中提取room_number（如果LLM没提取）
            if "bed_number" in c and "room_number" not in c:
                # 尝试从原文中提取房间数量（支持简繁体："标间两间"、"兩間房"、"2間"等）
                room_num_patterns = [
                    r'(?:标间|標間|大床房|双床房|雙床房|客房|房间|房間)?\s*([一二两兩三四五六七八九十俩倆壹貳貳叁肆伍陸柒捌玖拾1-9]+)\s*間?间',  # "标间两间"、"兩間"
                    r'([一二两兩三四五六七八九十俩倆壹貳貳叁肆伍陸柒捌玖拾1-9]+)\s*(?:个個|間间)\s*(?:房|客房|标间|標間|大床房|双床房|雙床房)',  # "两间房"、"2個房"
                ]
                
                room_num = None
                for pattern in room_num_patterns:
                    room_num_match = re.search(pattern, nature_language)
                    if room_num_match:
                        num_str = room_num_match.group(1)
                        # 中文数字转换（支持简繁体）
                        chinese_nums = {
                            '一': 1, '壹': 1,
                            '二': 2, '貳': 2, '两': 2, '兩': 2, '俩': 2, '倆': 2,
                            '三': 3, '叁': 3,
                            '四': 4, '肆': 4,
                            '五': 5, '伍': 5,
                            '六': 6, '陸': 6,
                            '七': 7, '柒': 7,
                            '八': 8, '捌': 8,
                            '九': 9, '玖': 9,
                            '十': 10, '拾': 10,
                        }
                        room_num = chinese_nums.get(num_str, int(num_str) if num_str.isdigit() else 1)
                        break
                
                if room_num is not None:
                    c["room_number"] = room_num
                    print(f"[自动修正] 从原文补充room_number: {room_num}")
                else:
                    # 默认为1间
                    c["room_number"] = 1
                    print(f"[自动修正] 未明确说明房间数，默认room_number: 1")
            
            return c
        
        # 修正main_constraints
        main_constraints = fix_room_constraint_dict(main_constraints)
        
        # 修正requirement_list中的每个分支
        if isinstance(requirement_list, list):
            for i in range(len(requirement_list)):
                if isinstance(requirement_list[i], dict):
                    requirement_list[i] = fix_room_constraint_dict(requirement_list[i])
        
        return main_constraints, requirement_list

    def _fix_star_rating_to_location_mapping(self, main_constraints: dict, requirement_list: list, nature_language: str) -> tuple:
        """
        修正LLM错误地将"星级酒店"映射为"位置超好"特征
        
        问题：LLM可能将"四星五星级酒店"推断为"位置超好"
        修正：检查原文是否真的提到了位置相关词汇，如果没有则删除
        """
        def fix_single_constraint(c: dict) -> dict:
            """修正单个约束字典"""
            if not isinstance(c, dict):
                return c
            
            if 'must_live_hotel_feature' not in c:
                return c
            
            if not isinstance(c['must_live_hotel_feature'], list):
                return c
            
            if '位置超好' not in c['must_live_hotel_feature']:
                return c
            
            # 检查原文中是否有位置相关的明确表达
            location_keywords = [
                '市中心', '位置好', '位置方便', '交通便利', '位置超好',
                '地理位置', '位置优越', '中心地段', '核心区域', '地段好'
            ]
            
            # 同时检查是否提到了星级（如果只提星级，没提位置，很可能是误判）
            has_location_mention = any(kw in nature_language for kw in location_keywords)
            has_star_rating = bool(re.search(r'[三四五]星|星级', nature_language))
            
            if has_star_rating and not has_location_mention:
                # 只提到星级，没提位置 → 删除"位置超好"
                c['must_live_hotel_feature'].remove('位置超好')
                print(f"[自动修正-星级误判] 删除错误推断的'位置超好'特征（原文只提星级，未提位置）")
                
                # 如果特征列表空了，删除整个字段
                if not c['must_live_hotel_feature']:
                    c.pop('must_live_hotel_feature', None)
            
            return c
        
        # 修正main_constraints
        main_constraints = fix_single_constraint(main_constraints)
        
        # 修正requirement_list中的每个分支
        if isinstance(requirement_list, list):
            for i in range(len(requirement_list)):
                if isinstance(requirement_list[i], dict):
                    requirement_list[i] = fix_single_constraint(requirement_list[i])
        
        return main_constraints, requirement_list
