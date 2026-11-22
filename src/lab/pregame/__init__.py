"""Point-in-time feature layer (R-07, D-03, D-11): the one module that decides what was knowable.

catalog.py  the registry of feature keys and their source columns
nfl.py      one function per NFL feature family (pure pandas, no database access)
build.py    build_pregame_features: loads the source tables, applies the as-of rules, returns
            (features, provenance)
persist.py  snapshot the built values into pregame_feature_values (D-03)
"""
