"""Static NFL and NBA conference and division map for database-built standings.

Public league structure, derived from the ESPN standings fixtures captured in
tests/fixtures/standings and verified against them by tests/test_substitutes_standings.py.
NFL_GROUPS is keyed by ESPN display abbreviation (WSH, LAR); NBA_GROUPS by ESPN team id.
Each value is (conference name, conference abbreviation, division name, division abbreviation).
"""
from typing import Final

Group = tuple[str, str, str, str]

NFL_GROUPS: Final[dict[str, Group]] = {
    "NE": ('American Football Conference', 'AFC', 'AFC East', 'EAST'),
    "BUF": ('American Football Conference', 'AFC', 'AFC East', 'EAST'),
    "MIA": ('American Football Conference', 'AFC', 'AFC East', 'EAST'),
    "NYJ": ('American Football Conference', 'AFC', 'AFC East', 'EAST'),
    "PIT": ('American Football Conference', 'AFC', 'AFC North', 'NORTH'),
    "BAL": ('American Football Conference', 'AFC', 'AFC North', 'NORTH'),
    "CIN": ('American Football Conference', 'AFC', 'AFC North', 'NORTH'),
    "CLE": ('American Football Conference', 'AFC', 'AFC North', 'NORTH'),
    "JAX": ('American Football Conference', 'AFC', 'AFC South', 'SOUTH'),
    "HOU": ('American Football Conference', 'AFC', 'AFC South', 'SOUTH'),
    "IND": ('American Football Conference', 'AFC', 'AFC South', 'SOUTH'),
    "TEN": ('American Football Conference', 'AFC', 'AFC South', 'SOUTH'),
    "LAC": ('American Football Conference', 'AFC', 'AFC West', 'WEST'),
    "KC": ('American Football Conference', 'AFC', 'AFC West', 'WEST'),
    "LV": ('American Football Conference', 'AFC', 'AFC West', 'WEST'),
    "DEN": ('American Football Conference', 'AFC', 'AFC West', 'WEST'),
    "PHI": ('National Football Conference', 'NFC', 'NFC East', 'EAST'),
    "DAL": ('National Football Conference', 'NFC', 'NFC East', 'EAST'),
    "WSH": ('National Football Conference', 'NFC', 'NFC East', 'EAST'),
    "NYG": ('National Football Conference', 'NFC', 'NFC East', 'EAST'),
    "CHI": ('National Football Conference', 'NFC', 'NFC North', 'NORTH'),
    "GB": ('National Football Conference', 'NFC', 'NFC North', 'NORTH'),
    "MIN": ('National Football Conference', 'NFC', 'NFC North', 'NORTH'),
    "DET": ('National Football Conference', 'NFC', 'NFC North', 'NORTH'),
    "CAR": ('National Football Conference', 'NFC', 'NFC South', 'SOUTH'),
    "TB": ('National Football Conference', 'NFC', 'NFC South', 'SOUTH'),
    "ATL": ('National Football Conference', 'NFC', 'NFC South', 'SOUTH'),
    "NO": ('National Football Conference', 'NFC', 'NFC South', 'SOUTH'),
    "LAR": ('National Football Conference', 'NFC', 'NFC West', 'WEST'),
    "SF": ('National Football Conference', 'NFC', 'NFC West', 'WEST'),
    "ARI": ('National Football Conference', 'NFC', 'NFC West', 'WEST'),
    "SEA": ('National Football Conference', 'NFC', 'NFC West', 'WEST'),
}

NFL_CONFERENCE_ORDER: Final[list[str]] = ['AFC', 'NFC']
NFL_DIVISION_ORDER: Final[list[str]] = ['AFC East', 'AFC North', 'AFC South', 'AFC West', 'NFC East', 'NFC North', 'NFC South', 'NFC West']

NBA_GROUPS: Final[dict[str, Group]] = {
    "17": ('Eastern Conference', 'East', 'Atlantic', 'AT'),
    "28": ('Eastern Conference', 'East', 'Atlantic', 'AT'),
    "2": ('Eastern Conference', 'East', 'Atlantic', 'AT'),
    "18": ('Eastern Conference', 'East', 'Atlantic', 'AT'),
    "20": ('Eastern Conference', 'East', 'Atlantic', 'AT'),
    "15": ('Eastern Conference', 'East', 'Central', 'CE'),
    "4": ('Eastern Conference', 'East', 'Central', 'CE'),
    "11": ('Eastern Conference', 'East', 'Central', 'CE'),
    "5": ('Eastern Conference', 'East', 'Central', 'CE'),
    "8": ('Eastern Conference', 'East', 'Central', 'CE'),
    "30": ('Eastern Conference', 'East', 'Southeast', 'SE'),
    "27": ('Eastern Conference', 'East', 'Southeast', 'SE'),
    "19": ('Eastern Conference', 'East', 'Southeast', 'SE'),
    "14": ('Eastern Conference', 'East', 'Southeast', 'SE'),
    "1": ('Eastern Conference', 'East', 'Southeast', 'SE'),
    "26": ('Western Conference', 'West', 'Northwest', 'NW'),
    "25": ('Western Conference', 'West', 'Northwest', 'NW'),
    "7": ('Western Conference', 'West', 'Northwest', 'NW'),
    "22": ('Western Conference', 'West', 'Northwest', 'NW'),
    "16": ('Western Conference', 'West', 'Northwest', 'NW'),
    "23": ('Western Conference', 'West', 'Pacific', 'PA'),
    "12": ('Western Conference', 'West', 'Pacific', 'PA'),
    "21": ('Western Conference', 'West', 'Pacific', 'PA'),
    "9": ('Western Conference', 'West', 'Pacific', 'PA'),
    "13": ('Western Conference', 'West', 'Pacific', 'PA'),
    "3": ('Western Conference', 'West', 'Southwest', 'SW'),
    "6": ('Western Conference', 'West', 'Southwest', 'SW'),
    "10": ('Western Conference', 'West', 'Southwest', 'SW'),
    "29": ('Western Conference', 'West', 'Southwest', 'SW'),
    "24": ('Western Conference', 'West', 'Southwest', 'SW'),
}

NBA_CONFERENCE_ORDER: Final[list[str]] = ['East', 'West']
NBA_DIVISION_ORDER: Final[list[str]] = ['Atlantic', 'Central', 'Southeast', 'Northwest', 'Pacific', 'Southwest']
