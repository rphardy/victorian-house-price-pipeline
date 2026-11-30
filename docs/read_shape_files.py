# -*- coding: utf-8 -*-
"""
Created on Mon Nov 23 17:19:56 2026

@author: rphar
"""

import geopandas as gpd
for f in ["SAL_2021_AUST_GDA2020.shp", "SA2_2021_AUST_GDA2020.shp", "LGA_2025_AUST_GDA2020.shp"]:
    g = gpd.read_file(f)
    print(f, len(g), list(g.columns), g.crs)