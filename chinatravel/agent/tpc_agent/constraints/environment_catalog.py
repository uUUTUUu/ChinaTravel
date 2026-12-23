"""Adapter from environment pagination to a plain POI provider."""
import pandas as pd
def collect_poi_info_all(env, city, poi_type):
    if poi_type == "accommodation":
        func_name = "accommodations_select"
    elif poi_type == "attraction":
        func_name = "attractions_select"
    elif poi_type == "restaurant":
        func_name = "restaurants_select"
    else:
        raise NotImplementedError

    poi_info = env(
        "{func}('{city}', 'name', lambda x: True)".format(func=func_name, city=city)
    )["data"]
    # print(poi_info)
    while True:
        info_i = env("next_page()")["data"]
        if len(info_i) == 0:
            break
        else:
            poi_info = pd.concat([poi_info, info_i], axis=0, ignore_index=True)

    # print(poi_info)
    return poi_info
