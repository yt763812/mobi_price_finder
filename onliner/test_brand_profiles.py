import unittest
from .brand_profiles import PROFILES, suggested_profile
from .publication import clean_profile

class BrandProfilesTest(unittest.TestCase):
    def test_templates(self):
        self.assertEqual(len(PROFILES),10)
        for name, profile in PROFILES.items():
            self.assertEqual(clean_profile(profile),profile)
            self.assertEqual(suggested_profile({'catalog_lookup':{'section_id':181,'manufacturer_name':name.upper()}}),profile)
    def test_scope(self):
        self.assertEqual(suggested_profile({'catalog_lookup':{'section_id':999,'manufacturer_name':'Samsung'}}),PROFILES['samsung'])
        self.assertIsNone(suggested_profile({'catalog_lookup':{'section_id':181,'manufacturer_name':'unknown'}}))

    def test_default_profile_and_override(self):
        from .publication import new_profile
        item={'model':'Xiaomi','catalog_lookup':{'section_id':181,'manufacturer_name':'Xiaomi'}}
        self.assertEqual(new_profile(item)['producer'],PROFILES['xiaomi']['producer'])
        item['catalog_lookup']['publication_profile']=dict(PROFILES['xiaomi'],importer='Другой импортёр')
        self.assertEqual(new_profile(item)['importer'],'Другой импортёр')
        item['catalog_lookup']={'section_id':181,'manufacturer_name':'Honor'}
        with self.assertRaises(ValueError):new_profile(item)
