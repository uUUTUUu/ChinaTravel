"""Constraint processing component (assembled by ConstraintPipeline)."""
import re
from .guardrails import CITY_CUISINE_MAP, has_local_food_intent, normalize_city

class CuisineRulesMixin:
    def _fix_cuisine_type_missing(self, main_constraints: dict, requirement_list: list, nature_language: str) -> tuple:
        """
        修正LLM遗漏的明确菜系类型
        
        问题：LLM可能将"吃很多小吃"映射为"当地菜"（如"湖北菜"），而遗漏了明确的"小吃"类型
        修正：检查原文中是否明确提到了具体菜系，如果提到了但LLM遗漏或被泛化，则补充或替换
        """
        # 高频明确菜系关键词（这些词出现时应该被直接提取，而不是被泛化为地方菜）
        explicit_cuisines = {
            '小吃': '小吃',
            '快餐': '快餐简餐',
            '火锅': '火锅',
            '烧烤': '烧烤',
            '川菜': '川菜',
            '粤菜': '粤菜',
            '日本料理': '日本料理',
            '日料': '日本料理',
            '韩国料理': '韩国料理',
            '韩餐': '韩国料理',
            '西餐': '西餐',
            '海鲜': '海鲜',
            '素食': '素食',
            '自助餐': '自助餐',
            '自助': '自助餐',
            '咖啡': '咖啡店',
            '甜点': '面包甜点',
            '面包': '面包甜点',
        }
        
        def fix_single_constraint(c: dict) -> dict:
            """修正单个约束字典"""
            if not isinstance(c, dict):
                return c
            
            # 检查原文中是否明确提到了某些菜系
            mentioned_cuisines = []
            for keyword, cuisine_type in explicit_cuisines.items():
                # 使用更宽松的匹配模式：吃/尝试/想要/很多 + 菜系
                patterns = [
                    rf'吃.*?{re.escape(keyword)}',
                    rf'{re.escape(keyword)}.*?吃',
                    rf'尝试.*?{re.escape(keyword)}',
                    rf'想.*?{re.escape(keyword)}',
                    rf'很多.*?{re.escape(keyword)}',
                    rf'{re.escape(keyword)}',  # 单独出现
                ]
                
                for pattern in patterns:
                    if re.search(pattern, nature_language):
                        if cuisine_type not in mentioned_cuisines:
                            mentioned_cuisines.append(cuisine_type)
                        break
            
            if not mentioned_cuisines:
                return c
            
            # 如果发现了明确的菜系，检查是否被LLM提取
            current_types = c.get('must_visit_restaurant_type', [])
            if not isinstance(current_types, list):
                current_types = []
            
            # 检查是否有遗漏
            missing_cuisines = [cuisine for cuisine in mentioned_cuisines if cuisine not in current_types]
            
            if missing_cuisines:
                # 策略：如果原文明确提到"小吃"等具体菜系，但LLM只提取了地方菜（如"湖北菜"）
                # 则用具体菜系替换地方菜
                local_cuisines = ['北京菜', '本帮菜', '江浙菜', '川菜', '粤菜', '湖北菜', '湘菜', '鲁菜', '闽菜', '徽菜']
                
                # 如果当前类型中只有地方菜，且用户明确提到了具体菜系 → 替换
                if current_types and all(ct in local_cuisines for ct in current_types):
                    print(f"[自动修正-菜系遗漏] 原文明确提到 {missing_cuisines}，但LLM提取为地方菜 {current_types}，用明确菜系替换")
                    c['must_visit_restaurant_type'] = missing_cuisines
                else:
                    # 否则，补充缺失的菜系
                    print(f"[自动修正-菜系遗漏] 补充LLM遗漏的菜系: {missing_cuisines}")
                    c['must_visit_restaurant_type'] = current_types + missing_cuisines
            
            return c
        
        # 修正main_constraints
        main_constraints = fix_single_constraint(main_constraints)
        
        # 修正requirement_list中的每个分支
        if isinstance(requirement_list, list):
            for i in range(len(requirement_list)):
                if isinstance(requirement_list[i], dict):
                    requirement_list[i] = fix_single_constraint(requirement_list[i])
        
        return main_constraints, requirement_list

    def _fix_invalid_restaurant_types(self, main_constraints: dict, requirement_list: list, nature_language: str) -> tuple:
        """
        修正LLM提取的无效餐厅类型
        
        问题：LLM可能将"不能吃辣"提取为 must_not_visit_restaurant_type: ["辣"]，但"辣"不是菜系类型
        修正：过滤掉数据库中不存在的餐厅类型
        """
        # 有效的餐厅类型列表（来自数据库）
        VALID_RESTAURANT_TYPES = {
            "东北菜", "东南亚菜", "中东料理", "云南菜", "亚洲菜", "其他", "其他中餐", "农家菜",
            "创意菜", "北京菜", "台湾菜", "咖啡店", "客家菜", "小吃", "川菜", "徽菜",
            "快餐简餐", "拉美料理", "新疆菜", "日本料理", "本帮菜", "江浙菜", "海南菜", "海鲜",
            "清真菜", "湖北菜", "湘菜", "火锅", "烧烤", "粤菜", "素食", "自助餐", "茶馆/茶室",
            "融合菜", "西北菜", "西藏菜", "西餐", "酒吧/酒馆", "闽菜", "面包甜点", "韩国料理", "鲁菜"
        }
        
        def fix_single_constraint(c: dict) -> dict:
            """修正单个约束字典"""
            if not isinstance(c, dict):
                return c
            
            # 修正 must_visit_restaurant_type
            if 'must_visit_restaurant_type' in c and isinstance(c['must_visit_restaurant_type'], list):
                valid_types = []
                invalid_types = []
                
                for cuisine_type in c['must_visit_restaurant_type']:
                    if cuisine_type in VALID_RESTAURANT_TYPES:
                        valid_types.append(cuisine_type)
                    else:
                        invalid_types.append(cuisine_type)
                
                if invalid_types:
                    print(f"[自动修正-无效餐厅类型] 删除无效类型（must_visit）: {invalid_types}（数据库中不存在）")
                    # 🔧 特殊处理：如果用户说"要吃辣/喜欢吃辣"，映射到川菜
                    if any(kw in invalid_types for kw in ['辣', '辣的', '辣味']):
                        spicy_cuisines = ['川菜']
                        # 只添加数据库中存在的辣味菜系
                        spicy_in_db = [c for c in spicy_cuisines if c in VALID_RESTAURANT_TYPES]
                        if spicy_in_db:
                            print(f"[自动修正-辣味映射] 将'要吃辣'映射为菜系: {spicy_in_db}")
                            valid_types.extend(spicy_in_db)
                
                if valid_types:
                    # 去重
                    c['must_visit_restaurant_type'] = list(set(valid_types))
                else:
                    # 所有类型都无效且没有映射，删除该约束
                    c.pop('must_visit_restaurant_type', None)
            
            # 修正 must_not_visit_restaurant_type
            if 'must_not_visit_restaurant_type' in c and isinstance(c['must_not_visit_restaurant_type'], list):
                valid_types = []
                invalid_types = []
                
                for cuisine_type in c['must_not_visit_restaurant_type']:
                    if cuisine_type in VALID_RESTAURANT_TYPES:
                        valid_types.append(cuisine_type)
                    else:
                        invalid_types.append(cuisine_type)
                
                if invalid_types:
                    print(f"[自动修正-无效餐厅类型] 删除无效类型（must_not_visit）: {invalid_types}（数据库中不存在）")
                    # 🔧 特殊处理：如果用户说"不能吃辣"，尝试映射到川菜/湘菜/火锅等辣味菜系
                    if any(kw in invalid_types for kw in ['辣', '辣的', '辣味']):
                        spicy_cuisines = ['川菜', '湘菜', '火锅', '贵州菜']
                        # 只添加数据库中存在的辣味菜系
                        spicy_in_db = [c for c in spicy_cuisines if c in VALID_RESTAURANT_TYPES]
                        if spicy_in_db:
                            print(f"[自动修正-辣味映射] 将'不能吃辣'映射为不去的菜系: {spicy_in_db}")
                            valid_types.extend(spicy_in_db)
                
                if valid_types:
                    # 去重
                    c['must_not_visit_restaurant_type'] = list(set(valid_types))
                else:
                    # 所有类型都无效且没有映射，删除该约束
                    c.pop('must_not_visit_restaurant_type', None)
            
            return c
        
        # 修正main_constraints
        main_constraints = fix_single_constraint(main_constraints)
        
        # 修正requirement_list中的每个分支
        if isinstance(requirement_list, list):
            for i in range(len(requirement_list)):
                if isinstance(requirement_list[i], dict):
                    requirement_list[i] = fix_single_constraint(requirement_list[i])
        
        return main_constraints, requirement_list

    def _fix_inferred_restaurant_types(self, main_constraints: dict, requirement_list: list, nature_language: str, target_city: str = "") -> tuple:
        """
        修正LLM过度推理的餐厅类型
        
        问题：LLM可能根据"不能吃辣"推断用户想吃"快餐简餐"，但用户根本没说
        修正：验证餐厅类型是否在原文中明确提及，删除未提及的类型
        
        ⚠️ 关键改进：识别"当地特色"映射，并使用LLM核查模糊情况
        """
        # 餐厅类型关键词映射（只保留常见、容易误判的类型）
        # ⚠️ 注意：地方菜系（川菜、粤菜等）不放在这里，由 local_cuisines 逻辑处理
        cuisine_keywords = {
            '快餐简餐': ['快餐', '简餐', 'KFC', '麦当劳', '汉堡', '肯德基'],
            '火锅': ['火锅', '麻辣烫'],
            '烧烤': ['烧烤', '烤肉', '串串'],
            '小吃': ['小吃', '摊位', '街边'],
            '日本料理': ['日本料理', '日料', '寿司', '刺身', '拉面'],
            '韩国料理': ['韩国料理', '韩餐', '烤肉', '石锅拌饭'],
            '西餐': ['西餐', '牛排', '意大利', '法餐'],
            '咖啡店': ['咖啡', '咖啡店', '咖啡馆'],
            '面包甜点': ['面包', '甜点', '蛋糕', '烘焙'],
        }
        
        # Use structured destination metadata, not the first city mentioned in text.
        has_local_specialty = has_local_food_intent(nature_language)
        city_cuisine_map = CITY_CUISINE_MAP
        target_city = normalize_city(target_city)

        def fix_single_constraint(c: dict) -> dict:
            """修正单个约束字典"""
            if not isinstance(c, dict):
                return c
            
            # 只验证 must_visit_restaurant_type（正向约束）
            # must_not_visit_restaurant_type 不验证（负向约束通常是推理出来的，如"不能吃辣"→["川菜","火锅"]）
            if 'must_visit_restaurant_type' in c and isinstance(c['must_visit_restaurant_type'], list):
                verified_types = []
                removed_types = []
                uncertain_types = []  # 需要LLM核查的类型
                
                for cuisine_type in c['must_visit_restaurant_type']:
                    # 检查是否在原文中明确提及
                    is_mentioned = False
                    need_llm_check = False
                    
                    # 方式1：直接提到菜系名称或关键词
                    if cuisine_type in cuisine_keywords:
                        keywords = cuisine_keywords[cuisine_type]
                        is_mentioned = any(kw in nature_language for kw in keywords)
                        if not is_mentioned:
                            # 可能是通过"当地特色"映射来的
                            need_llm_check = True
                    else:
                        # 方式2：地方菜系（不在映射表中）
                        local_cuisines = ['北京菜', '本帮菜', '江浙菜', '川菜', '粤菜', '湖北菜', '湘菜', '鲁菜', '闽菜', '徽菜']
                        if cuisine_type in local_cuisines:
                            # 🔧 关键改进：检查是否通过"当地特色"正确映射
                            # 条件1：原文提到"当地特色"
                            # 条件2：该菜系是目标城市的特色菜
                            if has_local_specialty and target_city and city_cuisine_map.get(target_city) == cuisine_type:
                                is_mentioned = True
                                print(f"[自动修正-过度推理] 保留通过'当地特色'映射的菜系: '{cuisine_type}'（目标城市: {target_city}）")
                            # 条件3：或者原文直接提到菜系名称
                            elif cuisine_type in nature_language:
                                is_mentioned = True
                            else:
                                # 无法确认，标记为需要LLM核查
                                need_llm_check = True
                        else:
                            # 其他菜系：宽松验证，只要类型名在原文中出现
                            is_mentioned = cuisine_type in nature_language
                            if not is_mentioned:
                                need_llm_check = True
                    
                    if is_mentioned:
                        verified_types.append(cuisine_type)
                    elif need_llm_check:
                        uncertain_types.append(cuisine_type)
                    else:
                        removed_types.append(cuisine_type)
                
                # 🔧 新增：使用LLM核查不确定的类型
                if uncertain_types and self.llm.name != "EmptyLLM":
                    print(f"[自动修正-LLM核查] 不确定的餐厅类型: {uncertain_types}，使用LLM核查...")
                    
                    for cuisine_type in uncertain_types:
                        # 构建LLM提示词
                        # 检查是否是目标城市的本地菜系
                        is_local_cuisine = (target_city and city_cuisine_map.get(target_city) == cuisine_type)
                        
                        prompt = f"""分析用户需求，判断用户是否想吃"{cuisine_type}"。

用户需求：{nature_language}
目标城市：{target_city or '未知'}
{f"（{cuisine_type}是{target_city}的特色菜系）" if is_local_cuisine else ""}

判断规则：
1. 如果用户明确提到"{cuisine_type}"或相关关键词 → 回答"是"
2. 如果用户提到"当地特色/地方特色/本地美食/特色菜"，且"{cuisine_type}"是目标城市的特色菜 → 回答"是"
3. 如果用户提到"出名的菜馆/著名餐厅/好吃的/美食"等模糊表达，且"{cuisine_type}"是目标城市的特色菜 → 回答"是"（旅游场景下通常暗示品尝当地特色）
4. 如果用户没有表达任何想吃"{cuisine_type}"的意图（直接或隐含） → 回答"否"

只回答"是"或"否"，不要解释。"""
                        
                        try:
                            response = self.llm.generate(prompt, max_tokens=10).strip()
                            print(f"[自动修正-LLM核查] '{cuisine_type}' → LLM响应: '{response}'")
                            
                            if '是' in response or 'yes' in response.lower():
                                verified_types.append(cuisine_type)
                                print(f"[自动修正-LLM核查] LLM确认保留: '{cuisine_type}'")
                            else:
                                removed_types.append(cuisine_type)
                                print(f"[自动修正-LLM核查] LLM确认删除: '{cuisine_type}'")
                        except Exception as e:
                            # LLM调用失败，保守处理：保留类型
                            print(f"[自动修正-LLM核查] LLM调用失败: {e}，保留类型 '{cuisine_type}'")
                            verified_types.append(cuisine_type)
                else:
                    # 没有不确定类型，或者LLM不可用，直接删除
                    removed_types.extend(uncertain_types)
                
                if removed_types:
                    print(f"[自动修正-过度推理] 删除LLM推理出的餐厅类型（原文未提及）: {removed_types}")
                
                if verified_types:
                    c['must_visit_restaurant_type'] = verified_types
                else:
                    # 所有类型都未提及，删除该约束
                    c.pop('must_visit_restaurant_type', None)
            
            return c
        
        # 修正main_constraints
        main_constraints = fix_single_constraint(main_constraints)
        
        # 修正requirement_list中的每个分支
        if isinstance(requirement_list, list):
            for i in range(len(requirement_list)):
                if isinstance(requirement_list[i], dict):
                    requirement_list[i] = fix_single_constraint(requirement_list[i])
        
        return main_constraints, requirement_list
