"""Constraint processing component (assembled by ConstraintPipeline)."""


class CatalogMixin:
    def collect_poi_info_all(self, city, poi_type):
        return self.catalog_provider(city, poi_type)

    def _load_db_knowledge(self, city):
        """为目标城市加载数据库知识（景点、酒店、餐厅名称列表）"""
        if city not in self.db_attractions:
            attractions_df = self.collect_poi_info_all(city, "attraction")
            if attractions_df is not None and not attractions_df.empty:
                self.db_attractions[city] = attractions_df['name'].tolist()
            else:
                self.db_attractions[city] = []
        
        # 🔧 新增：加载酒店数据
        if city not in self.db_hotels:
            hotels_df = self.collect_poi_info_all(city, "accommodation")
            if hotels_df is not None and not hotels_df.empty:
                self.db_hotels[city] = hotels_df['name'].tolist()
            else:
                self.db_hotels[city] = []
        
        # 🔧 新增：加载餐厅数据
        if city not in self.db_restaurants:
            restaurants_df = self.collect_poi_info_all(city, "restaurant")
            if restaurants_df is not None and not restaurants_df.empty:
                self.db_restaurants[city] = restaurants_df['name'].tolist()
            else:
                self.db_restaurants[city] = []
