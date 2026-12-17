import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"affiliate"))
from product_motion import kind,diagram,TITLES,footage
import fetch_shopee_products as feed


class MotionTests(unittest.TestCase):
    def test_animation(self):
        self.assertEqual(kind("Robô Aspirador de Pó"),"robot")
        self.assertEqual(kind("Refil para mop"),"detail")
        self.assertEqual(kind("Organizador de gaveta"),"drawer")
        self.assertEqual(kind("Boné Bordado Bulls estilo Chicago aba curva SnapBack"),"snap")
        self.assertEqual(kind("Boné fechado"),"detail")
        self.assertIsNone(footage("../123"))
        image=Image.new("RGB",(480,480),"white")
        for k in TITLES:
            self.assertNotEqual(diagram(k,.05,image).tobytes(),diagram(k,.71,image).tobytes(),k)

    def test_offline_trends(self):
        with patch.object(feed,"fetch_viral_products",side_effect=RuntimeError()),patch.object(
                feed,"fetch_trending_products",return_value=([dict(name="Mop giratório",item_id="11",rating=4.7),
                dict(name="Ventilador pequeno",item_id="12",rating=2)],["mop"])):
            hits,_,_=feed.trends_first("a","b","2026-12-17")
            self.assertEqual([p["item_id"] for p in hits],["11"])
