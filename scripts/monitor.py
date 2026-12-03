"""Public-source change monitor; first run establishes baseline."""
from pathlib import Path
from datetime import datetime, timezone, timedelta
from urllib.parse import urlparse, urljoin, urlunparse
import hashlib,json,re,os
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import requests
from bs4 import BeautifulSoup
from dateutil.parser import parse as parse_date
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/'data/news.json'; STATE=ROOT/'data/state.json'
SOURCES={
 'superbet':{'zendesk':['https://support.superbet.pl','https://support.superbet.gr'],'pages':['https://superbet.pl/wiki/wyzwania','https://superbet.ro/wiki/provocarea-101-betbuilder-23112026']},
 'betano':{'zendesk':['https://support-ro.betano.com','https://support.betano.pe','https://support.betano.cz','https://support.betano.ph','https://support-ec.betano.com'],'pages':['https://kaizengaming.com/news/']},
 'sisal':{'pages':['https://www.sisal.com/eng/news-media','https://www.sisal.it/news/sisal-lancia-sisaltipster-la-social-community-dedicata-allinformazione-sportiva','https://www.sisalfunclub.it/','https://www.sisal.it/news/','https://www.sisal.it/bonus/special-game-time-escape']},
 'sportsbet':{'zendesk':['https://helpcentre.sportsbet.com.au'],'pages':['https://flutter.com/news-media/blogs/']},
 'draftkings':{'pages':['https://www.draftkings.com/leagues/','https://sportsbook.draftkings.com/pools','https://ir.aboutdraftkings.com/overview/','https://dknetwork.draftkings.com/']},
 'sts':{'pages':['https://pomoc.sts.pl/promocje-i-bonusy/','https://promocja.sts.pl/','https://pomoc.sts.pl/wizjoner/']},
 'sbk':{'zendesk':['https://help.getsbk.com'],'pages':[]},
 'sky':{'pages':['https://www.skysports.com/games','https://super6.skysports.com/']},
}
INNOVATIONS=json.loads((ROOT/'data/innovations.json').read_text())
INNOVATION_IDS={x['id'] for x in INNOVATIONS}
SOURCES.update({x['id']:{'pages':x['pages']} for x in INNOVATIONS})
WORDS={'vyzvy':r'challenge|mission|quest|achievement|badge|gamification|gamifi|group goal|výzv', 'komunita':r'community|social|supersocial|bet feed|tipster|friends|mates|społecz|gracze typuj|comunit|comunid|κοινότ|feed|komunit', 'soutez':r'contest|challenge|tournament|competition|trivia|arena|mini.?league|pool[s]?\b|super 6|super6|quiz|fantasy|leaderboard|ranking|wizjoner|maraton|wyzwan|turniej|soutěž|tipovac|torne|concor|sfid|διαγωνισ|kvíz', 'bonus':r'bonus|reward|loyalty|free.?bet|promotion|cashback|winbooster|bonuseria|odměn|premi[ao]|promoc|ofert|odds boost|prize boost|the assist|επιβράβ'}
EXCLUDE=r'fantasy golf|championship predictions|odds, full field|social innovation monitor|proč nevidím|why can.t i see|why can.t you see|fantasy basketball|fantasy baseball|fantasy hockey|DFS targets|power rankings|fantasy picks|fantasy advice|fantasy football|start or sit|start/sit|must.start|running back picks|sports betting news|reklamacja promocji|notizie di social gaming|privacy|cookie|responsible gambling|safer gambling|anti.money|terms of use|sponsorship|job vacancy|financial results|investor relations|deposit method|withdrawal method|betting tips|match preview|predictions for|odds for'
SESSION=requests.Session();SESSION.headers['User-Agent']='PublicSourceResearchMonitor/1.1'
SESSION.mount('https://',HTTPAdapter(max_retries=Retry(total=2,connect=2,read=1,status=2,backoff_factor=1,status_forcelist=(429,500,502,503,504),allowed_methods=frozenset(['GET']),respect_retry_after_header=False,raise_on_status=False)))
now=datetime.now(timezone.utc); today=now.date().isoformat(); start=(now.date()-timedelta(days=7)).isoformat()
errors=[];coverage={}
def record_error(co,url,e):
 response=getattr(e,'response',None)
 code=response.status_code if response is not None else None
 labels={401:'vyžaduje autorizaci',403:'přístup odmítnut',404:'stránka nenalezena',410:'stránka odstraněna',429:'omezení počtu požadavků',451:'právní omezení'}
 reason=labels.get(code,'dočasná chyba serveru' if code and code>=500 else 'chyba HTTP') if code else (str(e)[:160] if isinstance(e,ValueError) else type(e).__name__)
 errors.append(f'{co}: {url} – '+(f'HTTP {code}: ' if code else '')+reason)
 coverage[co]['failed']+=1
def clean(t):return ' '.join(BeautifulSoup(str(t or ''),'html.parser').get_text(' ',strip=True).split())
def norm(u):
 p=urlparse(u);return urlunparse(('https' if p.scheme in ('http','https') else p.scheme,p.netloc,p.path.rstrip('/') or '/','','',''))
