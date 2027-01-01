"""Official Standard/short-context USD prices with observation-time history."""
import json,os,re
import time
from bisect import bisect_right
from functools import lru_cache
from pathlib import Path
from storage_locations import data_dir
from official_credit_rates import RateCache,OfficialCreditRates,empty_cache,validate_cache,validate_rates,MAX_BYTES

SOURCE='https://developers.openai.com/api/docs/pricing'
DOCUMENT=SOURCE+'.md'


def api_rates(rates):return validate_rates(rates,unknown_cache=True)


def parse_document(raw):
    if len(raw)>MAX_BYTES:raise ValueError('官方价表页面过大')
    text=raw.decode('utf-8')
    if not re.search(r'\bPrices[ \t]+per[ \t]+1M[ \t]+tokens\b',text,re.I):raise ValueError('无法确认单价单位')
    headings=list(re.finditer(r'^(#{1,6})[ \t]+Standard pricing data[ \t]*\r?$',text,re.M))
    if len(headings)!=1:raise ValueError('官方标准价表格式已变化')
    heading=headings[0]
    section=re.split(rf'^(?:#{{1,{len(heading[1])}}}[ \t]+|#{{1,6}}[ \t]+[^\r\n]*pricing data\b)',
                     text[heading.end():],maxsplit=1,flags=re.M|re.I)[0]
    rates={};headers=None;rows=0;divider=False
    for line in section.splitlines()+['']:
        if not line.strip().startswith('|'):
            if headers and not rows:raise ValueError('标准价表缺少数据')
            headers=None;continue
        cells=[v.strip() for v in line.strip().strip('|').split('|')]
        if cells[0]=='Model':
            if headers and not rows:raise ValueError('标准价表缺少数据')
            if cells not in (['Model','Input','Output','Cached input'],['Model','Short context input','Short context output','Short context cached input','Short context 30m write','Short context 12h write','Long context input','Long context output','Long context cached input','Long context 30m write','Long context 12h write']):raise ValueError('官方价表列名已变化')
            headers=cells;rows=0;divider=False;continue
        if headers is None or len(cells)!=len(headers):raise ValueError('官方价表列数已变化')
        if not divider:
            if not all(re.fullmatch(r':?-+:?',v) for v in cells):raise ValueError('标准价表表头不完整')
            divider=True;continue
        rows+=1
        model=re.sub(r' \(<272K context length\)$','',cells[0])
        if model in rates:raise ValueError('官方价表模型重复')
        values=[]
        for i in (1,3,2):
            cell=cells[i]
            if i==3 and cell=='-':values.append(None);continue
            if not re.fullmatch(r'\$\d+(?:,\d{3})*(?:\.\d+)?',cell):raise ValueError('官方价表单价格式已变化')
            values.append(float(cell[1:].replace(',','')))
        rates[model]=dict(name=model,rates=values)
    return api_rates(rates)


class ApiPriceCache(RateCache):
    @staticmethod
    def empty():
        from project_cost import RATES
        return dict(empty_cache(),source=SOURCE,unit='usd_per_million_tokens',context='short',baseline={k:list(v) for k,v in RATES.items()})
    @staticmethod
    def validate(data):
        result=validate_cache(data,SOURCE,'usd_per_million_tokens',api_rates)
        if result.get('context')!='short':raise ValueError('价表上下文类型不正确')
        baseline=result.get('baseline')
        if not isinstance(baseline,dict):raise ValueError('缺少初始价表记录')
        api_rates({k:dict(name=k,rates=v) for k,v in baseline.items()})
        return result
    validate_rates=staticmethod(api_rates)

    def accept(self,rates,now):
        # A missing entire block looks like a valid but shorter document.
        # Keep the last complete table until the source can be confirmed.
        if self.data['versions'] and rates.keys()<self.data['versions'][-1]['rates'].keys():
            raise ValueError('标准价表缺少已收录的模型，保留上次记录')
        super().accept(rates,now)


