import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"affiliate"))
from variety import identify,key,themed


def offers(*names):
    return [dict(item_id=str(i),name=n,image_url=f"https://img/{i}",affiliate_url="https://link")
            for i,n in enumerate(names,1)]


class VarietyTests(unittest.TestCase):
    def test_keyboard_not_beauty(self):
        titles=offers("Base suporte inclinado teclado gamer","Batom vermelho","Mouse USB","Monitor gamer","Teclado RGB")
        batch=themed(titles,set(),set(),5)
        self.assertEqual([p["item_id"] for p in batch],["1","3","4"])
        self.assertEqual({p["keyword"] for p in batch},{"informática"})
        self.assertEqual(identify("Base para notebook")[0],"informática")
        self.assertNotEqual(identify("Base universal")[0],"beleza")
        self.assertFalse(themed(titles[:3],set(),set(),5))

    def test_same_family(self):
        keys={key(n) for n in ["Espeto Giratório Elétrico Flex","Kit Com 2 Espetos Giratório Elétrico","Espeto giratorio carrossel 16"]}
        self.assertEqual(len(keys),1)
        self.assertEqual(key("Kit cantinho do café"),key("Placa MDF Cantinho do Cafe"))
        batch=themed(offers("Espeto giratório","Panela","Talheres","Caneca","Panela azul"),keys,set(),5)
        self.assertEqual(len(batch),3)
        self.assertNotIn("1",[p["item_id"] for p in batch])

    def test_image_and_history(self):
        rows=offers("Batom","Shampoo","Perfume","Esmalte")
        rows[0]["image_url"]=rows[1]["image_url"]
        self.assertFalse(themed(rows,set(),{"4"},5))
        self.assertFalse(themed(rows,{key("Perfume")},set(),5))
