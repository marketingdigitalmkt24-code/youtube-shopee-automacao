import sys, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"affiliate"))
import international_demos as demos


class InternationalDemoTests(unittest.TestCase):
    def test_exact_listing(self):
        row=dict(model="Test 42",shop_id="55",url="https://example.org/demo.mp4",sha256="0"*64,
                 networks=["instagram","facebook","youtube"],rights_reference="test",
                 cleared_for_edits_and_ads_br=True)
        product=dict(item_id="123",shop_id="55",name="Batedeira Test 42")
        with patch.object(demos,"catalog",return_value={"123":row}):
            self.assertTrue(demos.approved(product))
            for field in [dict(item_id="89"),dict(shop_id="17"),dict(name="Test 425")]:
                self.assertFalse(demos.approved({**product,**field}))
            row["expires"]="2020-01-01"
            self.assertFalse(demos.approved(product))
            row["expires"]=None
            row["networks"]=["youtube"]
            self.assertFalse(demos.approved(product))
