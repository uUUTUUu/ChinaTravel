"""Merged-budget heuristics and conservative lower-bound pruning (E_rule)."""
import pandas as pd
import numpy as np


class BudgetPoolMixin:
    def _pool_covered_types(self):
        pools = getattr(self, "merged_budget_pool", None)
        if not pools or not isinstance(pools, list):
            return set()
        out = set()
        for p in pools:
            for t in (p.get("types") or []):
                out.add(t)
        return out

    def _soft_est(self, cat):
        if getattr(self, "ablation_mode", "A1") not in ("C", "D_nothink", "E_rule", "E_rule_D"):
            return None
        # When multiple overlapping pools cover `cat`, use the tightest (minimum) soft estimate
        per_pool = getattr(self, "_per_pool_estimates", None)
        if isinstance(per_pool, list) and per_pool:
            vals = [float(d[cat]) for d in per_pool if isinstance(d, dict) and cat in d and d[cat] is not None]
            if vals:
                return min(vals)
        val = getattr(self, f"_estimated_{cat}_budget", None)
        return float(val) if val is not None else None

    def _violates_global_safe_lb(self, go_info, back_info, query):
        """Provably sound pre-loop feasibility lower-bound check over all intercity + hotel combinations."""
        people = max(int(query.get("people_number", 1)), 1)
        min_go = float(go_info["Cost"].dropna().min()) if (go_info is not None and not go_info.empty and not go_info["Cost"].dropna().empty) else 0.0
        min_back = float(back_info["Cost"].dropna().min()) if (back_info is not None and not back_info.empty and not back_info["Cost"].dropna().empty) else 0.0
        min_inter = (min_go + min_back) * people
        min_hotel = self._min_possible_hotel_cost(query)
        rest_lb, attr_lb = self._unvisited_must_lb()
        proj = {
            "intercity": min_inter,
            "hotel": min_hotel,
            "restaurant": rest_lb,
            "attraction": attr_lb,
            "innercity": 0.0,
        }
        if self.merged_budget_pool and isinstance(self.merged_budget_pool, list):
            for pool in self.merged_budget_pool:
                ptotal = pool.get("total")
                if ptotal is None:
                    continue
                ptypes = list(dict.fromkeys(pool.get("types") or []))
                if sum(proj[t] for t in ptypes if t in proj) > float(ptotal) + 1e-6:
                    self.safe_lb_pruned_count += 1
                    return True
        if self.hotel_budget is not None and min_hotel > float(self.hotel_budget) + 1e-6:
            self.safe_lb_pruned_count += 1
            return True
        if self.overall_budget is not None and sum(proj.values()) > float(self.overall_budget) + 1e-6:
            self.safe_lb_pruned_count += 1
            return True
        return False

    def _dynamic_rem_soft(self, cat, plan, query):
        """
        Group E-rule: Online Residual Slack Reallocation + Backtrack-Triggered Soft Tightening.
        Computes remaining soft budget for `cat` directly from committed costs, mandatory LBs,
        public DB restaurant floor stats, initial prior weights, and closed-loop backtrack decay.
        """
        if not self.merged_budget_pool or not isinstance(self.merged_budget_pool, list):
            return self._soft_est(cat)

        costs = self._get_plan_costs(plan)
        rest_lb, attr_lb = self._unvisited_must_lb()
        days = max(int(query.get("days", 1)), 1)
        people = max(int(query.get("people_number", 1)), 1)
        consumed_meals = sum(
            1 for d in (plan or []) for a in d.get("activities", [])
            if a.get("type") in ("lunch", "dinner")
        )
        rem_meals = max(days * 2 - consumed_meals, 1)
        rem_days = max(days - max(len(plan or []) - 1, 0), 1)

        # Public DB restaurant price percentiles (zero gold info)
        rdf = self.memory.get("restaurants")
        if rdf is not None and not rdf.empty:
            prices = rdf["price"].dropna().astype(float)
            p25_rest = float(prices.quantile(0.25)) if len(prices) > 0 else 40.0
        else:
            p25_rest = 40.0
        p25_meal_need = p25_rest * people * rem_meals

        # Initial prior weights (from C median or D_nothink LLM prior)
        w_r0 = max(float(self._soft_est("restaurant") or 1.0), 1.0)
        w_a0 = max(float(self._soft_est("attraction") or 0.35 * w_r0), 1.0)

        tightest = None
        for pool in self.merged_budget_pool:
            ptypes = list(dict.fromkeys(pool.get("types") or []))
            if cat not in ptypes or pool.get("total") is None:
                continue
            ptotal = float(pool["total"])
            committed = sum(costs[t] for t in ptypes if t in costs)
            if "restaurant" in ptypes:
                committed += rest_lb
            if "attraction" in ptypes:
                committed += attr_lb
            slack = max(0.0, ptotal - committed)
            flex = set(ptypes) & {"restaurant", "attraction", "innercity"}

            if flex == {"innercity"}:
                alloc = {"innercity": slack}
            else:
                need_inner = min(0.15 * slack, 25.0 * rem_days * people) if "innercity" in flex else 0.0
                slack_ra = max(0.0, slack - need_inner)
                if "restaurant" in flex and "attraction" in flex:
                    if slack_ra <= p25_meal_need:
                        # Tight regime: protect restaurant feasibility; free attractions exist!
                        alloc_r = slack_ra
                        alloc_a = 0.0
                    else:
                        surplus = slack_ra - p25_meal_need
                        r_share = w_r0 / (w_r0 + w_a0)
                        alloc_r = p25_meal_need + surplus * max(0.55, r_share)
                        alloc_a = max(0.0, slack_ra - alloc_r)
                elif "restaurant" in flex:
                    alloc_r, alloc_a = slack_ra, 0.0
                elif "attraction" in flex:
                    alloc_r, alloc_a = 0.0, slack_ra
                else:
                    alloc_r, alloc_a = 0.0, 0.0
                alloc = {
                    "restaurant": alloc_r,
                    "attraction": alloc_a,
                    "innercity": max(need_inner, 0.2 * slack) if "innercity" in flex else 0.0,
                }
            val = alloc.get(cat, slack)
            tightest = val if tightest is None else min(tightest, val)

        # Also cap by explicit hard budgets if present
        if cat == "restaurant" and self.restaurant_budget is not None:
            exp_rem = max(0.0, float(self.restaurant_budget) - costs["restaurant"] - rest_lb)
            tightest = exp_rem if tightest is None else min(tightest, exp_rem)
        elif cat == "attraction" and self.attraction_budget is not None:
            exp_rem = max(0.0, float(self.attraction_budget) - costs["attraction"] - attr_lb)
            tightest = exp_rem if tightest is None else min(tightest, exp_rem)
        elif cat == "innercity" and self.innercity_budget is not None:
            exp_rem = max(0.0, float(self.innercity_budget) - costs["innercity"])
            tightest = exp_rem if tightest is None else min(tightest, exp_rem)
        if self.overall_budget is not None:
            ov_rem = max(0.0, float(self.overall_budget) - sum(costs.values()) - rest_lb - attr_lb)
            tightest = ov_rem if tightest is None else min(tightest, ov_rem)

        if tightest is None:
            return None

        # Closed-loop backtrack-triggered soft tightening (never hard-prunes!)
        bt = getattr(self, "_hotel_budget_bt", 0)
        gamma = max(0.0, 1.0 - 0.25 * (bt // 6))
        return tightest * gamma

    def _min_possible_hotel_cost(self, query):
        days = int(query.get("days", 1))
        if days <= 1:
            return 0.0
        hdf = self.memory.get("accommodations")
        if hdf is None or hdf.empty:
            return 0.0
        sub = hdf
        if self.bed_number is not None:
            m = sub[sub["numbed"] == self.bed_number]
            if not m.empty:
                sub = m
        nights = days - 1
        people = int(query.get("people_number", 1))
        if self.room_number is not None:
            return float(sub["price"].min()) * int(self.room_number) * nights
        best = float("inf")
        for _, row in sub.iterrows():
            rm = int((people - 1) / max(int(row["numbed"]), 1)) + 1
            best = min(best, float(row["price"]) * rm * nights)
        return 0.0 if best == float("inf") else best

    def _get_plan_costs(self, plan, include_selected_hotel=True, include_selected_intercity=True):
        rest_cost = 0.0
        attr_cost = 0.0
        inner_cost = 0.0
        plan_hotel_cost = 0.0
        plan_hotel_nights = 0
        for d in (plan or []):
            for a in d.get("activities", []):
                t = a.get("type", "")
                c = float(a.get("cost", 0) or 0)
                if t in ("breakfast", "lunch", "dinner"):
                    rest_cost += c
                elif t == "attraction":
                    attr_cost += c
                elif t == "accommodation":
                    plan_hotel_cost += c
                    plan_hotel_nights += 1
                for tr in a.get("transports", []) or []:
                    inner_cost += float(tr.get("cost", 0) or 0)
        days = int(self.query.get("days", 1)) if hasattr(self, "query") and self.query else 1
        nights = max(days - 1, 0)
        if include_selected_hotel:
            # If all nights are in plan (including emergency fallback), use exact sum; otherwise combine recorded + remaining selected hotel nights
            if nights == 0:
                hotel_cost = 0.0
            elif plan_hotel_nights >= nights:
                hotel_cost = plan_hotel_cost
            else:
                per_night_sel = float(getattr(self, "hotel_cost", 0.0) or 0.0) / max(nights, 1)
                hotel_cost = plan_hotel_cost + per_night_sel * (nights - plan_hotel_nights)
        else:
            hotel_cost = plan_hotel_cost
        inter_cost = float(getattr(self, "intercity_cost", 0.0) or 0.0) if include_selected_intercity else 0.0
        return {
            "intercity": inter_cost,
            "hotel": hotel_cost,
            "restaurant": rest_cost,
            "attraction": attr_cost,
            "innercity": inner_cost,
        }

    def _unvisited_must_lb(self, exclude_rest=None, exclude_attr=None):
        people = int(self.query.get("people_number", 1)) if hasattr(self, "query") and self.query else 1
        rest_lb = 0.0
        if self.must_visit_restaurant and self.memory.get("restaurants") is not None:
            rdf = self.memory["restaurants"]
            visited = set(getattr(self, "restaurant_names_visiting", []) or [])
            if exclude_rest:
                visited.add(exclude_rest)
            for name in self.must_visit_restaurant:
                if name not in visited:
                    m = rdf[rdf["name"] == name]
                    if not m.empty:
                        rest_lb += float(m.iloc[0]["price"]) * people
        attr_lb = 0.0
        if self.must_see_attraction and self.memory.get("attractions") is not None:
            adf = self.memory["attractions"]
            visited = set(getattr(self, "attraction_names_visiting", []) or [])
            if exclude_attr:
                visited.add(exclude_attr)
            for name in self.must_see_attraction:
                if name not in visited:
                    m = adf[adf["name"] == name]
                    if not m.empty:
                        attr_lb += float(m.iloc[0]["price"]) * people
        return rest_lb, attr_lb

    def _violates_safe_lb(
        self,
        plan,
        delta_costs=None,
        *,
        include_selected_hotel=True,
        include_selected_intercity=True,
        min_hotel_lb=0.0,
        exclude_rest=None,
        exclude_attr=None,
    ):
        delta_costs = delta_costs or {}
        costs = self._get_plan_costs(
            plan,
            include_selected_hotel=include_selected_hotel,
            include_selected_intercity=include_selected_intercity,
        )
        rest_lb, attr_lb = self._unvisited_must_lb(exclude_rest=exclude_rest, exclude_attr=exclude_attr)
        proj = {
            "intercity": costs["intercity"] + float(delta_costs.get("intercity", 0.0)),
            "hotel": (costs["hotel"] if include_selected_hotel else min_hotel_lb) + float(delta_costs.get("hotel", 0.0)),
            "restaurant": costs["restaurant"] + float(delta_costs.get("restaurant", 0.0)) + rest_lb,
            "attraction": costs["attraction"] + float(delta_costs.get("attraction", 0.0)) + attr_lb,
            "innercity": costs["innercity"] + float(delta_costs.get("innercity", 0.0)),
        }
        # 1. Check EVERY merged budget pool
        if self.merged_budget_pool and isinstance(self.merged_budget_pool, list):
            for pool in self.merged_budget_pool:
                ptotal = pool.get("total")
                if ptotal is None:
                    continue
                ptypes = list(dict.fromkeys(pool.get("types") or []))
                lb_sum = sum(proj[t] for t in ptypes if t in proj)
                if lb_sum > float(ptotal) + 1e-6:
                    self.safe_lb_pruned_count += 1
                    if delta_costs or plan:
                        self._hotel_budget_bt = getattr(self, "_hotel_budget_bt", 0) + 1
                    return True
        # 2. Check EVERY explicit hard budget
        explicit = [
            (self.intercity_budget, proj["intercity"]),
            (self.hotel_budget, proj["hotel"]),
            (self.restaurant_budget, proj["restaurant"]),
            (self.attraction_budget, proj["attraction"]),
            (self.innercity_budget, proj["innercity"]),
            (self.overall_budget, sum(proj.values())),
        ]
        for cap, val in explicit:
            if cap is not None and val > float(cap) + 1e-6:
                self.safe_lb_pruned_count += 1
                if delta_costs or plan:
                    self._hotel_budget_bt = getattr(self, "_hotel_budget_bt", 0) + 1
                return True
        return False

    def _rank_restaurants_ablation(self, df, query, current_position, plan):
        if df is None or df.empty:
            return df
        df = df.copy()
        people = max(int(query.get("people_number", 1)), 1)

        def _safe_dist(row):
            try:
                d = self.calculate_distance(query, current_position, row["name"])
                return float(d) if isinstance(d, (int, float)) else 999.0
            except Exception:
                return 999.0

        def _meal_total(row):
            p = float(row["price"]) if pd.notna(row["price"]) else 0.0
            try:
                tr = float(self.estimate_min_transport_cost(query, current_position, row["name"]))
            except Exception:
                tr = 0.0
            return p * people + tr

        df["_meal_cost"] = df["price"].fillna(0).astype(float) * people
        df["_total_cost"] = df.apply(_meal_total, axis=1)

        if self.ablation_mode in ("E_rule", "E_rule_D"):
            rem_r = self._dynamic_rem_soft("restaurant", plan, query)
            if rem_r is not None:
                consumed = sum(
                    1 for d in (plan or []) for a in d.get("activities", [])
                    if a.get("type") in ("lunch", "dinner")
                )
                rem_meals = max(int(query.get("days", 1)) * 2 - consumed, 1)
                soft_target = max(0.0, rem_r / rem_meals)
                df["_dist"] = df.apply(_safe_dist, axis=1)
                df["_over"] = (df["_meal_cost"] > soft_target + 1e-6).astype(int)
                df["_tie"] = df.apply(lambda r: r["_dist"] if r["_over"] == 0 else r["_total_cost"], axis=1)
                return df.sort_values(by=["_over", "_tie", "_total_cost"]).reset_index(drop=True)
            return df.sort_values(by="_total_cost").reset_index(drop=True)

        est_r = self._soft_est("restaurant")
        if self.ablation_mode in ("C", "D_nothink") and est_r is not None:
            curr_meal = self.get_current_meal_cost(plan)
            consumed = sum(
                1 for d in (plan or []) for a in d.get("activities", [])
                if a.get("type") in ("lunch", "dinner")
            )
            rem_meals = max(int(query.get("days", 1)) * 2 - consumed, 1)
            soft_target = max(0.0, (est_r - curr_meal) / rem_meals)
            df["_dist"] = df.apply(_safe_dist, axis=1)
            df["_over"] = (df["_meal_cost"] > soft_target + 1e-6).astype(int)
            # Within soft target: nearest first (convenience); over soft target: cheapest first (never pruned!)
            df["_tie"] = df.apply(lambda r: r["_dist"] if r["_over"] == 0 else r["_total_cost"], axis=1)
            return df.sort_values(by=["_over", "_tie", "_total_cost"]).reset_index(drop=True)
        else:
            # A1: cheapest total cost first
            return df.sort_values(by="_total_cost").reset_index(drop=True)

    def _rank_attractions_ablation(self, df, query, current_position, plan):
        if df is None or df.empty:
            return df
        df = df.copy()
        people = max(int(query.get("people_number", 1)), 1)

        def _safe_dist(row):
            try:
                d = self.calculate_distance(query, current_position, row["name"])
                return float(d) if isinstance(d, (int, float)) else 999.0
            except Exception:
                return 999.0

        def _attr_total(row):
            p = float(row["price"]) if pd.notna(row["price"]) else 0.0
            try:
                tr = float(self.estimate_min_transport_cost(query, current_position, row["name"]))
            except Exception:
                tr = 0.0
            return p * people + tr

        df["_ticket_cost"] = df["price"].fillna(0).astype(float) * people
        df["_total_cost"] = df.apply(_attr_total, axis=1)
        df["_dist"] = df.apply(_safe_dist, axis=1)

        if self.ablation_mode in ("E_rule", "E_rule_D"):
            rem_attr = self._dynamic_rem_soft("attraction", plan, query)
            if rem_attr is not None:
                df["_over"] = (df["_ticket_cost"] > max(0.0, rem_attr) + 1e-6).astype(int)
                df["_tie"] = df.apply(lambda r: r["_dist"] if r["_over"] == 0 else r["_total_cost"], axis=1)
                return df.sort_values(by=["_over", "_tie", "_total_cost"]).reset_index(drop=True)
            return df.sort_values(by=["_total_cost", "_dist"]).reset_index(drop=True)

        est_a = self._soft_est("attraction")
        if self.ablation_mode in ("C", "D_nothink") and est_a is not None:
            curr_attr = sum(
                float(a.get("cost", 0) or 0)
                for d in (plan or []) for a in d.get("activities", [])
                if a.get("type") == "attraction"
            )
            rem_attr = max(0.0, est_a - curr_attr)
            df["_over"] = (df["_ticket_cost"] > rem_attr + 1e-6).astype(int)
            df["_tie"] = df.apply(lambda r: r["_dist"] if r["_over"] == 0 else r["_total_cost"], axis=1)
            return df.sort_values(by=["_over", "_tie", "_total_cost"]).reset_index(drop=True)
        else:
            # A1: cheapest total cost (free nearby first!)
            return df.sort_values(by=["_total_cost", "_dist"]).reset_index(drop=True)