def classify(t,innovation=False):
 if re.search(EXCLUDE,t,re.I):return None
 if innovation and re.search(r'fantasy challenge|survivor|pick.?em|trivia|tournament|contest',t,re.I):return 'soutez'
 order=('vyzvy','komunita','soutez','bonus') if innovation else ('komunita','soutez','bonus')
 return next((k for k in order if re.search(WORDS[k],t,re.I)),None)
def date(s):
 try:
  if not re.search(r'\b20\d{2}\b',str(s)):return None
  d=parse_date(str(s)).date().isoformat();return d if d<=today else None
 except Exception:return None
def get(u):
 r=SESSION.get(u,timeout=18);r.raise_for_status();return r
BLOCK_PAGE=re.compile(r'access denied|verify (that )?you are human|captcha|just a moment|request blocked|not available in your (country|region)',re.I)
def parse_page(html,url,final_url):
 soup=BeautifulSoup(html,'html.parser');h=soup.find('h1');title=clean(h or soup.title)
 main=soup.select_one('.article-body, .entry-content, article, main, [role=main]') or soup.body
 if not main:return None,[]
 meta=soup.select_one('meta[property="article:published_time"],meta[name="datePublished"],meta[itemprop="datePublished"]')
 tm=soup.find('time',attrs={'datetime':True});published=date(meta.get('content')) if meta else date(tm.get('datetime')) if tm else None
 for t in main.select('script,style,nav,footer,header,noscript'):t.decompose()
 body=clean(main)[:12000];links=[]
 for a in main.select('a[href]'):
  label=clean(a);u=norm(urljoin(final_url,a['href']));p=urlparse(u)
  if p.scheme=='https' and p.netloc==urlparse(final_url).netloc and u!=norm(url) and len(label)>8 and classify(label,True) and len(p.path)>4:links.append((u,label))
 if BLOCK_PAGE.search(title) or BLOCK_PAGE.search(body[:450]):raise ValueError('Server zobrazil omezení přístupu')
 return dict(url=norm(url),title=title,body=body,published=published),links
def public_page(url):
 r=get(url)
 a,links=parse_page(r.text,url,r.url)
 if a and (len(a['body'])>=80 or links):return a,links
 # Render only normally accessible HTTP 200 pages whose HTML has no useful content.
 # Explicit refusal, regional restriction or CAPTCHA is never bypassed.
 with sync_playwright() as p:
  browser=p.chromium.launch(headless=True)
  page=browser.new_page()
  try:
   host=urlparse(r.url).hostname
   def route_request(route):
    req=route.request
    if req.is_navigation_request() and req.frame==page.main_frame and urlparse(req.url).hostname!=host:route.abort()
    else:route.continue_()
   page.route('**/*',route_request)
   response=page.goto(r.url,wait_until='domcontentloaded',timeout=20000)
   if not response or response.status>=400:raise ValueError('Vykreslení stránky nebylo dostupné')
   page.wait_for_timeout(1600)
   rendered,rendered_links=parse_page(page.content(),url,page.url)
   if rendered and (len(rendered['body'])>=80 or rendered_links):return rendered,rendered_links
  finally:browser.close()
 raise ValueError('Stránka neposkytla čitelný veřejný obsah ani po vykreslení')
def zendesk(base):
 locale={'https://helpcentre.sportsbet.com.au':'en-us','https://help.getsbk.com':'en-gb','https://support.superbet.pl':'pl','https://support.superbet.gr':'en-us','https://support-ro.betano.com':'en-us','https://support.betano.pe':'es','https://support.betano.cz':'cs','https://support.betano.ph':'en-us','https://support-ec.betano.com':'en-us'}.get(base)
 path='/api/v2/help_center/articles.json?sort_by=updated_at&sort_order=desc&per_page=100'
 url=base+path
 for i in range(3):
  try:j=get(url).json()
  except requests.HTTPError as e:
   if i!=0 or not locale or e.response is None or e.response.status_code not in (400,404):raise
   url=base+path.replace('/articles.json','/'+locale+'/articles.json');j=get(url).json()
  if not isinstance(j.get('articles'),list):raise ValueError('Odpověď neobsahuje veřejné články')
  for a in j.get('articles',[]):
   title=clean(a.get('title'));body=clean(a.get('body'))[:12000]
   if classify(title):yield dict(url=norm(a['html_url']),title=title,body=body,published=date(a.get('created_at')))
  url=j.get('next_page')
  if not url:break
def screenshot(browser,n):
 try:
  p=browser.new_page(viewport={'width':1280,'height':920},device_scale_factor=1)
  try:
   resp=p.goto(n['url'],wait_until='domcontentloaded',timeout=25000);p.wait_for_timeout(1000)
   if not resp or resp.status>=400:return
   body=p.locator('body').inner_text(timeout=5000)
   if len(body.strip())<100 or re.search(r'access denied|captcha|verify you are human|not available in your (country|region)',body[:1500],re.I):return
   dest='screenshots/'+n['id']+'.png';p.screenshot(path=str(ROOT/dest),full_page=False);n['screenshot']=dest
  finally:p.close()
 except Exception:pass
