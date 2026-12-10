import unittest
from unittest.mock import MagicMock, AsyncMock, patch
from types import SimpleNamespace
import catalog_profiles as p
import catalog_ui as ui
import reference_catalog as r


class ProfileTests(unittest.TestCase):
    def test_seed_validation(self):
        for category,rows in p.SEEDS.items():
            self.assertEqual(p.validate(category,p.seed_fields(rows)),p.seed_fields(rows))

    def test_unknown_category_and_typed_evidence(self):
        fields=p.validate('Future appliances',[dict(key='volume',label='Volume',kind='number',unit='L',required=True),
                          dict(key='finish',label='Finish',kind='text',required=False)])
        self.assertEqual(p.compare_evidence(fields,{'volume':1},{'volume':1})['status'],'attributes_equal')
        self.assertEqual(p.compare_evidence(fields,{'volume':True},{'volume':1})['missing'],['volume'])
        self.assertEqual(p.compare_evidence(fields,{'volume':1},{'volume':2})['conflicts'],['volume'])
        self.assertEqual(p.compare_evidence(fields,{'volume':1,'finish':'ice'},{'volume':1})['status'],'uncertain')
        self.assertEqual(p.compare_evidence([],{}, {})['status'],'uncertain')
        with self.assertRaises(ValueError):p.validate('Future appliances',fields+fields)

    def test_profile_revision_and_audit(self):
        fields=p.seed_fields(p.SEEDS['Холодильники'])
        connect=MagicMock()
        conn=connect.return_value.__enter__.return_value
        conn.execute.return_value.fetchone.return_value=dict(category_key='холодильники',
            category='Холодильники',fields=fields,revision=2,updated_by=17)
        row=p.save_profile('Холодильники',fields,17,connect=connect)
        self.assertEqual(row['revision'],2)
        sql,params=conn.execute.call_args.args
        self.assertIn('profile_history',sql)
        self.assertEqual(params[-2:],(2,17))

    def test_group_field_whitelist_and_missing_table(self):
        connect=MagicMock()
        conn=connect.return_value.__enter__.return_value
        conn.execute.return_value.fetchone.return_value={'name':None}
        self.assertEqual(r.overview(connect=connect)['total'],0)
        self.assertEqual(r.groups('category',connect=connect),[])
        with self.assertRaises(ValueError):r.groups('invalid',connect=connect)

    def test_profile_text_explicit_draft(self):
        text=ui.profile_text(dict(category='Холодильники',revision=1,fields=p.seed_fields(p.SEEDS['Холодильники'])))
        self.assertIn('Черновой',text)
        self.assertIn('mpn',text)


class CatalogUiTests(unittest.IsolatedAsyncioTestCase):
    def handlers(self, allowed=True, owner=False):
        app=MagicMock()
        ui.register(app,lambda update:allowed,lambda update:owner)
        handlers=[c.args[0].callback for c in app.add_handler.call_args_list]
        return [handlers[0],handlers[1],handlers[-1]]

    async def test_no_access_and_no_schema_mutation_for_manager(self):
        command,schema,callback=self.handlers(allowed=False)
        msg=SimpleNamespace(reply_text=AsyncMock(),text='/catalog')
        update=SimpleNamespace(effective_message=msg,effective_chat=SimpleNamespace(type='private'))
        with patch.object(ui.catalog,'discover') as discover:
            await command(update,SimpleNamespace(args=['test']))
            discover.assert_not_called()
        command,schema,callback=self.handlers()
        msg.text='/catalog_schema Test | []'
        with patch.object(ui.profiles,'save_profile') as save:
            await schema(update,None)
            save.assert_not_called()

    async def test_search_does_not_call_supplier_search(self):
        command,_,_=self.handlers()
        msg=SimpleNamespace(reply_text=AsyncMock())
        update=SimpleNamespace(effective_message=msg,effective_chat=SimpleNamespace(type='private'))
        with patch.object(ui.catalog,'discover',return_value=[]) as discover:
            await command(update,SimpleNamespace(args=['Future','ZX900']))
            discover.assert_called_once_with('Future ZX900',limit=11)
        self.assertIn('Нет записей',msg.reply_text.call_args.args[0])
