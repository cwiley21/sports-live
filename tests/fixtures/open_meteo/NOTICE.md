# Open-Meteo test fixture

`forecast_sample.json` is SYNTHETIC: a hand-written payload in the real response shape of the
Open-Meteo forecast API (an `hourly` object with a `time` array and one value array per
requested variable, times in UTC, temperature in Fahrenheit, wind in mph). The numbers are made
up and do not describe any real forecast.

The real API data is CC BY 4.0 (Open-Meteo.com) and free for non-commercial use. The Analytics
tab credits "Weather data by Open-Meteo.com".
