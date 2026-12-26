import unittest
from unittest import mock

import vrijeme

RIJEKE = [{"name": "Rijeka", "admin1": "Primorsko-goranska županija", "country": "Republika Hrvatska", "country_code": "HR", "latitude": 45.3, "longitude": 14.4},
          {"name": "Rijeka", "admin1": "Opština Rožaje", "country": "Crna Gora", "country_code": "ME", "latitude": 42.8, "longitude": 20.1}]
PODACI = {"current": {"temperature_2m": -0.3, "apparent_temperature": -4.6, "relative_humidity_2m": 89, "weather_code": 0, "wind_speed_10m": 12.4, "is_day": 0},
          "daily": {"time": ["2026-12-26", "2026-12-27", "2026-12-28", "2026-12-29"], "weather_code": [3, 45, 73, 1234],
                    "temperature_2m_max": [7.5, 6.6, 1.0, None], "temperature_2m_min": [1.8, 2.5, -3.0, 3.0], "precipitation_probability_max": [0, 10, 95, None]}}


class Test(unittest.IsolatedAsyncioTestCase):
    async def prognoza(self, upit, mjesta=RIJEKE):
        self.upiti = []

        async def dohvati(http, adresa, **u):
            self.upiti.append(u)
            return PODACI if adresa == vrijeme.PROGNOZA else {"results": mjesta} if mjesta else {}
        with mock.patch.object(vrijeme, "dohvati", dohvati):
            return await vrijeme.prognoza(None, upit)

    async def test_kartica(self):
        e = await self.prognoza("rijeka")
        self.assertEqual((e.title, e.description), ("🌙 Rijeka, Republika Hrvatska", "**0 °C**, vedro\nOsjeća se kao -5 °C · vlaga 89 % · vjetar 12 km/h"))
        self.assertEqual(e.fields[0].value.split("\n"), [
            "☁️ **Danas** · 2 do 8 °C, oblačno", "🌫️ **Sutra** · 2 do 7 °C, magla, oborine 10 %",
            "🌨️ **pon 28. 12.** · -3 do 1 °C, snijeg, oborine 95 %", "🌡️ **uto 29. 12.** · 3 do ? °C, nepoznato"])

    async def test_drzava_iza_zareza(self):
        self.assertIn("Crna Gora", (await self.prognoza("Rijeka, crna gora")).title)
        self.assertEqual((self.upiti[0]["name"], self.upiti[1]["latitude"]), ("Rijeka", 42.8))
        self.assertIn("Hrvatska", (await self.prognoza("Rijeka, Hrvatska")).title)

    async def test_nema_grada(self):
        for upit, mjesta in (("Nema", None), ("Rijeka, Japan", RIJEKE), (" , HR", RIJEKE)):
            self.assertIsNone(await self.prognoza(upit, mjesta))


if __name__ == "__main__":
    unittest.main()
