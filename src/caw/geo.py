from __future__ import annotations

import numpy as np

R_EARTH_KM = 6371.0088


def haversine_km(lat1, lon1, lat2, lon2):
    """Broadcasting haversine distance in km."""
    lat1, lon1, lat2, lon2 = (np.radians(np.asarray(x, dtype="float64")) for x in (lat1, lon1, lat2, lon2))
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = np.sin(dlat / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin(dlon / 2) ** 2
    return 2 * R_EARTH_KM * np.arcsin(np.sqrt(a))


def distance_matrix(lat_a, lon_a, lat_b, lon_b):
    """(len(a), len(b)) km."""
    la = np.asarray(lat_a)[:, None]
    lo = np.asarray(lon_a)[:, None]
    return haversine_km(la, lo, np.asarray(lat_b)[None, :], np.asarray(lon_b)[None, :])
