"""Constraint processing component (assembled by ConstraintPipeline)."""
from fuzzywuzzy import process as fuzzy_process
from chinatravel.agent.tpc_agent.constraints.poi_context import (retrieve_candidates, build_poi_prompt,
    resolve_poi_response, has_competing_mentions)

class EntityLinkerMixin:
    def _llm_verify_poi_match(self, user_input: str, fuzzy_match: str, city: str, all_candidates: list, poi_type: str = "attraction", *, full_query: str = None, focus_text: str = None) -> str:
        """Resolve a mention against retrieved names, using the complete original user request."""
        retrieved = retrieve_candidates(user_input, all_candidates, fuzzy_match=fuzzy_match,
                                        rule_hints=(poi_type == "attraction"))
        candidates = retrieved['candidates']
        if not candidates:
            return None
        prompt = build_poi_prompt(user_input, city, poi_type, candidates,
                                  full_query=full_query, focus_text=focus_text)
        try:
            response = self.llm.generate(prompt, max_tokens=100)
            selected, status = resolve_poi_response(response, candidates, retrieved['fuzzy_top1'])
            print(f"[LLM校验] '{user_input}' -> '{selected}' (status={status}, full_context={bool(full_query)})")
            return selected
        except Exception as exc:
            print(f"[LLM校验] 异常: {exc}，保留模糊匹配结果")
            return retrieved['fuzzy_top1']

    def _rerank_competing_poi(self, mention, city, names, poi_type, full_query, focus_text=None):
        """Do not let exact/main-name or location-regex shortcuts bypass genuine ambiguity."""
        if not full_query or self.llm.name == "EmptyLLM" or not has_competing_mentions(mention, names):
            return False, None
        top = fuzzy_process.extractOne(mention, names)
        if not top:
            return False, None
        selected = self._llm_verify_poi_match(mention, top[0], city, names, poi_type=poi_type,
                                               full_query=full_query, focus_text=focus_text)
        # Preserve the previously available fuzzy match when the newly invoked
        # disambiguation abstains; do not silently delete a known named POI.
        return True, selected if selected is not None else top[0]
