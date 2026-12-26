import importlib.util
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import postavke as pst

s = importlib.util.spec_from_file_location("docker_pokreni", Path(__file__).with_name("docker-pokreni.py"))
d = importlib.util.module_from_spec(s)
s.loader.exec_module(d)
ENV = {"PULSE_LOZINKA": "dobra lozinka", "DISCORD_TOKEN": "t" * 60, "KANAL_ID": "1" * 18, "JELLYFIN_IME": "Kino",
       "JELLYFIN_ADRESA": "http://192.0.2.11:8096", "JELLYFIN_KLJUC": "k" * 32, "GLANCES_ADRESA": "http://192.0.2.11:61208"}


class Verzija(unittest.TestCase):
    def test_ista_na_stranici_i_u_popisu_promjena(self):
        citaj = lambda *p: Path(__file__).parent.joinpath(*p).read_text(encoding="utf-8")
        self.assertEqual(re.search(r'VERZIJA = "(.+?)"', citaj("web", "app.js"))[1], re.search(r"^## v(\S+)$", citaj("CHANGELOG.md"), re.M)[1])


class Test(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        m = Path(t.name)
        (m / "web").mkdir()
        for ime, v in (("WEB", m / "web"), ("BOT", m / "bot"), ("TAJNE", m / "tajne.env")):
            p = mock.patch.object(d, ime, v)
            p.start()
            self.addCleanup(p.stop)

    def test_prvo_pokretanje(self):
        d.prvi_put(ENV)
        p = json.loads((d.WEB / "postavke.json").read_text(encoding="utf-8"))
        self.assertEqual((p, p["server"][0]["ime"], p["novosti"]["kalendar"]["ukljuceno"]), (pst.provjeri(p), "Kino", False))
        self.assertEqual(d.TAJNE.read_text(), f"DISCORD_TOKEN={'t' * 60}\nKino_JELLYFIN_KEY={'k' * 32}\n")
        self.assertNotIn("dobra", (d.WEB / "lozinka.json").read_text())

    def test_lose_ne_ostavlja_nista(self):
        for k, v in (("KANAL_ID", "abc"), ("PULSE_LOZINKA", "kratka"), ("DISCORD_TOKEN", ""), ("JELLYFIN_IME", "Moj Kino"), ("JELLYFIN_KLJUC", "a\nX=1")):
            with self.assertRaises(SystemExit):
                d.prvi_put({**ENV, k: v})
        self.assertEqual((list(d.WEB.iterdir()), d.TAJNE.exists()), ([], False))

    def test_stranica_ne_dobiva_tajne(self):
        d.prvi_put(ENV)
        with mock.patch.dict(d.os.environ, {**ENV, "PULSE_PROXY": "192.0.2.10"}), mock.patch.object(d.subprocess, "Popen") as p:
            d.pokreni("web")
            d.pokreni("bot")
        web, bot = (c.kwargs["env"] for c in p.call_args_list)
        self.assertFalse(set(ENV) & set(web))
        self.assertEqual((bot["DISCORD_TOKEN"], bot["Kino_JELLYFIN_KEY"], "PULSE_LOZINKA" in bot), ("t" * 60, "k" * 32, False))


if __name__ == "__main__":
    unittest.main()
