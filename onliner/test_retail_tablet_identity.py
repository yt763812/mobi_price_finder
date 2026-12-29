import unittest
from . import retail_tablet_identity as t
from .retail_catalog_search import resolve_batch
from .test_retail_opportunities import offer

SUP="Планшет HUAWEI MatePad 11.5 PaperMatte WiFi 8/256GB сиреневый[TXZ-W09] + клавиатура"
CARD="MatePad 11.5 PaperMatte Wi-Fi 8/256GB [TXZ-W09] (сиреневый, с клавиатурой)"
class Directory:
    def __init__(self,products):self.products=products
    def get(self,path):
        return {"/sections":{"284":"Планшеты"},"/sections/284/manufacturers":{"2":"Huawei"},"/sections/284/manufacturers/2/products":self.products}[path]
    def check_deadline(self):pass

class TabletTests(unittest.TestCase):
    def test_exact_bundle_code(self):
        a,b=t._parts(SUP),t._parts(CARD,"Huawei")
        self.assertTrue(t.matches(a,b))
        self.assertEqual(a["bundle"],("keyboard",))
        self.assertEqual(a["code"],"TXZ-W09")
        r=t.resolve(Directory({"123":CARD}),SUP)
        self.assertEqual(r["status"],"exact")
        self.assertTrue(t.verify(SUP,r))

    def test_no_match_different_sku_bundle_color_memory(self):
        for other in (CARD.replace("TXZ-W09","TXZ-W19"),CARD.replace(" [TXZ-W09]",""),
                      CARD.replace(", с клавиатурой",""),CARD.replace("клавиатурой","стилусом"),
                      CARD.replace("сиреневый","серый"),CARD.replace("8/256","6/256"),
                      CARD.replace("Wi-Fi","LTE"),CARD.replace("PaperMatte","Paperlike")):
            self.assertEqual(t.resolve(Directory({"123":other}),SUP)["status"],"not_found",other)

    def test_unmodelled_bundle_missing_color(self):
        self.assertIsNone(t._parts(SUP+" + чехол"))
        self.assertIsNone(t._parts(SUP.replace("сиреневый","")))
        self.assertIsNone(t._parts(SUP+" + 2 стилуса"))
        self.assertIsNone(t._parts(SUP.replace("WiFi","")))
        self.assertIsNone(t._parts(SUP.replace("клавиатура","клавиатура без стилуса")))

    def test_end_to_end_and_original_kept(self):
        row=dict(offer(name=SUP),external=True,web_category="tablets")
        groups,stats=resolve_batch([row],{},catalog=Directory({"123":CARD}))
        self.assertEqual(stats["matched_products"],1)
        self.assertEqual(groups["123"][0][1]["original_name"],SUP)
        self.assertIn("клавиатура",groups["123"][0][0]["model"])
        groups,stats=resolve_batch([row],{},catalog=Directory({"123":CARD,"124":CARD}))
        self.assertEqual(groups,{})
        self.assertEqual(stats["catalog_ambiguous"],1)
        self.assertEqual(stats["rejected_examples"][0]["nearby"][0]["title"],CARD)