class OfficialApiPrices(OfficialCreditRates):
    cache_type=ApiPriceCache
    document_url=DOCUMENT
    parse=staticmethod(parse_document)


    RETRY_SECONDS=15*60

    def __init__(self,path,parent=None,clock=time.time,network=None):
        super().__init__(path,parent,clock,network)
        self.timer.setInterval(self.RETRY_SECONDS*1000)
        self._observed_models=set()
        self._requested_models=set()

    def observe_models(self,models):
        self._observed_models={
            re.sub(r'-\d{4}-\d{2}-\d{2}$','',name.lower())
            for name in models if isinstance(name,str) and re.fullmatch(r'gpt-[0-9][a-z0-9.-]{0,110}',name.lower())
        }
        self.ensure_due()

    def ensure_due(self):
        now=self.clock()
        if self.busy or self.last_request is not None and 0<=now-self.last_request<30:return
        data=self.cache.data
        attempted,checked=data['attempted_at'],data['checked_at']
        from project_cost import RATES
        known=set(RATES)|data['baseline'].keys()
        if data['versions']:known.update(data['versions'][-1]['rates'])
        missing=self._observed_models-known
        if attempted>checked and 0<=now-attempted<self.RETRY_SECONDS:return
        retry=attempted>checked
        discover=bool(missing-self._requested_models)
        if retry or discover or self.cache.due(now):
            self._requested_models=missing
            self.request()


def cache_path():
    return data_dir()/'official-api-prices.json'


@lru_cache(maxsize=1)
def _loaded(path,modified,size):return ApiPriceCache(path).data


def catalogue():
    path=cache_path()
    try:st=path.stat();return _loaded(str(path),st.st_mtime_ns,st.st_size)
    except OSError:return ApiPriceCache.empty()


def latest_rates():
    versions=catalogue()['versions']
    return {model:tuple(row['rates']) for model,row in versions[-1]['rates'].items()} if versions else {}


def price_history(manual,builtin):
    # No check timestamps in the pricing identity: unchanged daily checks do
    # not invalidate accounting caches. First-seen time is not an official date.
    data=catalogue()
    # Upgrades may add a model baseline. Preserve pinned rates for models
    # already present in older caches.
    baseline={**builtin,**data.get('baseline',{})}
    return dict(versions=data['versions'],manual=manual,builtin=baseline)


def applicable_rate(values,cached=None):
    if values is None:return None
    a,c,b=values
    if a is None or b is None:return None
    if c is None:
        # Never charge an unknown cache price as zero for positive or
        # unobserved usage. Only a verified empty component costs nothing.
        if type(cached) is not int or cached!=0:return None
        return (a,0,b)
    return tuple(values)


def historical_rate(model,stamp,history,cached=None):
    if model in history['manual']:
        values=history['manual'][model]
    else:
        values=history['builtin'].get(model)
        for version in history['versions']:
            if version['observed_at']>stamp:break
            row=version['rates'].get(model)
            if row is not None:values=row['rates']
    return applicable_rate(values,cached)


class PriceBook:
    """Compile once per projection; event lookups don't reread files/history."""
    def __init__(self,history):
        def valid(values):return tuple(values) if values is not None else None
        self.manual={k:valid(v) for k,v in history['manual'].items()}
        table={k:valid(v) for k,v in history['builtin'].items()}
        self.times=[];self.tables=[table]
        for v in history['versions']:
            table=dict(table);table.update({k:valid(r['rates']) for k,r in v['rates'].items()})
            self.times.append(v['observed_at']);self.tables.append(table)
    def rate(self,model,stamp,cached=None):
        model=re.sub(r'-\d{4}-\d{2}-\d{2}$','',model.lower())
        values=self.manual[model] if model in self.manual else self.tables[bisect_right(self.times,stamp)].get(model)
        return applicable_rate(values,cached)


def shared():
    from PySide6.QtWidgets import QApplication
    app=QApplication.instance()
    if not hasattr(app,'_bailong_api_prices'):
        app._bailong_api_prices=OfficialApiPrices(cache_path(),app)
        app.aboutToQuit.connect(app._bailong_api_prices.close)
    return app._bailong_api_prices
