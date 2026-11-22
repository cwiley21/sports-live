"""Static venue table: coordinates, IANA time zone and roof default for every nflverse stadium_id.

Travel distance, time-zone shift and weather features all need to know WHERE a game is played.
The table is static on purpose (research "Don't Hand-Roll"): no geocoding call at runtime, so a
feature build never depends on a network service. Coordinates are decimal degrees accurate to
about 0.01 degree, which is plenty for a weather forecast grid cell and a travel distance.

Keys are nflverse `stadium_id` values exactly as they appear in `nflverse_games.stadium_id`.
Relocated or renamed stadiums keep one id (for example DEN00 is Mile High under three sponsors),
and the same nflverse id is used for the same physical site across seasons. Neutral-site games
(London, Frankfurt, Munich, Madrid, Paris, Mexico City, Sao Paulo, Rio, Melbourne) and the historical
venues back to 1999 are included, because the `ref` dataset loads every season in games.csv.

`roof_default` is only the fallback when the schedule row has no roof value:
  outdoors    open to the weather
  dome        fixed roof, never exposed
  retractable roof state is unknown without the schedule value, so it counts as NOT exposed

Pure helpers (no I/O): get_venue, haversine_miles, tz_shift_hours, is_weather_exposed.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional
from zoneinfo import ZoneInfo

EARTH_RADIUS_MILES = 3958.7613  # mean Earth radius

ROOF_DEFAULTS = ("outdoors", "dome", "retractable")


@dataclass(frozen=True)
class Venue:
    stadium_id: str
    name: str
    lat: float
    lon: float
    tz: str  # IANA time zone name
    roof_default: str  # one of ROOF_DEFAULTS


_NY, _CHI, _DEN, _LA = "America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles"
_PHX, _DET, _IND = "America/Phoenix", "America/Detroit", "America/Indiana/Indianapolis"
_TOR, _MEX, _SAO = "America/Toronto", "America/Mexico_City", "America/Sao_Paulo"
_LON, _BER, _MAD, _PAR, _MEL = ("Europe/London", "Europe/Berlin", "Europe/Madrid", "Europe/Paris",
                                "Australia/Melbourne")

_ROWS = (
    # stadium_id, name, lat, lon, tz, roof_default
    ("ATL00", "Georgia Dome", 33.7576, -84.4009, _NY, "dome"),
    ("ATL97", "Mercedes-Benz Stadium", 33.7554, -84.4010, _NY, "retractable"),
    ("BAL00", "M&T Bank Stadium", 39.2780, -76.6227, _NY, "outdoors"),
    ("BOS00", "Gillette Stadium", 42.0909, -71.2643, _NY, "outdoors"),
    ("BOS99", "Foxboro Stadium", 42.0924, -71.2663, _NY, "outdoors"),
    ("BRG00", "Tiger Stadium (LSU)", 30.4120, -91.1837, _CHI, "outdoors"),
    ("BUF00", "Highmark Stadium", 42.7738, -78.7870, _NY, "outdoors"),
    ("BUF01", "Rogers Centre", 43.6414, -79.3894, _TOR, "dome"),
    ("CAR00", "Bank of America Stadium", 35.2258, -80.8528, _NY, "outdoors"),
    ("CHI98", "Soldier Field", 41.8623, -87.6167, _CHI, "outdoors"),
    ("CHI99", "Memorial Stadium (Champaign)", 40.0992, -88.2361, _CHI, "outdoors"),
    ("CIN00", "Paycor Stadium", 39.0954, -84.5160, _NY, "outdoors"),
    ("CIN99", "Cinergy Field", 39.0970, -84.5071, _NY, "outdoors"),
    ("CLE00", "Huntington Bank Field", 41.5061, -81.6995, _NY, "outdoors"),
    ("DAL00", "AT&T Stadium", 32.7473, -97.0945, _CHI, "retractable"),
    ("DAL99", "Texas Stadium", 32.8480, -96.9109, _CHI, "outdoors"),
    ("DEN00", "Empower Field at Mile High", 39.7439, -105.0201, _DEN, "outdoors"),
    ("DEN99", "Mile High Stadium", 39.7436, -105.0219, _DEN, "outdoors"),
    ("DET00", "Ford Field", 42.3400, -83.0456, _DET, "dome"),
    ("DET99", "Pontiac Silverdome", 42.6465, -83.2755, _DET, "dome"),
    ("FRA00", "Deutsche Bank Park", 50.0686, 8.6455, _BER, "outdoors"),
    ("GER00", "Allianz Arena", 48.2188, 11.6247, _BER, "outdoors"),
    ("GNB00", "Lambeau Field", 44.5013, -88.0622, _CHI, "outdoors"),
    ("HOU00", "NRG Stadium", 29.6847, -95.4107, _CHI, "retractable"),
    ("IND00", "Lucas Oil Stadium", 39.7601, -86.1639, _IND, "retractable"),
    ("IND99", "RCA Dome", 39.7640, -86.1637, _IND, "dome"),
    ("JAX00", "EverBank Stadium", 30.3239, -81.6373, _NY, "outdoors"),
    ("KAN00", "GEHA Field at Arrowhead Stadium", 39.0489, -94.4839, _CHI, "outdoors"),
    ("LAX01", "SoFi Stadium", 33.9535, -118.3392, _LA, "dome"),
    ("LAX97", "StubHub Center", 33.8644, -118.2611, _LA, "outdoors"),
    ("LAX99", "Los Angeles Memorial Coliseum", 34.0141, -118.2879, _LA, "outdoors"),
    ("LON00", "Wembley Stadium", 51.5560, -0.2796, _LON, "outdoors"),
    ("LON01", "Twickenham Stadium", 51.4559, -0.3415, _LON, "outdoors"),
    ("LON02", "Tottenham Hotspur Stadium", 51.6043, -0.0663, _LON, "outdoors"),
    ("MAD01", "Santiago Bernabeu", 40.4531, -3.6883, _MAD, "retractable"),
    ("MEL00", "Melbourne Cricket Ground", -37.8200, 144.9834, _MEL, "outdoors"),
    ("MEX00", "Estadio Azteca", 19.3029, -99.1505, _MEX, "outdoors"),
    ("MIA00", "Hard Rock Stadium", 25.9580, -80.2389, _NY, "outdoors"),
    ("MIN00", "Hubert H. Humphrey Metrodome", 44.9738, -93.2581, _CHI, "dome"),
    ("MIN01", "U.S. Bank Stadium", 44.9735, -93.2575, _CHI, "dome"),
    ("MIN98", "TCF Bank Stadium", 44.9765, -93.2246, _CHI, "outdoors"),
    ("MUN01", "FC Bayern Munich Stadium", 48.2188, 11.6247, _BER, "outdoors"),
    ("NAS00", "Nissan Stadium", 36.1665, -86.7713, _CHI, "outdoors"),
    ("NOR00", "Caesars Superdome", 29.9511, -90.0812, _CHI, "dome"),
    ("NYC00", "Giants Stadium", 40.8135, -74.0745, _NY, "outdoors"),
    ("NYC01", "MetLife Stadium", 40.8128, -74.0742, _NY, "outdoors"),
    ("OAK00", "Oakland-Alameda County Coliseum", 37.7516, -122.2005, _LA, "outdoors"),
    ("PAR00", "Stade de France", 48.9245, 2.3601, _PAR, "outdoors"),
    ("PHI00", "Lincoln Financial Field", 39.9008, -75.1675, _NY, "outdoors"),
    ("PHI99", "Veterans Stadium", 39.9065, -75.1665, _NY, "outdoors"),
    ("PHO00", "State Farm Stadium", 33.5276, -112.2626, _PHX, "retractable"),
    ("PHO99", "Sun Devil Stadium", 33.4265, -111.9325, _PHX, "outdoors"),
    ("PIT00", "Acrisure Stadium", 40.4468, -80.0158, _NY, "outdoors"),
    ("PIT99", "Three Rivers Stadium", 40.4465, -80.0165, _NY, "outdoors"),
    ("RIO00", "Maracana Stadium", -22.9122, -43.2302, _SAO, "outdoors"),
    ("SAN00", "Alamo Dome", 29.4169, -98.4784, _CHI, "dome"),
    ("SAO00", "Arena Corinthians", -23.5453, -46.4742, _SAO, "outdoors"),
    ("SDG00", "Qualcomm Stadium", 32.7831, -117.1196, _LA, "outdoors"),
    ("SEA00", "Lumen Field", 47.5952, -122.3316, _LA, "outdoors"),
    ("SEA98", "Seattle Kingdome", 47.5946, -122.3338, _LA, "dome"),
    ("SEA99", "Husky Stadium", 47.6504, -122.3016, _LA, "outdoors"),
    ("SFO00", "Candlestick Park", 37.7136, -122.3862, _LA, "outdoors"),
    ("SFO01", "Levi's Stadium", 37.4030, -121.9702, _LA, "outdoors"),
    ("STL00", "Dome at America's Center", 38.6328, -90.1885, _CHI, "dome"),
    ("TAM00", "Raymond James Stadium", 27.9759, -82.5033, _NY, "outdoors"),
    ("VEG00", "Allegiant Stadium", 36.0909, -115.1833, _LA, "dome"),
    ("WAS00", "Northwest Stadium", 38.9076, -76.8645, _NY, "outdoors"),
)

VENUES: dict[str, Venue] = {row[0]: Venue(*row) for row in _ROWS}
assert len(VENUES) == len(_ROWS), "duplicate stadium_id in the venue table"


def get_venue(stadium_id: Optional[str]) -> Optional[Venue]:
    """The venue for an nflverse stadium_id, or None when unknown (never a guess)."""
    if not stadium_id:
        return None
    return VENUES.get(stadium_id)


def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in statute miles between two points given in decimal degrees."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = phi2 - phi1
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * math.asin(min(1.0, math.sqrt(a)))


def _utc_offset_hours(tz_name: str, at: datetime) -> float:
    """UTC offset in hours of `tz_name` at the instant `at` (naive values are read as UTC)."""
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return at.astimezone(ZoneInfo(tz_name)).utcoffset().total_seconds() / 3600.0


def tz_shift_hours(from_tz: str, to_tz: str, at: datetime) -> float:
    """Clock-hour shift of travelling from `from_tz` to `to_tz` at the instant `at`.

    Positive means travelling east (the destination clock is ahead). zoneinfo applies daylight
    saving for the date, so Pacific to Eastern is 3.0 both in January and in July.
    """
    return _utc_offset_hours(to_tz, at) - _utc_offset_hours(from_tz, at)


def is_weather_exposed(roof: Optional[str], roof_default: str) -> bool:
    """True when wind, rain and temperature can affect play (R-04).

    The schedule's own roof value wins when present: outdoors and open are exposed; dome and
    closed are not. With no schedule value the venue default applies, and a retractable roof
    with an unknown state counts as not exposed so no weather feature is invented for it.
    """
    value = (roof or "").strip().lower() or (roof_default or "").strip().lower()
    return value in ("outdoors", "open")
