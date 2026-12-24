import copy
import json
import logging
import unittest

import postavke as pst
from lokalno import Greske


class Test(unittest.TestCase):
    def setUp(self):
        p = pst.ucitaj("postavke.toml")
        p["kanal_id"] = 100000000000000001
        self.p = pst.provjeri(p)

    def test_isto_nakon_json_kruga(self):
        self.assertEqual(pst.provjeri(json.loads(json.dumps(self.p))), self.p)
        self.assertEqual(self.p["kanal_id"], "100000000000000001")
        self.assertEqual(len(self.p["server"]), 2)
        self.assertEqual([r["ime"] for r in self.p["novosti"]["rss"]], ["FirstShowing", "TVLine"])

    def test_bez_mapa(self):
        self.p["novosti"]["samo_mape"] = []
        p = pst.provjeri(self.p)
        self.assertEqual((p["novosti"]["samo_mape"], pst.provjeri(p)), ([""], p))  # [""] = sve mape

    def test_kanal_clanaka(self):
        self.assertEqual(self.p["novosti"]["kanal_clanaka"], "")  # starije postavke ga nemaju
        self.p["novosti"]["kanal_clanaka"] = "abc"
        self.assertRaises(pst.Greska, pst.provjeri, self.p)

    def test_obavijesti(self):
        o = self.p["obavijesti"]  # starije postavke ih nemaju: sve je isključeno
        self.assertFalse(any(o[k]["ukljuceno"] for k in pst.OBAVIJESTI))
        self.assertEqual([k for k, v in o["sonarr"]["javi"].items() if v], ["dodano", "obrisano", "rucno", "problem", "verzija"])
        o["alarmi"]["ukljuceno"] = True
        self.assertRaises(pst.Greska, pst.provjeri, self.p)  # bez kanala ne ide
        o["alarmi"]["kanal"] = "1" * 18
        self.assertEqual(pst.provjeri(self.p), self.p)

    def test_odbija_lose(self):
        for put, v in ((("kanal_id",), "abc"), (("interval_s",), 1), (("interval_s",), True), (("server",), []),
                       (("server", 0, "jellyfin"), "ftp://x"), (("server", 0, "ime"), "Server 1"),
                       (("brojke", "gleda", "tekst"), "bez broja"), (("brojke", "gleda", "tekst"), "{broj}" + "x" * 90),
                       (("novosti", "rss", 0, "adresa"), "javascript:alert(1)"), (("novosti", "rss", 0, "najvise"), 99),
                       (("novosti", "kalendar", "sat"), 24), (("poruke", "polja"), []), (("grupa", 0, "usluge"), {"Server1": "http://x"}),
                       (("server", 0), {}), (("novosti", "rss"), "x"), (("grupa", 0, "usluge"), [])):
            p = copy.deepcopy(self.p)
            m = p
            for k in put[:-1]:
                m = m[k]
            m[put[-1]] = v
            with self.subTest(put=put), self.assertRaises(pst.Greska):
                pst.provjeri(p)

    def test_greske_se_zbrajaju(self):
        g = Greske()
        for _ in range(3):
            g.emit(logging.LogRecord("x", logging.WARNING, "", 0, "pao %s", ("Server1",), None))
        self.assertEqual([(z["tekst"], z["puta"]) for z in g.zapisi], [("pao Server1", 3)])


if __name__ == "__main__":
    unittest.main()
