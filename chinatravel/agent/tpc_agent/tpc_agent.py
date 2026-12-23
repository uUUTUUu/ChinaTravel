"""TPCAgent facade: constraint pipeline -> symbolic solver."""
import os
import time
from chinatravel.agent.base import BaseAgent
from chinatravel.agent.tpc_agent.tpc_llm import TPCLLM
from .solver.planner import SymbolicPlanner
from .constraints.pipeline import ConstraintPipeline
from .constraints.schema import ALLOWED_CONSTRAINT_KEYS as ALLOWED_CONSTRAINT_KEYS
from .constraints.environment_catalog import collect_poi_info_all

class TPCAgent(BaseAgent):
    def __init__(self, **kwargs):
        # For compatibility with load_model.py
        if 'backbone_llm' not in kwargs:
            kwargs['backbone_llm'] = TPCLLM(model_name=kwargs.get("llm_model", "Qwen3-8B"))
        
        super().__init__(name="TPCAgent", **kwargs)
        self.llm = self.backbone_llm
        
        # 初始化符号搜索引擎
        self.search_engine = SymbolicPlanner(**kwargs)
        
        self.max_steps = kwargs.get('max_steps', 0)
        self.debug = kwargs.get("debug", False)
        
        self.constraint_pipeline = ConstraintPipeline(
            self.llm, self.collect_poi_info_all,
            prompt_profile=kwargs.get("constraint_prompt_profile", os.getenv("CHINATRAVEL_CONSTRAINT_PROMPT", "v2.1")),
        )

    def collect_poi_info_all(self, city, poi_type):
        return collect_poi_info_all(self.env, city, poi_type)

    def __getattr__(self, name):
        # Compatibility for old scripts that call the previous private methods.
        pipeline = self.__dict__.get("constraint_pipeline")
        if pipeline is not None and (name.startswith("_") or name in {"db_attractions", "db_hotels", "db_restaurants"}):
            try:
                return getattr(pipeline, name)
            except AttributeError:
                pass
        raise AttributeError(name)

    def run(self, query, prob_idx, oralce_translation=False):
        """
        主入口函数
        
        参数：
        - query: 用户查询（包含 nature_language, hard_logic_py 等）
        - prob_idx: 问题索引
        - oralce_translation: 是否使用预标注的DSL（比赛中必须为False）
        """
        self.reset_clock()
        
        print("="*80)
        print(f"TPCAgent 开始处理查询 {query.get('uid', prob_idx)}")
        print(f"模式: {'使用DSL标注' if oralce_translation else 'LLM自然语言理解'}")
        print("="*80)
        
        # 在正式比赛中，oralce_translation=False，需要用LLM理解自然语言
        self.search_engine.env = self.env
        if oralce_translation:
            constraints_json, requirement_list = self.search_engine.extract_user_constraints_by_DSL(query)
        else:
            # Never access benchmark DSL on a natural-language evaluation run.
            try:
                constraints_json, requirement_list = self.constraint_pipeline.prepare(query)
            except Exception as exc:
                print(f"[约束提取失败] {exc}; 使用非Oracle正则降级")
                try:
                    constraints_json, requirement_list = self.constraint_pipeline.prepare(query, fallback_only=True)
                except Exception as fallback_exc:
                    return False, {"itinerary": [], "elapsed_time(sec)": time.time() - self.start_clock,
                                   "people_number": query.get("people_number", 1),
                                   "start_city": query.get("start_city", ""), "target_city": query.get("target_city", ""),
                                   "error": f"Constraint fallback failed: {fallback_exc}"}
        
        # 🔧 优化后只使用DFS符号搜索
        print("\n[Step 2] 使用优化后的 DFS 符号搜索...")
        success, plan = self.search_engine.symbolic_search(
            query,
            constraints_json=constraints_json,
            requirement_list=requirement_list
        )
        
        elapsed_time = time.time() - self.start_clock
        
        print(f"\n[搜索完成] 成功: {success}, 耗时: {elapsed_time:.2f}秒")
        print("="*80)
        
        if success:
            plan["elapsed_time(sec)"] = elapsed_time
            return True, plan
        else:
            result = {
                "itinerary": [], 
                "elapsed_time(sec)": elapsed_time,
                "people_number": query.get("people_number", 1),
                "start_city": query.get("start_city", ""),
                "target_city": query.get("target_city", ""),
                "error": plan.get("error_info", "No solution found.")
            }
            return False, result
