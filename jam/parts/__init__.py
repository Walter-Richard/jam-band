from jam.parts.base import BeatContext, Note, Part
from jam.parts.bass import Bass
from jam.parts.drums import Drums
from jam.parts.keys import Keys

# role name -> part class. The band is built from the player's instrument
# profile (config.INSTRUMENTS[...].band_roles) using this registry.
PARTS = {"drums": Drums, "bass": Bass, "keys": Keys}

__all__ = ["PARTS", "BeatContext", "Note", "Part", "Drums", "Bass", "Keys"]
