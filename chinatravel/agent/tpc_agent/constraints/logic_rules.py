"""Constraint processing component (assembled by ConstraintPipeline)."""
import json
import re
from copy import deepcopy

class LogicRulesMixin:
    def _fix_or_logic_parsing(self, main_constraints: dict, requirement_list: list, nature_language: str) -> tuple:
        """
        修正OR逻辑解析错误
        
        问题：LLM可能将"希望尝试以下餐厅之一：A 或 B 或 C"解析为
        must_visit_restaurant: [A, B, C] 而不是创建3个独立分支
        
        修正：精确识别哪个字段的OR逻辑，只拆分那个字段
        """
        # 精确检测特定字段的OR逻辑
        field_patterns = {
            'must_visit_restaurant': [
                r'餐厅之一[：:]\s*(.+?)(?:\n|$)',
                r'以下餐厅之一[：:]\s*(.+?)(?:\n|$)',
                r'尝试以下餐厅之一[：:]\s*(.+?)(?:\n|$)',
            ],
            'must_see_attraction': [
                r'景点之一[：:]\s*(.+?)(?:\n|$)',
                r'以下景点之一[：:]\s*(.+?)(?:\n|$)',
                r'游览以下景点之一[：:]\s*(.+?)(?:\n|$)',
            ],
            'must_live_hotel': [
                r'酒店之一(.+?)(?:\n|$)',
                r'以下酒店之一(.+?)(?:\n|$)',
                r'入住以下酒店之一(.+?)(?:\n|$)',
            ],
        }
        
        # 检查每个字段是否有OR逻辑
        for field, patterns in field_patterns.items():
            for pattern in patterns:
                match = re.search(pattern, nature_language)
                if match:
                    # 找到了OR逻辑，提取选项
                    options_str = match.group(1)
                    # 使用"或"分割选项
                    options = re.split(r'\s+或\s+', options_str)
                    
                    if len(options) > 1:
                        print(f"[自动修正] 检测到{field}的OR逻辑，选项: {options}")
                        # 无论 LLM 是否产出该字段，都强制构造分支
                        new_requirement_list = []
                        for option in options:
                            option = option.strip()
                            if not option:
                                continue
                            new_branch = {field: [option]}
                            # 保留其他约束（除了当前拆分的字段与 all_satisfy）
                            for key, value in main_constraints.items():
                                if key != field and key != 'all_satisfy' and value is not None:
                                    new_branch[key] = value
                            new_requirement_list.append(new_branch)

                        # 更新 main_constraints：移除被拆分字段，设置 all_satisfy=False
                        new_main_constraints = {k: v for k, v in main_constraints.items() if k != field}
                        new_main_constraints["all_satisfy"] = False

                        print(f"[自动修正] 创建了 {len(new_requirement_list)} 个独立分支")
                        return new_main_constraints, new_requirement_list
        
        return main_constraints, requirement_list

    def _fix_transport_or_logic(self, main_constraints: dict, requirement_list: list, nature_language: str) -> tuple:
        """
        修正交通方式被误判为OR逻辑
        
        问题：LLM将"地铁或打车出行"误判为OR逻辑（要么地铁，要么打车）
        正确理解：这是交通方式选择（地铁和打车都可以用），应该是AND逻辑
        
        判断依据：
        1. all_satisfy: false（OR逻辑）
        2. 分支只包含 must_innercity_transport（且值只有单个交通方式）
        3. 没有编号格式（"1. 2."）
        4. 原文中没有"任意一个"、"满足其一"等明确的OR关键词
        
        修正策略：合并所有分支的交通方式到一个列表，设置all_satisfy: true
        """
        is_or_logic = main_constraints.get("all_satisfy") is False
        
        if not is_or_logic or not isinstance(requirement_list, list) or len(requirement_list) < 2:
            return main_constraints, requirement_list
        
        # 检查是否是编号式OR逻辑（如"1. ... 2. ..."）
        has_numbered_format = re.search(r'\n\s*\d+\.\s*', nature_language)
        if has_numbered_format:
            # 编号式OR逻辑是真正的OR，不修正
            return main_constraints, requirement_list
        
        # 检查是否有明确的OR关键词（"任意一个"、"满足其一"等）
        or_keywords = [r'任意一个', r'满足其一', r'以下之一', r'下列之一', r'其中一个']
        has_or_keywords = any(re.search(keyword, nature_language) for keyword in or_keywords)
        if has_or_keywords:
            # 有明确OR关键词，不修正
            return main_constraints, requirement_list
        
        # 检查是否所有分支都只包含 must_innercity_transport（且每个分支只有单个交通方式）
        all_branches_transport_only = True
        transport_modes = []
        
        for branch in requirement_list:
            if not isinstance(branch, dict):
                all_branches_transport_only = False
                break
            
            # 检查分支的key（排除all_satisfy和公共约束）
            branch_specific_keys = [k for k in branch.keys() 
                                   if k not in ['all_satisfy', 'overall_budget', 'bed_number', 'room_number']]
            
            # 如果分支除了公共约束外只有 must_innercity_transport
            if branch_specific_keys == ['must_innercity_transport']:
                modes = branch.get('must_innercity_transport', [])
                if isinstance(modes, list) and len(modes) == 1:
                    transport_modes.append(modes[0])
                else:
                    all_branches_transport_only = False
                    break
            else:
                # 分支包含其他约束，不是交通OR
                all_branches_transport_only = False
                break
        
        # 如果检测到是交通方式的OR误判
        if all_branches_transport_only and len(transport_modes) >= 2:
            print(f"[自动修正-交通OR误判] 检测到{len(transport_modes)}个交通方式被误判为OR逻辑：{transport_modes}")
            print(f"[自动修正-交通OR误判] 正确理解：'地铁或打车'表示两种都可以用（AND逻辑）")
            
            # 合并所有交通方式到一个列表
            new_main_constraints = {"all_satisfy": True}
            new_main_constraints["must_innercity_transport"] = transport_modes
            
            # 保留其他公共约束
            common_keys = ['overall_budget', 'bed_number', 'room_number']
            for key in common_keys:
                if requirement_list and isinstance(requirement_list[0], dict) and key in requirement_list[0]:
                    new_main_constraints[key] = requirement_list[0][key]
            
            # 保留main_constraints中的其他约束
            for key, value in main_constraints.items():
                if key != 'all_satisfy' and key not in new_main_constraints and value is not None:
                    new_main_constraints[key] = value
            
            # 创建新的requirement_list（单个分支）
            new_requirement_list = [deepcopy(new_main_constraints)]
            
            print(f"[自动修正-交通OR误判] 已转换为AND逻辑，合并后的约束: {json.dumps(new_main_constraints, ensure_ascii=False)}")
            
            return new_main_constraints, new_requirement_list
        
        return main_constraints, requirement_list

    def _fix_type_enumeration_or_logic(self, main_constraints: dict, requirement_list: list, nature_language: str) -> tuple:
        """
        修正类型列举被误判为OR逻辑
        
        问题：LLM将"希望游览历史景点或自然风景"误判为OR逻辑（要么历史，要么自然）
        正确理解：这是类型列举（既要历史，也要自然），应该是AND逻辑
        
        判断依据：
        1. all_satisfy: false（OR逻辑）
        2. 分支只包含类型约束（must_see_attraction_type 或 must_visit_restaurant_type）
        3. 没有编号格式（"1. 2."）
        4. 原文中没有"任意一个"、"满足其一"等明确的OR关键词
        
        修正策略：合并所有分支的类型约束到main_constraints，设置all_satisfy: true
        """
        is_or_logic = main_constraints.get("all_satisfy") is False
        
        if not is_or_logic or not isinstance(requirement_list, list) or len(requirement_list) < 2:
            return main_constraints, requirement_list
        
        # 检查是否是编号式OR逻辑（如"1. ... 2. ..."）
        has_numbered_format = re.search(r'\n\s*\d+\.\s*', nature_language)
        if has_numbered_format:
            # 编号式OR逻辑是真正的OR，不修正
            return main_constraints, requirement_list
        
        # 检查是否有明确的OR关键词（"任意一个"、"满足其一"等）
        or_keywords = [r'任意一个', r'满足其一', r'以下之一', r'下列之一', r'其中一个']
        has_or_keywords = any(re.search(keyword, nature_language) for keyword in or_keywords)
        if has_or_keywords:
            # 有明确OR关键词，不修正
            return main_constraints, requirement_list
        
        # 统计所有分支，检查是否每个分支都只包含单一类型的约束（且互不冲突）
        # 如果是这种情况，很可能是LLM将所有约束拆分了
        all_branches_simple = True
        constraint_types_in_branches = set()
        
        # 🔧 新增：检测交通工具列举（如"地铁或打车"）被误判为OR逻辑
        # 判断标准：所有分支的差异只在 must_innercity_transport 字段
        all_same_except_transport = True
        transport_values = []
        base_constraints = None
        
        for branch in requirement_list:
            if not isinstance(branch, dict):
                all_branches_simple = False
                all_same_except_transport = False
                break
            
            # 统计分支中的约束类型数量（排除all_satisfy）
            branch_keys = [k for k in branch.keys() if k != 'all_satisfy']
            
            # 如果分支包含多个约束，说明不是简单拆分
            if len(branch_keys) > 2:
                all_branches_simple = False
            
            # 记录约束类型
            for key in branch_keys:
                constraint_types_in_branches.add(key)
            
            # 🔧 检测交通工具列举
            if 'must_innercity_transport' in branch:
                # 提取该分支的交通方式
                if isinstance(branch['must_innercity_transport'], list):
                    transport_values.extend(branch['must_innercity_transport'])
                
                # 检查其他字段是否相同
                branch_without_transport = {k: v for k, v in branch.items() if k not in ['must_innercity_transport', 'all_satisfy']}
                if base_constraints is None:
                    base_constraints = branch_without_transport
                elif base_constraints != branch_without_transport:
                    all_same_except_transport = False
        
        # 如果所有分支都很简单，且没有重复的约束类型，说明是误判的OR逻辑
        if all_branches_simple and len(constraint_types_in_branches) == len(requirement_list):
            print(f"[自动修正-OR误判] 检测到{len(requirement_list)}个简单分支被误判为OR逻辑（每个分支只有单一约束）")
            print(f"[自动修正-OR误判] 约束类型: {constraint_types_in_branches}")
            
            # 合并所有分支的约束到main_constraints
            new_main_constraints = {"all_satisfy": True}
            
            for branch in requirement_list:
                if isinstance(branch, dict):
                    for key, value in branch.items():
                        if key == 'all_satisfy':
                            continue
                        
                        if key in new_main_constraints and key in ['must_see_attraction_type', 'must_visit_restaurant_type']:
                            # 类型约束需要合并（列表拼接）
                            if isinstance(new_main_constraints[key], list) and isinstance(value, list):
                                new_main_constraints[key].extend(value)
                        else:
                            # 其他约束直接设置
                            new_main_constraints[key] = value
            
            # 保留main_constraints中已有的非all_satisfy字段
            for key, value in main_constraints.items():
                if key != 'all_satisfy' and value is not None:
                    if key not in new_main_constraints:
                        new_main_constraints[key] = value
            
            # 创建新的requirement_list（单个分支，包含所有约束）
            new_requirement_list = [deepcopy(new_main_constraints)]
            
            print(f"[自动修正-OR误判] 已转换为AND逻辑，合并后的约束: {json.dumps(new_main_constraints, ensure_ascii=False)}")
            
            return new_main_constraints, new_requirement_list
        
        return main_constraints, requirement_list

    def _fix_numbered_or_logic(self, main_constraints: dict, requirement_list: list, nature_language: str, target_city: str = "") -> tuple:
        """
        修正LLM未能正确解析 "1. ... 2. ..." 格式的OR逻辑
        
        问题：LLM有时会将所有约束合并，而不是为每个编号的条件创建独立分支
        修正：如果检测到 all_satisfy: false 和编号列表格式，则强制用正则重新分割并解析
        """
        is_or_logic = main_constraints.get("all_satisfy") is False
        has_numbered_list = re.search(r'\n\s*\d+\.\s*', nature_language)
        
        if not (is_or_logic and has_numbered_list):
            return main_constraints, requirement_list

        parts = re.split(r'\n\s*\d+\.\s*', nature_language)
        
        if len(parts) > 1:
            print(f"[自动修正] 检测到编号式OR逻辑，强制重新生成分支...")
            # 第一个元素是 "要求满足以下任意一个：" 之类的前导文本，丢弃
            parts = parts[1:]
            
            new_requirement_list = []
            for part in parts:
                part = part.strip()
                if not part:
                    continue
                
                # 统一调用新的提取器
                sub_constraint = self._extract_constraints_from_text(part, target_city, full_query=nature_language)

                if sub_constraint:
                    new_requirement_list.append(sub_constraint)
            
            if len(new_requirement_list) > 1 and len(new_requirement_list) == len(parts):
                # 清理 main_constraints，只保留 all_satisfy
                new_main_constraints = {"all_satisfy": False}
                print(f"[自动修正] 成功创建 {len(new_requirement_list)} 个独立分支: {json.dumps(new_requirement_list, ensure_ascii=False, indent=2)}")
                return new_main_constraints, new_requirement_list

        return main_constraints, requirement_list

    def _fix_negative_transport_misinterpretation(self, main_constraints: dict, requirement_list: list, nature_language: str) -> tuple:
        """
        修正LLM将"不打车"误判为"只能走路"的问题
        
        问题：
        - "不打车" → LLM误判为 must_innercity_transport: ["walk"]（只能走路）
        - 正确：must_not_innercity_transport: ["taxi"]（禁止打车，但可以地铁/步行）
        
        修正策略：
        - 检测原文中的否定表达（"不打车"、"不坐地铁"等）
        - 如果LLM提取的 must_innercity_transport 是推理出的唯一方式 → 删除并改为 must_not
        """
        # 否定表达模式（交通方式 → 对应的错误推理方式）
        negative_patterns = [
            {
                'pattern': r'不(?:打车|坐出租车|叫车|用出租车|要出租车)',
                'forbidden_mode': 'taxi',
                'wrongly_inferred': ['walk', 'metro'],  # LLM可能推理出的"剩余方式"
                'description': '不打车'
            },
            {
                'pattern': r'不(?:坐|乘|乘坐|搭|搭乘)\s*地铁',
                'forbidden_mode': 'metro',
                'wrongly_inferred': ['walk', 'taxi'],
                'description': '不坐地铁'
            },
            {
                'pattern': r'不(?:走路|步行)',
                'forbidden_mode': 'walk',
                'wrongly_inferred': ['metro', 'taxi'],
                'description': '不走路'
            },
        ]
        
        def fix_single_constraint(c: dict) -> dict:
            """修正单个约束字典"""
            if not isinstance(c, dict):
                return c
            
            must_transports = c.get('must_innercity_transport', [])
            must_not_transports = c.get('must_not_innercity_transport', [])
            
            # 如果没有 must_innercity_transport，无需修正
            if not must_transports:
                return c
            
            for neg_info in negative_patterns:
                pattern = neg_info['pattern']
                forbidden_mode = neg_info['forbidden_mode']
                wrongly_inferred = neg_info['wrongly_inferred']
                description = neg_info['description']
                
                # 检查是否匹配否定表达
                if not re.search(pattern, nature_language):
                    continue
                
                # 检查是否有错误推理
                # 条件1：must_innercity_transport 中只有一个方式，且是推理出的方式
                # 条件2：must_not 中没有正确的禁止约束
                if len(must_transports) == 1 and must_transports[0] in wrongly_inferred:
                    inferred_mode = must_transports[0]
                    
                    # 同时检查用户是否明确说了"只能X"（如果有，则不修正）
                    explicit_only_patterns = [
                        rf'只(?:能|使用|坐|乘坐|走)\s*{inferred_mode}',
                        rf'只(?:能|使用|坐|乘坐|走)\s*(?:地铁|出租车|步行|打车)',
                    ]
                    has_explicit_only = any(re.search(p, nature_language) for p in explicit_only_patterns)
                    
                    if has_explicit_only:
                        # 用户明确说"只能X"，不修正
                        continue
                    
                    print(f"[自动修正-交通否定误判] 检测到LLM过度推理")
                    print(f"  原文: '{description}'")
                    print(f"  ❌ LLM理解: must_innercity_transport: ['{inferred_mode}']（只能{inferred_mode}）")
                    print(f"  ✅ 正确理解: must_not_innercity_transport: ['{forbidden_mode}']（禁止{forbidden_mode}，但可以用其他方式）")
                    
                    # 删除错误的 must 约束
                    c.pop('must_innercity_transport', None)
                    
                    # 添加正确的 must_not 约束
                    if 'must_not_innercity_transport' not in c:
                        c['must_not_innercity_transport'] = []
                    
                    if forbidden_mode not in c['must_not_innercity_transport']:
                        c['must_not_innercity_transport'].append(forbidden_mode)
                    
                    print(f"  → 已修正为 must_not_innercity_transport: {c['must_not_innercity_transport']}")
                    
                    # 只处理第一个匹配，避免重复
                    break
            
            return c
        
        # 修正 main_constraints
        main_constraints = fix_single_constraint(main_constraints)
        
        # 修正 requirement_list 中的每个分支
        if isinstance(requirement_list, list):
            for i in range(len(requirement_list)):
                if isinstance(requirement_list[i], dict):
                    requirement_list[i] = fix_single_constraint(requirement_list[i])
        
        return main_constraints, requirement_list

    def _fix_time_constraint_parsing(self, main_constraints: dict, requirement_list: list, nature_language: str) -> tuple:
        """
        修正时间约束的语义错误，确保 "不早于" -> late, "不晚于" -> early
        """
        # 从原文中提取正确的时间约束
        correct_leave_times = {}
        for match in re.finditer(r'(?:不早于|(?<!不)晚于)(\d{1,2}):(\d{2})离开(.+?)(?:[，。\n]|$)', nature_language):
            poi_name = match.group(3).strip()
            correct_leave_times[poi_name] = 'late'
        for match in re.finditer(r'(?:不晚于|(?<!不)早于)(\d{1,2}):(\d{2})离开(.+?)(?:[，。\n]|$)', nature_language):
            poi_name = match.group(3).strip()
            correct_leave_times[poi_name] = 'early'

        correct_arrive_times = {}
        for match in re.finditer(r'(?:不早于|(?<!不)晚于)(\d{1,2}):(\d{2})到达(.+?)(?:[，。\n]|$)', nature_language):
            poi_name = match.group(3).strip()
            correct_arrive_times[poi_name] = 'late'
        for match in re.finditer(r'(?:不晚于|(?<!不)早于)(\d{1,2}):(\d{2})到达(.+?)(?:[，。\n]|$)', nature_language):
            poi_name = match.group(3).strip()
            correct_arrive_times[poi_name] = 'early'

        def fix_time_dict(time_dict: dict, correct_modes: dict):
            if not isinstance(time_dict, dict):
                return time_dict
            
            for poi, value in list(time_dict.items()):
                mode = value[0]
                if poi in correct_modes and mode != correct_modes[poi]:
                    print(f"[自动修正] 时间约束语义修正: '{poi}' 的模式从 '{mode}' 修正为 '{correct_modes[poi]}'.")
                    time_dict[poi][0] = correct_modes[poi]
            return time_dict

        def fix_in_constraint_dict(c: dict) -> dict:
            if not isinstance(c, dict): return c
            if "activities_arrive_time_dict" in c and c["activities_arrive_time_dict"]:
                c["activities_arrive_time_dict"] = fix_time_dict(c["activities_arrive_time_dict"], correct_arrive_times)
            if "activities_leave_time_dict" in c and c["activities_leave_time_dict"]:
                c["activities_leave_time_dict"] = fix_time_dict(c["activities_leave_time_dict"], correct_leave_times)
            return c

        main_constraints = fix_in_constraint_dict(main_constraints)
        if isinstance(requirement_list, list):
            requirement_list = [fix_in_constraint_dict(req) for req in requirement_list]
        
        return main_constraints, requirement_list
