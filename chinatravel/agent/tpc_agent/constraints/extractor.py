"""Constraint processing component (assembled by ConstraintPipeline)."""
import json
import re
from copy import deepcopy
from .schema import ALLOWED_CONSTRAINT_KEYS
from .prompts import generate_constraints
from .guardrails import repair_constraints

class ExtractionMixin:
    def _llm_extract_constraints(self, query: dict) -> tuple:
        """
        使用LLM从自然语言中提取结构化约束
        
        这是混合方案的核心创新：用LLM替代人工DSL标注
        """
        nature_language = query.get("nature_language", "")
        target_city = query.get("target_city", "")
        
        response_str = generate_constraints(self.llm, query, self.prompt_profile)
        
        # 🔧 调试：输出LLM原始响应
        print(f"\n[调试] LLM原始响应（前1000字符）:\n{response_str[:1000]}\n")
        
        try:
            response_json = json.loads(response_str)
            print(f"[调试] 解析后的JSON:\n{json.dumps(response_json, ensure_ascii=False, indent=2)}\n")

            # 增强健壮性：容忍 LLM 返回列表，自动选取最佳字典
            if isinstance(response_json, list):
                candidates = [x for x in response_json if isinstance(x, dict)]
                preferred = None
                # 优先包含 main_constraints 与 requirement_list 的对象
                for d in candidates:
                    if "main_constraints" in d and "requirement_list" in d:
                        preferred = d
                if preferred is None:
                    for d in candidates:
                        if "main_constraints" in d:
                            preferred = d
                            break
                if preferred is None and candidates:
                    preferred = candidates[-1]
                if preferred is not None:
                    print("[解析兼容] LLM返回列表，已选取其中的字典对象作为结果")
                    response_json = preferred

            # 增加健壮性检查：确保解析结果是字典
            if not isinstance(response_json, dict):
                raise json.JSONDecodeError("LLM did not return a valid JSON object.", response_str, 0)

            main_constraints = response_json.get("main_constraints", {})
            requirement_list = response_json.get("requirement_list", [])

            def _filter_allowed_keys(data: dict) -> dict:
                if not isinstance(data, dict):
                    return data
                return {k: v for k, v in data.items() if k in ALLOWED_CONSTRAINT_KEYS}

            # 🔧 过滤不在约束白名单中的字段，防止LLM返回无关键
            main_constraints = _filter_allowed_keys(main_constraints)
            if isinstance(requirement_list, list):
                filtered_branches = []
                for branch in requirement_list:
                    if isinstance(branch, dict):
                        filtered_branch = _filter_allowed_keys(branch)
                        filtered_branches.append(filtered_branch)
                    else:
                        filtered_branches.append(branch)
                requirement_list = filtered_branches
            
            # 🔧 安全检查：如果LLM返回的约束过于简单，触发降级
            # 修复：允许"main_constraints为空但requirement_list有内容"的合法情况
            main_has_content = any(k != 'all_satisfy' for k in main_constraints.keys())
            
            # 检查requirement_list是否有有效分支（过滤null/None/空值）
            req_has_content = False
            if requirement_list and isinstance(requirement_list, list):
                for branch in requirement_list:
                    if isinstance(branch, dict):
                        # 🔧 修复：不仅要求字段存在且非None，还需要确保不是空列表/空字符串
                        branch_keys = [k for k in branch.keys() 
                                     if k != 'all_satisfy' 
                                     and branch.get(k) is not None 
                                     and branch.get(k) != [] 
                                     and branch.get(k) != ''
                                     and branch.get(k) != {}]
                        if branch_keys:
                            req_has_content = True
                            break
            
            # 只有当 main_constraints 和 requirement_list 都为空时才降级
            if not main_has_content and not req_has_content:
                print(f"[警告] LLM返回的约束过于简单（main和requirement都无内容），触发降级到正则提取")
                raise json.JSONDecodeError("LLM返回约束不完整", response_str, 0)
            
            # 如果没有 requirement_list，则用 main_constraints 构建
            if not requirement_list and main_constraints:
                requirement_list = [deepcopy(main_constraints)]
            
            # 过滤掉 null 值
            main_constraints = {k: v for k, v in main_constraints.items() if v is not None}
            
            # 🔧 [最高优先级] 修正编号式OR逻辑，因为它会重构整个requirement_list
            # 必须在混合补充之前执行，避免main_constraints被污染
            main_constraints, requirement_list = self._fix_numbered_or_logic(
                main_constraints, requirement_list, nature_language, target_city
            )
            
            # 🔧 混合策略：用正则补充LLM可能遗漏的关键约束
            # 注意：对于编号OR逻辑，此时requirement_list已经被重构，不需要补充main_constraints
            is_numbered_or = (main_constraints.get("all_satisfy") is False and 
                            re.search(r'\n\s*\d+\.\s*', nature_language) and
                            isinstance(requirement_list, list) and len(requirement_list) > 1)
            
            if not is_numbered_or:
                # 非编号OR逻辑才执行混合补充（避免污染已拆分的分支）
                regex_constraints = self._extract_constraints_from_text(nature_language, target_city)
                
                # 合并策略：优先LLM，正则补充LLM遗漏的关键字段
                critical_keys = [
                    "transport_rules_by_distance", "activities_stay_time_dict",
                    "activities_arrive_time_dict", "activities_leave_time_dict", "activities_visit_period_dict",
                    "must_live_hotel_location_limit", "must_live_hotel_feature",
                    "must_visit_restaurant", "must_visit_restaurant_type",  # 🔧 添加餐厅名称
                    "must_not_visit_restaurant", "must_not_visit_restaurant_type",  # 🔧 添加餐厅名称
                    "must_see_attraction", "must_not_see_attraction",  # 🔧 添加景点名称
                    # 注意：hotel_budget 需要特殊处理（转换为人均价格），不在此列表中
                    "attraction_budget", "restaurant_budget",
                    "innercity_budget", "intercity_budget", "attraction_visit_order",
                    "bed_number", "room_number",
                    # 注意：must_live_hotel_price_per_person_per_night 也不补充（由 Critic 计算）
                    "must_not_innercity_transport",  # 🔧 新增：禁止的交通方式（否定表达）
                    # 🔧 新增：跨城交通正/负向约束，便于LLM遗漏时用正则补全
                    "must_depart_transport", "must_return_transport",
                    "must_not_depart_transport", "must_not_return_transport",
                    "merged_budget_pool",  # 🆕 新增：合并预算池
                ]
                
                # 🔧 防止名称与类型冲突的映射表
                skip_type_when_name_exists = {
                    "must_visit_restaurant_type": "must_visit_restaurant",
                    "must_not_visit_restaurant_type": "must_not_visit_restaurant",
                    "must_see_attraction_type": "must_see_attraction",
                    "must_not_see_attraction_type": "must_not_see_attraction"
                }
                
                for key in critical_keys:
                    # 🔧 优先级控制：已有具体名称时，跳过类型补充
                    if key in skip_type_when_name_exists:
                        name_key = skip_type_when_name_exists[key]
                        if main_constraints.get(name_key):
                            print(f"[混合提取] 跳过类型补充（已有具体名称{name_key}）: {key}")
                            continue
                    
                    # 🆕 特殊处理：merged_budget_pool（合并而非覆盖）
                    if key == "merged_budget_pool" and key in main_constraints and key in regex_constraints:
                        # 合并LLM和正则提取的合并预算
                        llm_pools = main_constraints[key] if isinstance(main_constraints[key], list) else []
                        regex_pools = regex_constraints[key] if isinstance(regex_constraints[key], list) else []
                        
                        # 🔧 智能去重：去掉数字后比较（"住宿吃饭预算" vs "住宿吃饭预算8000" 应该算重复）
                        def normalize_description(desc: str) -> str:
                            """去除数字和空格，保留核心文本"""
                            import re
                            return re.sub(r'[\d\s]+', '', desc)
                        
                        seen_desc_normalized = {normalize_description(p.get('description', '')) for p in llm_pools}
                        
                        for pool in regex_pools:
                            pool_desc = pool.get('description', '')
                            pool_desc_normalized = normalize_description(pool_desc)
                            
                            if pool_desc_normalized not in seen_desc_normalized:
                                llm_pools.append(pool)
                                print(f"[混合提取] 正则补充合并预算: '{pool_desc}' = {pool.get('total')}元")
                                seen_desc_normalized.add(pool_desc_normalized)
                            else:
                                print(f"[混合提取] 跳过重复的合并预算: '{pool_desc}'（已存在类似描述）")
                        
                        main_constraints[key] = llm_pools
                        if requirement_list and isinstance(requirement_list[0], dict):
                            requirement_list[0][key] = llm_pools
                        continue
                    
                    # 🔧 特殊处理：时间约束字典（字典键级别合并，修复LLM错误值）
                    time_dict_keys = ["activities_leave_time_dict", "activities_arrive_time_dict", 
                                     "activities_stay_time_dict", "activities_visit_period_dict"]
                    
                    if key in time_dict_keys and key in regex_constraints:
                        llm_dict = main_constraints.get(key, {}) if isinstance(main_constraints.get(key), dict) else {}
                        regex_dict = regex_constraints[key] if isinstance(regex_constraints[key], dict) else {}
                        
                        # 🔧 关键修复：键级别合并，正则值优先（更准确）
                        merged_dict = dict(llm_dict)  # 复制LLM的字典
                        for poi_key, time_value in regex_dict.items():
                            if poi_key in merged_dict:
                                # 键冲突：比较两个值，选择更合理的
                                llm_value = merged_dict[poi_key]
                                # 对于"hotel"特殊键，正则提取更准确（基于规则），覆盖LLM值
                                if poi_key == "hotel":
                                    print(f"[混合提取-时间字典冲突] {key}['{poi_key}']: LLM={llm_value}, 正则={time_value}，使用正则值（更准确）")
                                    merged_dict[poi_key] = time_value
                                else:
                                    # 其他POI：保留LLM值（可能经过Critic校正）
                                    print(f"[混合提取-时间字典] {key}['{poi_key}']: 保留LLM值={llm_value}（正则值={time_value}）")
                            else:
                                # 无冲突：直接添加正则提取的键
                                print(f"[混合提取-时间字典] 补充缺失键: {key}['{poi_key}'] = {time_value}")
                                merged_dict[poi_key] = time_value
                        
                        if merged_dict:
                            main_constraints[key] = merged_dict
                            # 同时更新 requirement_list
                            if requirement_list and isinstance(requirement_list[0], dict):
                                requirement_list[0][key] = merged_dict
                        continue
                    
                    # 🔧 特殊处理：景点/餐厅名称需要合并（不是覆盖）
                    list_merge_keys = ["must_see_attraction", "must_not_see_attraction", 
                                      "must_visit_restaurant", "must_not_visit_restaurant"]
                    
                    if key in list_merge_keys and key in main_constraints and key in regex_constraints:
                        # 合并正则提取的景点到LLM提取的列表
                        llm_items = main_constraints[key] if isinstance(main_constraints[key], list) else []
                        regex_items = regex_constraints[key] if isinstance(regex_constraints[key], list) else []
                        
                        # 找出LLM遗漏的项
                        missing_items = [item for item in regex_items if item not in llm_items]
                        
                        if missing_items:
                            print(f"[混合提取] 合并正则补充的{key}: {missing_items} (LLM已有: {llm_items})")
                            main_constraints[key] = llm_items + missing_items
                            # 同时更新 requirement_list
                            if requirement_list and isinstance(requirement_list[0], dict):
                                requirement_list[0][key] = llm_items + missing_items
                    elif key not in main_constraints and key in regex_constraints:
                        print(f"[混合提取] 正则补充遗漏字段: {key} = {regex_constraints[key]}")
                        main_constraints[key] = regex_constraints[key]
                        # 同时更新 requirement_list
                        if requirement_list:
                            requirement_list[0][key] = regex_constraints[key]
            else:
                print(f"[混合提取] 检测到编号OR逻辑，跳过混合补充（分支已独立生成）")
            
            # 🔧 修正LLM的POI类型误判（餐厅被误识别为酒店）
            main_constraints, requirement_list = self._fix_poi_type_misclassification(
                main_constraints, requirement_list, target_city
            )
            
            # 🔧 修正房型约束的错误提取（"双床房"被误识别为hotel_feature）
            main_constraints, requirement_list = self._fix_room_type_extraction(
                main_constraints, requirement_list, nature_language
            )
            
            # 🔧 修正星级酒店被误判为"位置超好"特征
            main_constraints, requirement_list = self._fix_star_rating_to_location_mapping(
                main_constraints, requirement_list, nature_language
            )
            
            # 🔧 修正菜系类型被泛化或遗漏（如"吃小吃"被映射为"湖北菜"）
            main_constraints, requirement_list = self._fix_cuisine_type_missing(
                main_constraints, requirement_list, nature_language
            )
            
            # 🔧 修正无效的餐厅类型（如"辣"不是菜系）
            main_constraints, requirement_list = self._fix_invalid_restaurant_types(
                main_constraints, requirement_list, nature_language
            )
            
            # 🔧 修正LLM过度推理的餐厅类型（删除原文中未明确提及的类型）
            main_constraints, requirement_list = repair_constraints(main_constraints, requirement_list, query, self.attraction_names_for_repair(query))
            main_constraints, requirement_list = self._fix_inferred_restaurant_types(
                main_constraints, requirement_list, nature_language, target_city=target_city
            )
            
            # 🔧 修正括号名称缺失（"观光夜市(威尼斯水城之夜)" → "威尼斯水城之夜"）
            main_constraints, requirement_list = self._fix_parenthesis_name_extraction(
                main_constraints, requirement_list, nature_language
            )
            
            # 🔧 修正OR逻辑解析错误（餐厅选择等）
            main_constraints, requirement_list = self._fix_or_logic_parsing(
                main_constraints, requirement_list, nature_language
            )
            
            # 🔧 修正类型列举被误判为OR逻辑（如"历史景点或自然风景"应该是AND）
            main_constraints, requirement_list = self._fix_type_enumeration_or_logic(
                main_constraints, requirement_list, nature_language
            )
            
            # 🔧 修正交通方式被误判为OR逻辑（如"地铁或打车"应该是AND）
            main_constraints, requirement_list = self._fix_transport_or_logic(
                main_constraints, requirement_list, nature_language
            )
            
            # 🔧 编号OR逻辑重构后，需要再次对新分支执行POI类型纠错（确保时间约束POI加入must列表）
            main_constraints, requirement_list = self._fix_poi_type_misclassification(
                main_constraints, requirement_list, target_city
            )
            
            # 🔧 新增：修正"除了X"否定表达的预算误判（在Critic之前执行，避免冲突）
            main_constraints, requirement_list = self._fix_exclusion_budget_parsing(
                main_constraints, requirement_list, nature_language
            )
            
            # 🔧 新增：修正交通否定表达被误判为肯定约束（"不打车"→"只能走路"）
            main_constraints, requirement_list = self._fix_negative_transport_misinterpretation(
                main_constraints, requirement_list, nature_language
            )

            # 🔧 最后修正时间约束语义，确保所有分支都正确
            main_constraints, requirement_list = self._fix_time_constraint_parsing(
                main_constraints, requirement_list, nature_language
            )

            # 🔧 空格还原：将被LLM误合并的带空格名称从原文中恢复
            main_constraints, requirement_list = self._restore_space_in_names(
                main_constraints, requirement_list, nature_language
            )

            # 🔧 新增：验证交通约束是否在原文中明确提及（防止LLM错误推断）
            # 例如："一日游"不应该推断为必须坐火车
            # 🔧 关键修复：先判断是否为自动补全，再进行验证
            nature_language = query.get('nature_language', '')
            if nature_language:
                # 🔧 修复：显示完整原文（或至少显示前200字符 + 省略号）
                if len(nature_language) <= 200:
                    print(f"[调试] 验证交通约束，原文: {nature_language}")
                else:
                    print(f"[调试] 验证交通约束，原文（前200字）: {nature_language[:200]}...")
                # 🔧 重要：在补全之前，先检查当前状态（用于后续判断是否为自动补全）
                depart_transport_before_completion = main_constraints.get("must_depart_transport", [])
                return_transport_before_completion = main_constraints.get("must_return_transport", [])
                
                # 🔧 交通方式对称补全（非编号OR场景）
                try:
                    if not is_numbered_or:
                        # 检测是否明确说明往返
                        is_round_trip = bool(re.search(r'往返|双程|来回', nature_language))
                        
                        if is_round_trip:
                            def _sync_direction(mc: dict, rl: list, a: str, b: str):
                                if isinstance(mc.get(a), list) and not mc.get(b):
                                    mc[b] = list(mc[a])
                                    if rl and isinstance(rl[0], dict):
                                        rl[0][b] = list(mc[a])

                            _sync_direction(main_constraints, requirement_list, "must_depart_transport", "must_return_transport")
                            _sync_direction(main_constraints, requirement_list, "must_return_transport", "must_depart_transport")
                            _sync_direction(main_constraints, requirement_list, "must_not_depart_transport", "must_not_return_transport")
                            _sync_direction(main_constraints, requirement_list, "must_not_return_transport", "must_not_depart_transport")

                        # 新增：即使未明确说"往返"，如出现"坐飞机去/坐火车去"，也应使往返保持一致
                        def _force_round_trip_if_single_spec(mc: dict, rl: list):
                            dep = mc.get("must_depart_transport")
                            ret = mc.get("must_return_transport")
                            if isinstance(dep, list) and dep and not ret:
                                mc["must_return_transport"] = list(dep)
                                if rl and isinstance(rl[0], dict):
                                    rl[0]["must_return_transport"] = list(dep)
                                print(f"[交通对称补全] 去程={dep}，自动补全返程")
                            elif isinstance(ret, list) and ret and not dep:
                                mc["must_depart_transport"] = list(ret)
                                if rl and isinstance(rl[0], dict):
                                    rl[0]["must_depart_transport"] = list(ret)
                                print(f"[交通对称补全] 返程={ret}，自动补全去程")

                        _force_round_trip_if_single_spec(main_constraints, requirement_list)
                except Exception:
                    pass
                
                # 定义明确的交通方式关键词
                transport_keywords = {
                    'train': ['火车', '高铁', '动车', '列车', 'train', '双卧', '火车票', '高铁票', '动车票', '列车票'],  # 双卧=往返火车卧铺，增加票类表达
                    'airplane': ['飞机', '航班', 'airplane', 'flight', '双飞', '机票', '飞机票', '航班票']  # 双飞=往返飞机，增加票类表达
                }
                
                # 检查去程约束
                if main_constraints.get("must_depart_transport"):
                    depart_modes = main_constraints["must_depart_transport"]
                    valid_modes = []
                    for mode in depart_modes:
                        if mode in transport_keywords:
                            # 检查原文中是否包含该交通方式的关键词
                            keywords = transport_keywords[mode]
                            # 查找模式（支持多种表述）：
                            # 1. 动词形式：坐火车、乘飞机、选择高铁、搭乘动车
                            # 2. 名词形式：到XX高铁、从XX火车、飞机往返、XX到YY高铁、从A到B高铁
                            # 3. 裸关键词（宽松）：直接出现交通工具名称
                            # 🔧 使用简单的字符串包含匹配，避免正则问题
                            has_explicit_mention = any(
                                kw in nature_language  # 只要提到关键词就认为有效
                                for kw in keywords
                            )
                            if has_explicit_mention:
                                matched_keyword = next((kw for kw in keywords if kw in nature_language), None)
                                print(f"[自动修正] 保留去程交通约束 '{mode}'：原文中包含关键词 '{matched_keyword}'")
                                valid_modes.append(mode)
                            else:
                                print(f"[自动修正] 清除去程交通约束 '{mode}'：原文中未明确提及（关键词: {keywords}）")
                    
                    if valid_modes:
                        main_constraints["must_depart_transport"] = valid_modes
                        if requirement_list and isinstance(requirement_list[0], dict):
                            requirement_list[0]["must_depart_transport"] = valid_modes
                    else:
                        main_constraints.pop("must_depart_transport", None)
                        if requirement_list and isinstance(requirement_list[0], dict):
                            requirement_list[0].pop("must_depart_transport", None)
                        print(f"[自动修正] 清除所有去程交通约束：原文中未明确提及交通方式")
                
                # 🔧 关键修复：如果返程是自动补全的，则无条件保留
                # 判断标准：补全前返程为空，补全后返程与去程相同
                is_auto_completed = (
                    not return_transport_before_completion and  # 补全前返程为空
                    depart_transport_before_completion and      # 补全前去程有值
                    main_constraints.get("must_return_transport") == main_constraints.get("must_depart_transport")  # 补全后两者相同
                )
                
                if is_auto_completed and main_constraints.get("must_depart_transport"):
                    # 自动补全的返程应该与（验证后的）去程保持一致
                    main_constraints["must_return_transport"] = list(main_constraints["must_depart_transport"])
                    if requirement_list and isinstance(requirement_list[0], dict):
                        requirement_list[0]["must_return_transport"] = list(main_constraints["must_depart_transport"])
                    print(f"[自动修正] 保留自动补全的返程交通方式: {main_constraints['must_return_transport']}（与去程相同）")
                elif main_constraints.get("must_return_transport"):
                    # 只有在返程约束不是自动补全时，才进行严格验证（说明是用户单独指定的）
                    return_modes = main_constraints["must_return_transport"]
                    valid_modes = []
                    for mode in return_modes:
                        if mode in transport_keywords:
                            keywords = transport_keywords[mode]
                            # 查找模式（支持多种表述）：
                            # 1. 明确返程表达：坐火车回、乘飞机返程
                            # 2. 往返表达：往返都坐高铁、飞机往返
                            # 3. 裸关键词（返程通常继承去程）：直接出现"高铁"、"火车"、"飞机"
                            has_explicit_mention = any(
                                re.search(rf'(坐|乘|搭乘|选择|乘坐|搭乘).*?{re.escape(kw)}.*?(回|返程|返回)', nature_language) or
                                re.search(rf'(回|返程|返回).*?(坐|乘|搭乘).*?{re.escape(kw)}', nature_language) or
                                re.search(rf'往返.*?{re.escape(kw)}', nature_language) or
                                re.search(rf'{re.escape(kw)}', nature_language)  # 裸关键词（宽松匹配）
                                for kw in keywords
                            )
                            if has_explicit_mention:
                                valid_modes.append(mode)
                            else:
                                print(f"[自动修正] 清除返程交通约束 '{mode}'：原文中未明确提及")
                    
                    if valid_modes:
                        main_constraints["must_return_transport"] = valid_modes
                        if requirement_list and isinstance(requirement_list[0], dict):
                            requirement_list[0]["must_return_transport"] = valid_modes
                    else:
                        main_constraints.pop("must_return_transport", None)
                        if requirement_list and isinstance(requirement_list[0], dict):
                            requirement_list[0].pop("must_return_transport", None)
                        print(f"[自动修正] 清除所有返程交通约束：原文中未明确提及交通方式")

            # 🔧 同步 only_free_attractions 到所有 requirement 分支，防止验证阶段缺失
            if main_constraints.get("only_free_attractions") is True and isinstance(requirement_list, list):
                for i in range(len(requirement_list)):
                    if isinstance(requirement_list[i], dict):
                        requirement_list[i]["only_free_attractions"] = True
            
            return repair_constraints(main_constraints, requirement_list, query, self.attraction_names_for_repair(query))
        except json.JSONDecodeError as e:
            print(f"LLM返回的JSON解析失败: {e}")
            print(f"原始响应: {response_str[:500]}")
            
            # 降级方案：尝试用正则提取关键信息
            main, branches = self._regex_fallback_extract(nature_language, target_city)
            return repair_constraints(main, branches, query, self.attraction_names_for_repair(query))
