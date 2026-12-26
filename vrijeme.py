"""Vremenska prognoza za naredbu /vrijeme, s Open-Meteo.com. Ne treba ključ, a šalje se samo upisani grad."""
from datetime import date

import discord

from novosti import datum

GRADOVI, PROGNOZA = "https://geocoding-api.open-meteo.com/v1/search", "https://api.open-meteo.com/v1/forecast"
OPISI = {0: ("☀️", "vedro"), 1: ("🌤️", "pretežno vedro"), 2: ("⛅", "djelomično oblačno"), 3: ("☁️", "oblačno"),
         45: ("🌫️", "magla"), 48: ("🌫️", "magla s injem"), 51: ("🌦️", "slaba rosulja"), 53: ("🌦️", "rosulja"), 55: ("🌧️", "jaka rosulja"),
         56: ("🌧️", "ledena rosulja"), 57: ("🌧️", "jaka ledena rosulja"), 61: ("🌦️", "slaba kiša"), 63: ("🌧️", "kiša"), 65: ("🌧️", "jaka kiša"),
         66: ("🌧️", "ledena kiša"), 67: ("🌧️", "jaka ledena kiša"), 71: ("🌨️", "slab snijeg"), 73: ("🌨️", "snijeg"), 75: ("❄️", "jak snijeg"),
         77: ("🌨️", "zrnat snijeg"), 80: ("🌦️", "slabi pljuskovi"), 81: ("🌧️", "pljuskovi"), 82: ("⛈️", "jaki pljuskovi"),
         85: ("🌨️", "pljuskovi snijega"), 86: ("❄️", "jaki pljuskovi snijega"), 95: ("⛈️", "grmljavina"), 96: ("⛈️", "grmljavina s tučom"), 99: ("⛈️", "grmljavina s jakom tučom")}


async def dohvati(http, adresa, **upit):
    async with http.get(adresa, params=upit) as r:
        r.raise_for_status()
        return await r.json()


def broj(x):
    return "?" if x is None else str(round(x))  # round, da −0,3 ne ispadne "-0"


async def nadji(http, upit):
    """Prvi grad koji odgovara. Iza zareza može stajati država ili županija, npr. „Rijeka, Crna Gora“."""
    grad, _, gdje = (x.strip() for x in upit.partition(","))
    if not grad:
        return None
    mjesta = (await dohvati(http, GRADOVI, name=grad, count=20, language="hr")).get("results", [])
    return next((m for m in mjesta if gdje.casefold() in f"{m.get('admin1')} {m.get('country')} {m.get('country_code')}".casefold()), None)


async def prognoza(http, upit):
    """Kartica s vremenom sada i za četiri dana, ili None ako grad nije nađen."""
    if not (m := await nadji(http, upit)):
        return None
    p = await dohvati(http, PROGNOZA, latitude=m["latitude"], longitude=m["longitude"], timezone="auto", forecast_days=4,
                      current="temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m,is_day",
                      daily="weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max")
    s, d = p["current"], p["daily"]
    znak, opis = OPISI.get(s["weather_code"], ("🌡️", "nepoznato"))
    if not s.get("is_day", 1) and s["weather_code"] in (0, 1):
        znak = "🌙"
    e = discord.Embed(title=f"{znak} {m['name']}, {m.get('country') or '?'}"[:250], colour=0x5DADE2,
                      description=f"**{broj(s['temperature_2m'])} °C**, {opis}\nOsjeća se kao {broj(s['apparent_temperature'])} °C · "
                                  f"vlaga {broj(s['relative_humidity_2m'])} % · vjetar {broj(s['wind_speed_10m'])} km/h")
    redci = []
    for n, (dan, kod, naj, min_, kisa) in enumerate(zip(d["time"], d["weather_code"], d["temperature_2m_max"], d["temperature_2m_min"], d["precipitation_probability_max"])):
        znak, opis = OPISI.get(kod, ("🌡️", "nepoznato"))
        redci.append(f"{znak} **{('Danas', 'Sutra')[n] if n < 2 else datum(date.fromisoformat(dan))}** · {broj(min_)} do {broj(naj)} °C, {opis}"
                     + (f", oborine {kisa} %" if kisa else ""))
    e.add_field(name="Prognoza", value="\n".join(redci), inline=False)
    e.set_footer(text="Open-Meteo.com")
    return e
