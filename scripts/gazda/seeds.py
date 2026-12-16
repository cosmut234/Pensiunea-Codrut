"""An empty archive starts with four reviewed, public, unoccupied rooms/spaces."""
from hashlib import sha256

from .photos import normalize

# Pin the bytes reviewed, not just filenames. Replacing a photograph on the site
# must not silently approve a new image containing guests.
PHOTOS = {
    "camsim": ("786348975c757fe18fb07bdc301355235f49d277f44ff41e2eb28e81f01ae3ce",
               "Cameră dublă cu grinzi de lemn, perdele în lumină și prosoape împăturite pe pat."),
    "biliard": ("c6cd4cad3a3702e93911555d14159a01d6dee7e688ce06d5215ee91f23af6bad",
                "Masă verde de biliard cu bilele așezate în triunghi. În lateral, mese de tenis."),
    "joaca": ("53e26d1e3b580f2f979a109023d56fa96ee2214726c63030213e2f390c8f8046",
              "Cameră de joacă cu măsuțe colorate, ursuleți și o căsuță lângă fereastră."),
    "terasa": ("ddf9410c96f158255a6ab30ec913368f4ec9859123c90bbec5f302f7c7a0a971",
               "Terasă acoperită, cu balansoar de lemn, perne colorate și vedere spre curte înverzită."),
}


def load(folder):
    for name, (digest, summary) in PHOTOS.items():
        path = folder / f"{name}-720.webp"
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError(f"Unreviewed seed photo: {name}")
        meta = dict(kind="photo", safe=True, summary=summary,
                    season="vara" if name == "terasa" else "oricand", tags=[])
        yield normalize(raw, seed=True), meta
