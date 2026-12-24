import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class Test(unittest.TestCase):
    def test_kljuc(self):
        with tempfile.TemporaryDirectory() as t:
            m, tajne = Path(t), Path(t) / "tajne.env"
            tajne.write_text("DISCORD_TOKEN=stari\nSONARR_API_KEY=stari\n")
            def pokreni(redak):
                (m / "kljuc.novi").write_text(redak)
                (m / "zahtjev").write_text("1")
                subprocess.run([sys.executable, "pulse-primijeni", t, str(tajne)], check=True, capture_output=True)
                self.assertFalse((m / "kljuc.novi").exists() or (m / "zahtjev").exists())
            for lose in ("PATH=" + "a" * 32, "SONARR_API_KEY=" + "a" * 32 + "\nLD_PRELOAD=/tmp/x", "SONARR_API_KEY=kratko"):
                pokreni(lose)
                self.assertEqual(tajne.read_text(), "DISCORD_TOKEN=stari\nSONARR_API_KEY=stari\n")
            pokreni("SONARR_API_KEY=" + "b" * 32 + "\n")
            pokreni("Server3_JELLYFIN_KEY=" + "c" * 32 + "\n")
            self.assertEqual(tajne.read_text(), "DISCORD_TOKEN=stari\nSONARR_API_KEY=" + "b" * 32 + "\nServer3_JELLYFIN_KEY=" + "c" * 32 + "\n")


if __name__ == "__main__":
    unittest.main()
