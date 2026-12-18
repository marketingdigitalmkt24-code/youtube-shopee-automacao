import sys,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"affiliate"))
from buying_intent import ranked,site_offer,evidence


class Intent(unittest.TestCase):
    def test_quality(self):
        p=dict(name="Prateleira de cozinha",sales=800,rating=4.9,commission_rate=.06,price_min=69,
               item_id="123",affiliate_url="https://s.shopee.com.br/A",image_url="https://img/1")
        low=dict(p,sales=12,rating=4.5,commission_rate=.4,trending_topic="viral")
        self.assertEqual(ranked([low,p,dict(p,commission_rate=0),dict(p,rating=3),dict(p,price_min=0)]),[p,low])
        self.assertIn("4,9",evidence(p))
        p["product_url"]="https://shopee.com.br/product/1/123"
        with patch("fetch_shopee_products.generate_tracking_link",return_value="https://s.shopee.com.br/B") as link:
            self.assertEqual(site_offer(p,"id","secret")["affiliate_url"],"https://s.shopee.com.br/B")
            self.assertEqual(link.call_args.args[1],["codigo","item123"])
            link.return_value=""
            self.assertEqual(site_offer(p,"id","secret"),p)
