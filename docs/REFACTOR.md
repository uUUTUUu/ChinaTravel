# ChinaTravel 求解器重构与预算池更新

## 架构

```text
chinatravel/agent/tpc_agent/
├── tpc_agent.py               # 兼容入口：约束提取 → 规划
├── tpc_llm.py                 # LLM 适配
├── constraints/
│   ├── pipeline.py            # 约束提取、校正及同步
│   ├── prompts.py             # Prompt profile
│   ├── schema.py              # 约束字段
│   ├── extractor.py           # LLM / 规则提取
│   ├── catalog.py             # POI 数据
│   ├── entity_linker.py        # 实体定位与二次校验
│   ├── poi_context.py         # 候选检索与上下文提示
│   ├── critic.py              # 规则校正
│   ├── guardrails.py          # 证据驱动的确定性修复
│   └── *_rules.py             # 分类规则
├── solver/
│   ├── planner.py             # SymbolicPlanner 组装入口
│   ├── execution.py           # 独立执行、日志和备选结果
│   ├── constraint_keys.py     # OR 分支需恢复的约束字段
│   ├── search.py              # 主搜索与 OR 分支
│   ├── dfs.py                 # DFS、回溯
│   ├── ranking.py             # 候选排序
│   ├── budget_pool.py         # E_rule / Safe-LB
│   ├── validation.py          # 约束验证
│   ├── activities.py          # 行程活动
│   ├── transport.py           # 交通与环境数据
│   ├── rule_critic.py         # 行程规则验证
│   └── utils.py              # 时间、费用等工具
└── resources/                 # 城市消费数据与菜系映射
```

约束模块通过 LLM 和 catalog provider 注入依赖，不依赖求解器。求解器由 SymbolicPlanner 组装，将独立执行适配、OR 分支约束字段和初始化拆开。保留 DFS 状态协议，按职责拆分；尚未把 DFS 内部状态机改写为独立节点对象。

## 约束提取

- 明确指定的景点优先定位数据库实体，而不是泛化为类型；只有存在原文证据时才补回实体。
- 对存在多个候选的 POI，二次校验时重新注入完整用户需求、目标城市及候选列表；避免只比较简称。
- 对“当地特色菜”等明确需求按目标城市映射菜系；武汉匹配湖北菜，而非默认其他中餐。保留独立明确菜系。
- 自然语言模式不读取 benchmark 的标注 DSL；解析失败时使用规则提取降级。显式 oracle 模式保持原入口。
- 默认使用 v2.1 Prompt；可通过环境变量 CHINATRAVEL_CONSTRAINT_PROMPT=legacy 或 TPCAgent(..., constraint_prompt_profile="legacy") 切回旧 Prompt。规则校正仍生效。

## 合并预算池：E_rule

默认 SymbolicPlanner(..., ablation_mode="E_rule")。预算实验中的 E_rule 实现被迁入模块化求解器。

1. 初始分配：以公开 POI 数据的中位数为软引导；重叠预算池保留各自的估计值。
2. 动态调整：根据已发生支出、未满足必访 POI 的最低成本、剩余餐次及回溯信息更新软预算，不将估算额度当作硬约束。
3. Safe-LB：用已承诺成本与可证明的最低剩余成本检查硬预算，分别处理所有预算池和显式分项预算。
4. OR：逐分支重置预算相关状态，避免分支间预算污染。
5. 最终验证：仍检查每个原始合并预算池，并对重复类别去重。

保留实验模式 A1、C、D_nothink、E_rule_D（后两种需调用方提供对应先验）；并非所有模式都是原冻结基线。无需 LLM 动态预算分配调用。

## 验证

```bash
python -m unittest discover -s tests -p "test_constraint_guardrails.py" -v
python -m unittest discover -s tests -p "test_pipeline_mock.py" -v
python -m unittest discover -s tests -p "test_budget_pool.py" -v
```

独立发布版复测的 15 项单元测试通过，源码编译检查通过。使用 mock LLM 回放黄鹤楼、武汉特色菜及交通约束案例，未调用真实模型。

本次在本地 10 城数据库上以 SymbolicPlanner 重跑受控预算实验，并通过独立硬约束验证器校验：

| 子集 | 可行用例验证通过 | 不可行对照错误通过 |
| --- | ---: | ---: |
| 常规与压力预算 | 34/34 | 0/4 |
| 耦合预算 | 16/16 | — |
| OR 与合并预算 | 5/5 | 0/1 |
| 总计 | 55/55 | 0/5 |

上述实验使用已结构化的约束、冻结环境以及原实验验证器；前两组每例时间上限 15 秒，OR 组 45 秒；本地缺失的 geopy 与 json_repair 由原实验 runner 的轻量替代实现提供。它不是完整的 Qwen3-14B 推理评测，也不代表官方 269 条 held-out 数据的准确率。受控实验的原始数据和运行日志未纳入本次发布。

## 独立发布目录

本次另外整理辅助文件：实体检索移入 constraints，规则判定与计算工具移入 solver，城市消费及菜系映射移入 resources，数据统计生成脚本置于 scripts。顶层仅保留 tpc_agent.py 和 tpc_llm.py，求解器由 solver/planner.py 组装，不再额外保留旧 UrbanTrip 单体实现、临时诊断工具、运行日志、原始数据、模型和旧仓库历史。官方基线及环境、加载、验证、评测源码保留；基线所需的生成行程示例需另行配置，TPC 入口对这些示例无依赖。本次进一步拆分后再次复测全部 60 个预算用例，55/55 个可行用例通过，5 个不可行对照均拒绝。测试通过路径映射读取原本地数据库，不将数据库复制到仓库。
