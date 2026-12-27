"""Conservative SQL prefilter for already indexed discovery data.

Keep the old parser fingerprint unchanged: this module only changes transport.
Missing or structurally questionable cache entries are always retained.
The existing Python exact key and ordered subsequence tests still run.
"""
import os
import re
from . import supplier_index as si
from .name_memo import NameMemo

_memo = None


def memory_memo():
    global _memo
    budget = si.setting('SUPPLIER_NAME_MEMO_MIB', 64, 0, 256) * 1024 * 1024
    if _memo is None or _memo.budget != budget:
        _memo = NameMemo(budget)
    return _memo if budget else None

# Every exact-key hit needs the cached model key. Every prefix hit needs
# the first token of at least one normalized name. No other rule is used.
# Use CASE for array operations: SQL need not short-circuit OR predicates.
FILTER_SQL=si.INDEX_SQL+"""
 AND (
  d.name_hash IS NULL OR
  CASE WHEN jsonb_typeof(d.payload)='object'
       AND d.payload ? 'variant'
       AND CASE WHEN jsonb_typeof(d.payload)='object' THEN (d.payload - ARRAY['variant','names'])='{}'::jsonb ELSE false END
       AND jsonb_typeof(d.payload->'names')='array'
  THEN CASE WHEN jsonb_array_length(d.payload->'names') BETWEEN 1 AND 2
             AND jsonb_typeof(d.payload->'names'->0)='string'
             AND (jsonb_array_length(d.payload->'names')=1 OR jsonb_typeof(d.payload->'names'->1)='string')
             AND (
                 (d.payload->'variant'='null'::jsonb AND d.model_key IS NULL)
                 OR (jsonb_typeof(d.payload->'variant')='object'
                     AND d.payload->'variant' ?& ARRAY['model','storage','color','year','sim','network']
                     AND jsonb_typeof(d.payload->'variant'->'model')='string'
                     AND d.model_key IS NOT NULL AND d.model_key<>''
                     AND d.model_key=d.payload->'variant'->>'model'
                     AND CASE WHEN jsonb_typeof(d.payload->'variant')='object' THEN ((d.payload->'variant') - ARRAY['model','storage','ram','color','year','sim','network'])='{}'::jsonb ELSE false END
                     AND jsonb_typeof(d.payload->'variant'->'storage') IN ('number','null')
                     AND jsonb_typeof(d.payload->'variant'->'year') IN ('number','null')
                     AND (NOT (d.payload->'variant' ? 'ram') OR jsonb_typeof(d.payload->'variant'->'ram') IN ('number','null'))
                     AND jsonb_typeof(d.payload->'variant'->'color') IN ('string','null')
                     AND jsonb_typeof(d.payload->'variant'->'sim') IN ('string','null')
                     AND jsonb_typeof(d.payload->'variant'->'network') IN ('string','null'))
             )
       THEN COALESCE(d.model_key=ANY(%s::text[]),false)
            OR COALESCE(split_part(d.payload->'names'->>0,' ',1)=ANY(%s::text[]),false)
            OR COALESCE(split_part(d.payload->'names'->>1,' ',1)=ANY(%s::text[]),false)
       ELSE true END
  ELSE true END
 )"""


def enabled():
    return os.getenv('SUPPLIER_INDEX_SQL_FILTER','1')=='1'


class FilteredDiscovery(si.Discovery):
    def __init__(self,connect,*,active=False,model_keys=(),first_words=(),include_macbooks=False,macbook_articles=(),tablet_platforms=()):
        super().__init__(connect,active=active,memo=memory_memo() if active else None)
        self.model_keys=sorted(set(model_keys))
        self.first_words=sorted(set(first_words))
        # Only known catalog articles are added, never supplier-controlled regex.
        codes=sorted({str(c).upper() for c in macbook_articles if re.fullmatch(r'[A-Za-z0-9]{5,13}',str(c))})
        terms=([r'(mac[[:space:]-]*book|mb)[[:space:]-]+(air|pro|neo)'] if include_macbooks else [])+codes
        # Known Samsung platforms only (including full articles at the start
        # of a supplier name). No arbitrary supplier strings enter SQL regex.
        from .samsung_tablet import PLATFORMS, SHORT_PLATFORMS
        platforms=sorted(set(tablet_platforms)&(PLATFORMS.keys()|SHORT_PLATFORMS.keys()))
        if platforms:
            terms.append(r'(^|[^[:alnum:]_])sm[[:space:]-]?('+ '|'.join(platforms)+r')')
        self.macbook_filter='|'.join(terms)
        # No current-version rows exist: scanning fresh offers with the
        # original SELECT avoids a useless join to a large obsolete index.
        # Missing evidence always follows the normal name derivation path.
        self.cold=self.active and self.stats.get('current_before') == 0
        self.filtered=self.active and not self.cold and enabled()
        self.stats['sql_filter']=self.filtered
        if self.cold:
            self.stats['mode']='indexed_cold'
        elif self.filtered:
            self.stats['mode']='indexed_filtered'
            self.stats['filter_models']=len(self.model_keys)
            self.stats['filter_first_words']=len(self.first_words)

    def query(self,cur):
        if self.active and self.cold:
            cur.execute(si.LEGACY_SQL)
        elif self.active and self.filtered:
            sql=FILTER_SQL
            if self.macbook_filter:
                # Retain names with incomplete cached configurations and names
                # where a supplier put the article before the family.
                sql=sql.replace('  ELSE true END\n )','  ELSE true END\n  OR o.original_name ~* %s\n )')
            params=(self.parser_version,self.model_keys,self.first_words,self.first_words)
            cur.execute(sql,params+(self.macbook_filter,) if self.macbook_filter else params)
        else:
            super().query(cur)

    def disable_read(self):
        super().disable_read()
        self.stats['sql_filter']=False

    def finish(self):
        result=super().finish()
        if result['sql_filter']:
            # This denominator covers transported eligible rows, NOT all
            # fresh offers. Never compare directly to full-scan hit_pct.
            result['hit_pct_scope']='transferred_eligible'
        return result

