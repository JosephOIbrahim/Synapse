"""Decodes the fake pictures written by ``pdgjob.topcook``."""
import json
from types import SimpleNamespace

FLOAT = "float"


class ImageInput:
    @classmethod
    def open(cls, path):
        try:
            self = cls()
            self.size = json.loads(open(path).read())["size"]
            return self
        except ValueError:
            return None

    def spec(self):
        w, h = self.size
        return SimpleNamespace(width=w, height=h, full_width=w, full_height=h, x=0, y=0, full_x=0, full_y=0,
                               nchannels=4, channelnames=["R", "G", "B", "A"])

    def read_image(self, *_):
        import numpy as np
        return np.zeros((self.size[1], self.size[0], 4), dtype="f4")

    def seek_subimage(self, *_):
        return False

    def close(self):
        pass
