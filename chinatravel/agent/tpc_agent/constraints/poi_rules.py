"""Constraint processing component (assembled by ConstraintPipeline)."""
import re

class PoiRulesMixin:
    def _fix_parenthesis_name_extraction(self, main_constraints: dict, requirement_list: list, nature_language: str) -> tuple:
        """
        修正LLM只提取括号内容的问题
        
        问题：LLM可能将"观光夜市(威尼斯水城之夜)"提取为"威尼斯水城之夜"
        修正：从原文中恢复完整名称
        """
        # 从原文中提取所有"XX(YY)"格式的名称
        parenthesis_names = {}
        for match in re.finditer(r'([^，。\n]+?\([^)]+\))', nature_language):
            full_name = match.group(1).strip()
            # 提取括号内的部分
            inner_match = re.search(r'\(([^)]+)\)', full_name)
            if inner_match:
                inner_name = inner_match.group(1).strip()
                parenthesis_names[inner_name] = full_name
        
        if not parenthesis_names:
            return main_constraints, requirement_list
        
        def fix_names_in_list(names_list):
            """修正列表中的名称"""
            if not isinstance(names_list, list):
                return names_list
            
            fixed = []
            for name in names_list:
                if name in parenthesis_names:
                    print(f"[自动修正] 景点名称补全: '{name}' → '{parenthesis_names[name]}'")
                    fixed.append(parenthesis_names[name])
                else:
                    fixed.append(name)
            return fixed
        
        def fix_names_in_dict(names_dict):
            """修正字典中的key"""
            if not isinstance(names_dict, dict):
                return names_dict
            
            fixed = {}
            for key, value in names_dict.items():
                if key in parenthesis_names:
                    print(f"[自动修正] 时间约束POI名称补全: '{key}' → '{parenthesis_names[key]}'")
                    fixed[parenthesis_names[key]] = value
                else:
                    fixed[key] = value
            return fixed
        
        def fix_constraint_dict(c: dict) -> dict:
            """修正单个约束字典中的所有名称"""
            if not isinstance(c, dict):
                return c
            
            # 修正景点名称
            if "must_see_attraction" in c:
                c["must_see_attraction"] = fix_names_in_list(c["must_see_attraction"])
            if "must_not_see_attraction" in c:
                c["must_not_see_attraction"] = fix_names_in_list(c["must_not_see_attraction"])
            
            # 修正餐厅名称
            if "must_visit_restaurant" in c:
                c["must_visit_restaurant"] = fix_names_in_list(c["must_visit_restaurant"])
            if "must_not_visit_restaurant" in c:
                c["must_not_visit_restaurant"] = fix_names_in_list(c["must_not_visit_restaurant"])
            
            # 修正酒店名称
            if "must_live_hotel" in c:
                c["must_live_hotel"] = fix_names_in_list(c["must_live_hotel"])
            if "must_not_live_hotel" in c:
                c["must_not_live_hotel"] = fix_names_in_list(c["must_not_live_hotel"])
            
            # 修正时间约束中的POI名称
            if "activities_arrive_time_dict" in c:
                c["activities_arrive_time_dict"] = fix_names_in_dict(c["activities_arrive_time_dict"])
            if "activities_leave_time_dict" in c:
                c["activities_leave_time_dict"] = fix_names_in_dict(c["activities_leave_time_dict"])
            if "activities_stay_time_dict" in c:
                c["activities_stay_time_dict"] = fix_names_in_dict(c["activities_stay_time_dict"])
            
            return c
        
        # 修正主约束
        main_constraints = fix_constraint_dict(main_constraints)
        
        # 修正每个需求分支
        if isinstance(requirement_list, list):
            requirement_list = [fix_constraint_dict(req) for req in requirement_list]
        
        return main_constraints, requirement_list

    def _fix_poi_type_misclassification(self, main_constraints: dict, requirement_list: list, target_city: str = "") -> tuple:
        """
        修正LLM的POI类型误判
        
        问题：LLM可能将"杭州JW万豪酒店·万豪中餐厅"识别为酒店
        修正：包含餐饮关键词的POI应该归类为餐厅
        """
        # 餐饮关键词（按优先级排序）
        restaurant_keywords = ['·餐厅', '·中餐厅', '·西餐厅', '·料理', '·食府', 
                              '餐厅', '料理', '食府', '酒楼', '茶餐厅', '饭店']
        
        # 数据库名称集合（城市内） - 建立双向映射（原名 <-> 括号归一化名）
        restaurant_name_set = set()
        attraction_name_set = set()
        hotel_name_set = set()
        # 括号归一化映射：半角→全角对应的数据库名
        bracket_map = {}  # normalize_name -> db_name
        
        def normalize_brackets(name: str) -> str:
            """将半角括号()转为全角括号（），统一到数据库格式"""
            return name.replace('(', '（').replace(')', '）')
        
        try:
            if target_city:
                df_rest = self.collect_poi_info_all(target_city, 'restaurant')
                if df_rest is not None and not df_rest.empty:
                    restaurant_name_set = set(df_rest['name'].tolist())
                    for n in df_rest['name'].tolist():
                        bracket_map[normalize_brackets(n)] = n
                        
                df_attr = self.collect_poi_info_all(target_city, 'attraction')
                if df_attr is not None and not df_attr.empty:
                    attraction_name_set = set(df_attr['name'].tolist())
                    for n in df_attr['name'].tolist():
                        bracket_map[normalize_brackets(n)] = n
                        
                df_hotel = self.collect_poi_info_all(target_city, 'accommodation')
                if df_hotel is not None and not df_hotel.empty:
                    hotel_name_set = set(df_hotel['name'].tolist())
                    for n in df_hotel['name'].tolist():
                        bracket_map[normalize_brackets(n)] = n
        except Exception:
            pass

        def align_poi_name(name: str) -> str:
            """将POI名称对齐到数据库格式（主要处理括号差异）"""
            if not isinstance(name, str):
                return name
            # 若原名在库中，直接返回
            if name in restaurant_name_set or name in attraction_name_set or name in hotel_name_set:
                return name
            # 否则尝试括号归一化
            norm = normalize_brackets(name)
            return bracket_map.get(norm, name)
        
        def is_restaurant(name: str) -> bool:
            """判断名称是否为餐厅：数据库优先，其次后缀关键词"""
            if not isinstance(name, str):
                return False
            aligned = align_poi_name(name)
            if aligned in restaurant_name_set:
                return True
            if aligned in attraction_name_set:
                return False
            return any(kw in aligned for kw in restaurant_keywords)

        def is_hotel(name: str) -> bool:
            """判断名称是否为酒店：数据库优先，其次安全关键词"""
            if not isinstance(name, str):
                return False
            aligned = align_poi_name(name)
            if aligned in hotel_name_set:
                return True
            if aligned in restaurant_name_set or aligned in attraction_name_set:
                return False
            
            # 🔧 关键词歧义排除：某些包含"度假村"的是景区，不是酒店
            ambiguous_attraction_keywords = ['长隆', '迪士尼', '欢乐谷', '海昌', '融创', '华侨城']
            if any(kw in aligned for kw in ambiguous_attraction_keywords):
                # "长隆度假区"、"迪士尼度假区"等是景区，不是酒店
                return False
            
            # 安全的酒店关键词（避免使用"饭店"，以免与餐饮混淆）
            # 🔧 优化："度假村"改为"度假酒店"（更精确）
            hotel_keywords = ['酒店', '宾馆', '客栈', '民宿', '度假酒店', '旅馆', '公寓']
            return any(kw in aligned for kw in hotel_keywords)
        
        def fix_constraint_dict(c: dict) -> dict:
            """修正单个约束字典"""
            if not isinstance(c, dict):
                return c
            
            # 先对所有POI名称进行括号归一化对齐
            list_keys_to_align = [
                'must_see_attraction', 'must_not_see_attraction',
                'must_visit_restaurant', 'must_not_visit_restaurant',
                'must_live_hotel', 'must_not_live_hotel',
                'attraction_visit_order'
            ]
            for key in list_keys_to_align:
                if key in c and isinstance(c[key], list):
                    c[key] = [align_poi_name(nm) if isinstance(nm, str) else nm for nm in c[key]]
            
            # 时间约束字典的键也要对齐（🔧 跳过特殊键"hotel"）
            time_keys = [
                "activities_arrive_time_dict",
                "activities_leave_time_dict",
                "activities_stay_time_dict",
                "activities_visit_period_dict",
            ]
            for tk in time_keys:
                if tk in c and isinstance(c[tk], dict):
                    aligned_dict = {}
                    for k, v in c[tk].items():
                        # 🔧 跳过 "hotel" 特殊键（用于全局酒店时间约束，不需要对齐）
                        if k == "hotel":
                            aligned_dict[k] = v
                        else:
                            aligned_k = align_poi_name(k) if isinstance(k, str) else k
                            aligned_dict[aligned_k] = v
                    c[tk] = aligned_dict
            
            # 检查 must_live_hotel
            # 🔧 应用三层验证逻辑
            if "must_live_hotel" in c and isinstance(c["must_live_hotel"], list):
                restaurants_found = []
                hotels_corrected = []
                attractions_found = []
                
                for item in c["must_live_hotel"]:
                    aligned = align_poi_name(item)
                    
                    # 🔧 第1层：原类型DB精确匹配
                    if aligned in hotel_name_set:
                        hotels_corrected.append(aligned)
                    # 🔧 第2层：其他类型DB精确匹配
                    elif aligned in restaurant_name_set:
                        restaurants_found.append(aligned)
                        print(f"[自动修正-数据库验证] '{item}' 从 must_live_hotel 移至 must_visit_restaurant (数据库确认)")
                    elif aligned in attraction_name_set:
                        attractions_found.append(aligned)
                        print(f"[自动修正-数据库验证] '{item}' 从 must_live_hotel 移至 must_see_attraction (数据库确认)")
                    else:
                        # 🔧 第3层（准备）：数据库都没有，信任LLM分类
                        # 只有强餐饮后缀才修正
                        if is_restaurant(item):  # 包含"·餐厅"等
                            restaurants_found.append(aligned)
                            print(f"[自动修正-关键词] '{item}' 从 must_live_hotel 移至 must_visit_restaurant (餐饮后缀)")
                        else:
                            # 信任LLM，保留在酒店（第3层模糊匹配在Critic阶段）
                            hotels_corrected.append(aligned)
                
                # 更新字段
                if restaurants_found:
                    if "must_visit_restaurant" not in c:
                        c["must_visit_restaurant"] = []
                    c["must_visit_restaurant"].extend(restaurants_found)
                if attractions_found:
                    if "must_see_attraction" not in c:
                        c["must_see_attraction"] = []
                    c["must_see_attraction"].extend(attractions_found)
                
                # 更新酒店列表（去掉误判的）
                if hotels_corrected:
                    c["must_live_hotel"] = hotels_corrected
                else:
                    c.pop("must_live_hotel", None)

            # 规范化酒店相关键：bed_number、must_live_hotel_feature
            # - bed_number 仅允许 {1,2}
            if "bed_number" in c:
                try:
                    bn = int(c["bed_number"]) if c["bed_number"] is not None else None
                except Exception:
                    bn = None
                if bn not in (1, 2):
                    c.pop("bed_number", None)
                else:
                    c["bed_number"] = bn

            # - must_live_hotel_feature 统一为列表[str]
            if "must_live_hotel_feature" in c and c["must_live_hotel_feature"] is not None:
                feats = c["must_live_hotel_feature"]
                if isinstance(feats, str):
                    c["must_live_hotel_feature"] = [feats]
                elif isinstance(feats, (set, tuple)):
                    c["must_live_hotel_feature"] = [str(x) for x in feats]
                elif isinstance(feats, list):
                    c["must_live_hotel_feature"] = [str(x) for x in feats]
                else:
                    c.pop("must_live_hotel_feature", None)

                # 归一化酒店特征同义词到数据库标准值
                def normalize_feature_token(tok: str) -> str:
                    synonyms = {
                        "游泳池": "泳池",
                        "健身房": "健身室",
                        "健身中心": "健身室",
                        "健身馆": "健身室",
                        "gym": "健身室",
                    }
                    t = (tok or "").strip()
                    return synonyms.get(t, t)

                if "must_live_hotel_feature" in c and isinstance(c["must_live_hotel_feature"], list):
                    c["must_live_hotel_feature"] = [normalize_feature_token(f) for f in c["must_live_hotel_feature"] if isinstance(f, str) and f.strip()]
            
            # 修正 must_see_attraction 中被误判为餐厅/酒店的名称
            # 🔧 关键原则：优先信任LLM分类，只有数据库明确矛盾时才修正
            if "must_see_attraction" in c and isinstance(c["must_see_attraction"], list):
                corrected = []
                moved = []
                moved_hotels = []
                for nm in c["must_see_attraction"]:
                    aligned = align_poi_name(nm)
                    
                    # 🔧 优先级1：数据库精确匹配（最高优先级）
                    if aligned in restaurant_name_set:
                        # 数据库中确定是餐厅 → 移动
                        moved.append(aligned)
                        print(f"[自动修正-数据库验证] '{nm}' 从 must_see_attraction 移至 must_visit_restaurant (数据库确认)")
                    elif aligned in hotel_name_set:
                        # 数据库中确定是酒店 → 移动
                        moved_hotels.append(aligned)
                        print(f"[自动修正-数据库验证] '{nm}' 从 must_see_attraction 移至 must_live_hotel (数据库确认)")
                    elif aligned in attraction_name_set:
                        # 数据库中确定是景点 → 保留，信任数据库
                        corrected.append(aligned)
                    else:
                        # 🔧 优先级2：数据库中都没有，信任LLM的分类
                        # 只有在关键词强烈暗示其他类型时才修正
                        if is_restaurant(nm):  # 包含"·餐厅"等强餐饮后缀
                            moved.append(aligned)
                            print(f"[自动修正-关键词] '{nm}' 从 must_see_attraction 移至 must_visit_restaurant (包含餐饮后缀)")
                        # 🔧 不再使用 is_hotel() 判断（避免"度假村"等歧义词误判）
                        # elif is_hotel(nm):  # ❌ 删除：关键词歧义太多
                        else:
                            # 信任LLM分类，保留在景点
                            corrected.append(aligned)
                
                c["must_see_attraction"] = corrected
                if moved:
                    if "must_visit_restaurant" not in c:
                        c["must_visit_restaurant"] = []
                    for nm in moved:
                        if nm not in c["must_visit_restaurant"]:
                            c["must_visit_restaurant"].append(nm)
                if moved_hotels:
                    if "must_live_hotel" not in c:
                        c["must_live_hotel"] = []
                    for nm in moved_hotels:
                        if nm not in c["must_live_hotel"]:
                            c["must_live_hotel"].append(nm)

            # 修正 must_not_see_attraction → must_not_visit_restaurant 的误判
            # 🔧 应用三层验证逻辑（与 must_see_attraction 一致）
            if "must_not_see_attraction" in c and isinstance(c["must_not_see_attraction"], list):
                corrected = []
                moved = []
                moved_hotels = []
                for nm in c["must_not_see_attraction"]:
                    aligned = align_poi_name(nm)
                    
                    # 🔧 第1层：原类型DB精确匹配
                    if aligned in attraction_name_set:
                        corrected.append(aligned)
                    # 🔧 第2层：其他类型DB精确匹配
                    elif aligned in restaurant_name_set:
                        moved.append(aligned)
                        print(f"[自动修正-数据库验证] '{nm}' 从 must_not_see_attraction 移至 must_not_visit_restaurant (数据库确认)")
                    elif aligned in hotel_name_set:
                        moved_hotels.append(aligned)
                        print(f"[自动修正-数据库验证] '{nm}' 从 must_not_see_attraction 移至 must_not_live_hotel (数据库确认)")
                    else:
                        # 🔧 第3层（准备）：数据库都没有，信任LLM分类
                        if is_restaurant(nm):  # 强餐饮后缀
                            moved.append(aligned)
                            print(f"[自动修正-关键词] '{nm}' 从 must_not_see_attraction 移至 must_not_visit_restaurant (餐饮后缀)")
                        else:
                            # 信任LLM，保留在景点（第3层模糊匹配在Critic阶段）
                            corrected.append(aligned)
                
                c["must_not_see_attraction"] = corrected
                if moved:
                    if "must_not_visit_restaurant" not in c:
                        c["must_not_visit_restaurant"] = []
                    for nm in moved:
                        if nm not in c["must_not_visit_restaurant"]:
                            c["must_not_visit_restaurant"].append(nm)
                if moved_hotels:
                    if "must_not_live_hotel" not in c:
                        c["must_not_live_hotel"] = []
                    for nm in moved_hotels:
                        if nm not in c["must_not_live_hotel"]:
                            c["must_not_live_hotel"].append(nm)

            # 修正餐厅列表中被误判为酒店/景点的名称
            # 🔧 应用三层验证逻辑
            if "must_visit_restaurant" in c and isinstance(c["must_visit_restaurant"], list):
                corrected = []
                moved_hotels = []
                moved_attrs = []
                for nm in c["must_visit_restaurant"]:
                    aligned = align_poi_name(nm)
                    
                    # 🔧 第1层：原类型DB精确匹配
                    if aligned in restaurant_name_set:
                        corrected.append(aligned)
                    # 🔧 第2层：其他类型DB精确匹配
                    elif aligned in hotel_name_set:
                        moved_hotels.append(aligned)
                        print(f"[自动修正-数据库验证] '{nm}' 从 must_visit_restaurant 移至 must_live_hotel (数据库确认)")
                    elif aligned in attraction_name_set:
                        moved_attrs.append(aligned)
                        print(f"[自动修正-数据库验证] '{nm}' 从 must_visit_restaurant 移至 must_see_attraction (数据库确认)")
                    else:
                        # 🔧 第3层（准备）：数据库都没有，信任LLM分类
                        # 只有强酒店关键词才修正（不使用歧义关键词）
                        if aligned in hotel_name_set or '酒店' in aligned or '宾馆' in aligned:
                            # 明确的酒店词汇
                            moved_hotels.append(aligned)
                            print(f"[自动修正-关键词] '{nm}' 从 must_visit_restaurant 移至 must_live_hotel (包含酒店关键词)")
                        else:
                            # 信任LLM，保留在餐厅（第3层模糊匹配在Critic阶段）
                            corrected.append(aligned)
                
                c["must_visit_restaurant"] = corrected
                if moved_hotels:
                    if "must_live_hotel" not in c:
                        c["must_live_hotel"] = []
                    for nm in moved_hotels:
                        if nm not in c["must_live_hotel"]:
                            c["must_live_hotel"].append(nm)
                if moved_attrs:
                    if "must_see_attraction" not in c:
                        c["must_see_attraction"] = []
                    for nm in moved_attrs:
                        if nm not in c["must_see_attraction"]:
                            c["must_see_attraction"].append(nm)

            # 修正 must_not_visit_restaurant 中的误判
            # 🔧 应用三层验证逻辑
            if "must_not_visit_restaurant" in c and isinstance(c["must_not_visit_restaurant"], list):
                corrected = []
                moved_hotels = []
                moved_attrs = []
                for nm in c["must_not_visit_restaurant"]:
                    aligned = align_poi_name(nm)
                    
                    # 🔧 第1层：原类型DB精确匹配
                    if aligned in restaurant_name_set:
                        corrected.append(aligned)
                    # 🔧 第2层：其他类型DB精确匹配
                    elif aligned in hotel_name_set:
                        moved_hotels.append(aligned)
                        print(f"[自动修正-数据库验证] '{nm}' 从 must_not_visit_restaurant 移至 must_not_live_hotel (数据库确认)")
                    elif aligned in attraction_name_set:
                        moved_attrs.append(aligned)
                        print(f"[自动修正-数据库验证] '{nm}' 从 must_not_visit_restaurant 移至 must_not_see_attraction (数据库确认)")
                    else:
                        # 🔧 第3层（准备）：数据库都没有，信任LLM分类
                        # 只有强酒店关键词才修正
                        if '酒店' in aligned or '宾馆' in aligned:
                            moved_hotels.append(aligned)
                            print(f"[自动修正-关键词] '{nm}' 从 must_not_visit_restaurant 移至 must_not_live_hotel (酒店关键词)")
                        else:
                            # 信任LLM，保留在餐厅（第3层模糊匹配在Critic阶段）
                            corrected.append(aligned)
                
                c["must_not_visit_restaurant"] = corrected
                if moved_hotels:
                    if "must_not_live_hotel" not in c:
                        c["must_not_live_hotel"] = []
                    for nm in moved_hotels:
                        if nm not in c["must_not_live_hotel"]:
                            c["must_not_live_hotel"].append(nm)
                if moved_attrs:
                    if "must_not_see_attraction" not in c:
                        c["must_not_see_attraction"] = []
                    for nm in moved_attrs:
                        if nm not in c["must_not_see_attraction"]:
                            c["must_not_see_attraction"].append(nm)

            # 修正 must_not_live_hotel 中的误判（新增处理）
            # 🔧 应用三层验证逻辑
            if "must_not_live_hotel" in c and isinstance(c["must_not_live_hotel"], list):
                corrected = []
                moved_restaurants = []
                moved_attrs = []
                for nm in c["must_not_live_hotel"]:
                    aligned = align_poi_name(nm)
                    
                    # 🔧 第1层：原类型DB精确匹配
                    if aligned in hotel_name_set:
                        corrected.append(aligned)
                    # 🔧 第2层：其他类型DB精确匹配
                    elif aligned in restaurant_name_set:
                        moved_restaurants.append(aligned)
                        print(f"[自动修正-数据库验证] '{nm}' 从 must_not_live_hotel 移至 must_not_visit_restaurant (数据库确认)")
                    elif aligned in attraction_name_set:
                        moved_attrs.append(aligned)
                        print(f"[自动修正-数据库验证] '{nm}' 从 must_not_live_hotel 移至 must_not_see_attraction (数据库确认)")
                    else:
                        # 🔧 第3层（准备）：数据库都没有，信任LLM分类
                        if is_restaurant(nm):  # 强餐饮后缀
                            moved_restaurants.append(aligned)
                            print(f"[自动修正-关键词] '{nm}' 从 must_not_live_hotel 移至 must_not_visit_restaurant (餐饮后缀)")
                        else:
                            # 信任LLM，保留在酒店（第3层模糊匹配在Critic阶段）
                            corrected.append(aligned)
                
                c["must_not_live_hotel"] = corrected if corrected else None
                if moved_restaurants:
                    if "must_not_visit_restaurant" not in c:
                        c["must_not_visit_restaurant"] = []
                    for nm in moved_restaurants:
                        if nm not in c["must_not_visit_restaurant"]:
                            c["must_not_visit_restaurant"].append(nm)
                if moved_attrs:
                    if "must_not_see_attraction" not in c:
                        c["must_not_see_attraction"] = []
                    for nm in moved_attrs:
                        if nm not in c["must_not_see_attraction"]:
                            c["must_not_see_attraction"].append(nm)
            
            # 检查时间约束中的POI，确保它们在正确的must列表中（注意：时间约束键已在前面对齐）
            # 🔧 应用三层验证逻辑（简化版：时间约束POI通常已在must列表，主要做数据库验证）
            time_keys = [
                "activities_arrive_time_dict",
                "activities_leave_time_dict",
                "activities_stay_time_dict",
                "activities_visit_period_dict",
            ]
            for time_key in time_keys:
                if time_key in c and isinstance(c[time_key], dict):
                    for poi_name in c[time_key].keys():
                        # 🔧 第1+2层：数据库精确匹配（确定POI类型）
                        if poi_name in restaurant_name_set:
                            if "must_visit_restaurant" not in c:
                                c["must_visit_restaurant"] = []
                            if poi_name not in c["must_visit_restaurant"]:
                                c["must_visit_restaurant"].append(poi_name)
                                print(f"[自动修正-时间约束] 将时间约束POI '{poi_name}' 添加到 must_visit_restaurant (数据库确认)")
                        elif poi_name in hotel_name_set:
                            if "must_live_hotel" not in c:
                                c["must_live_hotel"] = []
                            if poi_name not in c["must_live_hotel"]:
                                c["must_live_hotel"].append(poi_name)
                                print(f"[自动修正-时间约束] 将时间约束POI '{poi_name}' 添加到 must_live_hotel (数据库确认)")
                        elif poi_name in attraction_name_set:
                            if "must_see_attraction" not in c:
                                c["must_see_attraction"] = []
                            if poi_name not in c["must_see_attraction"]:
                                c["must_see_attraction"].append(poi_name)
                                print(f"[自动修正-时间约束] 将时间约束POI '{poi_name}' 添加到 must_see_attraction (数据库确认)")
                        else:
                            # 🔧 数据库都没有，用关键词推断（时间约束POI通常不会错）
                            if is_restaurant(poi_name):
                                if "must_visit_restaurant" not in c:
                                    c["must_visit_restaurant"] = []
                                if poi_name not in c["must_visit_restaurant"]:
                                    c["must_visit_restaurant"].append(poi_name)
                            elif is_hotel(poi_name):
                                if "must_live_hotel" not in c:
                                    c["must_live_hotel"] = []
                                if poi_name not in c["must_live_hotel"]:
                                    c["must_live_hotel"].append(poi_name)
                            else:
                                # 默认作为景点
                                if "must_see_attraction" not in c:
                                    c["must_see_attraction"] = []
                                if poi_name not in c["must_see_attraction"]:
                                    c["must_see_attraction"].append(poi_name)
            
            return c
        
        # 修正主约束
        main_constraints = fix_constraint_dict(main_constraints)
        
        # 修正每个需求分支
        if isinstance(requirement_list, list):
            requirement_list = [fix_constraint_dict(req) for req in requirement_list]
        
        return main_constraints, requirement_list

    def _restore_space_in_names(self, main_constraints: dict, requirement_list: list, nature_language: str) -> tuple:
        """
        从原始自然语言中恢复被LLM误合并（去掉内部空格）的名称。

        策略：
        - 在原文中抓取仅由中英数字/标点/空格构成的连续片段，过滤掉包含"和/或/、"的片段；
        - 对包含至少一个空格的片段，建立映射：remove_spaces(s) -> s；
        - 将约束中的名称列表与时间约束字典的 key，按映射回填带空格版本。
        """
        try:
            # 1) 构建空格还原映射
            space_map = {}
            # 允许的名称字符：中英数、连字符、点、括号、间隔符"·"、空格
            pattern = r"[\u4e00-\u9fa5A-Za-z0-9·\-\.（）()\s]+"
            for m in re.finditer(pattern, nature_language):
                frag = (m.group(0) or "").strip()
                if not frag:
                    continue
                if ' ' not in frag:
                    continue
                # 跳过明显的并列短语，以避免将"A 和 B"整体作为名称
                if any(sep in frag for sep in ['和', '或', '、']):
                    continue
                norm = frag.replace(' ', '')
                # 仅记录首个出现（最长优先可选，这里自然语言较短影响可忽略）
                if norm and norm not in space_map:
                    space_map[norm] = frag

            if not space_map:
                return main_constraints, requirement_list

            def restore_in_list(names_list):
                if not isinstance(names_list, list):
                    return names_list
                restored = []
                for name in names_list:
                    if isinstance(name, str):
                        key = name.replace(' ', '')
                        restored.append(space_map.get(key, name))
                    else:
                        restored.append(name)
                return restored

            def restore_in_time_dict(time_dict):
                if not isinstance(time_dict, dict):
                    return time_dict
                new_d = {}
                for k, v in time_dict.items():
                    new_k = space_map.get(k.replace(' ', ''), k) if isinstance(k, str) else k
                    new_d[new_k] = v
                return new_d

            def restore_in_constraint_dict(c: dict) -> dict:
                if not isinstance(c, dict):
                    return c
                list_keys = [
                    'must_see_attraction', 'must_not_see_attraction',
                    'must_visit_restaurant', 'must_not_visit_restaurant',
                    'must_live_hotel', 'must_not_live_hotel',
                ]
                for k in list_keys:
                    if k in c and c[k]:
                        c[k] = restore_in_list(c[k])

                # 时间与停留相关约束：修正 key
                time_keys = ['activities_arrive_time_dict', 'activities_leave_time_dict', 'activities_stay_time_dict', 'activities_visit_period_dict']
                for tk in time_keys:
                    if tk in c and c[tk]:
                        c[tk] = restore_in_time_dict(c[tk])
                return c

            # 修正主约束与各分支
            main_constraints = restore_in_constraint_dict(main_constraints)
            if isinstance(requirement_list, list):
                requirement_list = [restore_in_constraint_dict(req) for req in requirement_list]

            return main_constraints, requirement_list
        except Exception:
            # 任何异常不影响主流程
            return main_constraints, requirement_list