def main():
 data=json.loads(DATA.read_text());state=json.loads(STATE.read_text()) if STATE.exists() else {};first=not STATE.exists();current=[]
 pending=data.setdefault('pending',[]); all_items=data['items']+pending; evidence={}
 existing={n['id'] for n in all_items}|{n['id'] for n in data.get('rejected',[])}; known_urls={(n['company'],norm(n['url'])) for n in all_items};initialized=set(state.get('initialized',[]));old=state.get('pages',{});new=dict(old)
 for co,cfg in SOURCES.items():
  candidates={};healthy=False;coverage[co]={'checked':0,'available':0,'failed':0,'candidates':0}
  for base in cfg.get('zendesk',[]):
   coverage[co]['checked']+=1
   try:
    for a in zendesk(base):candidates[a['url']]=a
    healthy=True;coverage[co]['available']+=1
   except Exception as e:record_error(co,base,e)
  for url in cfg.get('pages',[]):
   coverage[co]['checked']+=1
   try:
    a,links=public_page(url)
    if not a or (len(a['body'])<80 and not links) or re.search(r'access denied|verify you are human|captcha|just a moment',a['title'],re.I):raise ValueError('Stránka neposkytla použitelný veřejný obsah')
    healthy=True;coverage[co]['available']+=1
    if a and classify(a['title'],co in INNOVATION_IDS) and urlparse(url).hostname!='flutter.com':candidates[a['url']]=a
    for u,label in list(dict.fromkeys(links))[:20]:
     try:
      child,_=public_page(u)
      if child and classify(child['title'],co in INNOVATION_IDS) and (urlparse(url).hostname!='flutter.com' or re.search(r'\bSportsbet\b',child['title'],re.I)):candidates[child['url']]=child
     except Exception:continue
   except Exception as e:record_error(co,url,e)
  coverage[co]['candidates']=len(candidates)
  if not healthy and not candidates:continue
  for url,a in candidates.items():
   cat=classify(a['title'],co in INNOVATION_IDS);body=a['body']
   if not cat or len(body)<80:continue
   k=co+'|'+url;fingerprint=hashlib.sha256((a['title']+'\n'+body).encode()).hexdigest();prev=old.get(k);new[k]=fingerprint
   changed=prev is not None and prev!=fingerprint;fresh=prev is None and a['published'] and start<=a['published']<=today
   discovered=prev is None and co in initialized and (not a['published'] or start<=a['published']<=today)
   if not (changed or fresh or discovered):continue
   nid=hashlib.sha256((k+'|'+fingerprint).encode()).hexdigest()[:20]
   if nid in existing or (not changed and (co,url) in known_urls):continue
   title=a['title'];summary='';detail=''
   kind='Změna veřejné stránky – k ověření' if changed else 'Nově nalezený článek – k ověření'
   item=dict(id=nid,company=co,category=cat,title=title,summary=summary,detail=detail,url=url,date=a['published'] if fresh and not changed else None,detected=today,baseline=False,kind=kind,source='Veřejný zdroj',confidence='Automaticky zachycený kandidát; datum vydání produktu neověřeno',screenshot=None)
   pending.append(item);current.append(item);existing.add(nid)
   evidence[nid]={'title':a['title'],'text':body[:12000],'published':a['published'],'excerpt':'','headings':[],'media':[]}
  initialized.add(co)
 targets=current+[n for n in data['items'] if not n.get('screenshot') and n not in current]
 # Public repository: do not republish third-party screenshots by default.
 # Enable only after reviewing source permissions, privacy and licensing.
 if targets and os.getenv('CAPTURE_PUBLIC_SCREENSHOTS')=='true':
  try:
   with sync_playwright() as p:
    browser=p.chromium.launch(headless=True)
    for n in targets[:24]:screenshot(browser,n)
    browser.close()
  except Exception as e:errors.append('Screenshoty: '+type(e).__name__)
 report={'start':start,'end':today,'innovationMonitoring':True,'ids':[],'candidateIds':[n['id'] for n in current],'note':('První běh: základní inventura zdrojů. ' if first else '')+'Automatické záchyty jsou kandidáti k ověření, ne potvrzená produktová vydání. Prázdný výsledek neznamená, že firma nic nevydala.','errors':errors,'coverage':coverage}
 same=next((r for r in data.get('reports',[]) if r['end']==today),None)
 if same:report['ids']=list(dict.fromkeys(same['ids']+report['ids']))
 data['reports']=[report]+[r for r in data.get('reports',[]) if r['end']!=today];data.update(updated=today,weekStart=start,status='live')
 DATA.write_text(json.dumps(data,ensure_ascii=False,indent=2));STATE.write_text(json.dumps({'pages':new,'initialized':sorted(initialized)},indent=2))
 (ROOT/'.monitor-evidence.json').write_text(json.dumps(evidence,ensure_ascii=False))
 print(f'{len(current)} kandidátů čeká na podrobnou analýzu; {len(errors)} omezení')
if __name__=='__main__':main()
