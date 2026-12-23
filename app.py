"""LEADZ single-owner local campaign engine. Python 3.10+, standard library."""
import oauth_mail as oauth
import html
from html.parser import HTMLParser
from zoneinfo import ZoneInfo
import base64, binascii, hmac, csv, io, json, os, re, sqlite3, secrets, urllib.request, urllib.parse, urllib.error, smtplib, imaplib, ssl, email, time, threading, datetime as dt
from email.message import EmailMessage
from email.utils import formataddr, make_msgid, parseaddr, formatdate
from email import policy
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from contextlib import contextmanager
ROOT=Path(__file__).resolve().parent
CLOUD=os.environ.get('LEADZ_CLOUD')=='1' or os.environ.get('RENDER')=='true'
OWNER=os.environ.get('LEADZ_OWNER_USER','owner')
PASSWORD=os.environ.get('LEADZ_OWNER_PASSWORD','')
DB=Path(os.environ.get('LEADZ_DB',str(ROOT/'leadz.sqlite3')))
PUBLIC_URL=os.environ.get('RENDER_EXTERNAL_URL','').rstrip('/')
def cloud_config():
 if not CLOUD:return
 if len(PASSWORD)<24 or ':' in OWNER:raise SystemExit('Set LEADZ_OWNER_PASSWORD to a unique password of at least 24 characters and a valid owner username.')
 if not os.environ.get('LEADZ_DB') or not DB.is_absolute() or not DB.parent.is_dir():raise SystemExit('Set LEADZ_DB to a database file in an existing persistent disk mount directory.')

TOKEN=secrets.token_urlsafe(32); LOCK=threading.RLock(); CREDS={}; HUNTER_KEY=os.environ.get('HUNTER_API_KEY',''); STOP=threading.Event()
UTC=dt.timezone.utc
DEFAULTS={'query':'','keyword':'','location':'','offer':'','website':'','sender':'','postal':'','smtp_host':'smtp.gmail.com','smtp_port':465,'imap_host':'imap.gmail.com','imap_port':993,'discovery_limit':5,'daily_limit':5,'weekly_limit':25,'hunter_limit':10,'days':'0,1,2,3,4','hour':9,'minute':0,'follow_days':7,'auto_discover':True,'auto_approve':True,'enabled':False,'confirm':False,'offset':0,'last_discover':'','last_run':'','mail_since':'','last_mail_sync':0,'last_tick':0,'paid_paging':False,'discover_filters':{},'last_discovery_count':0,'reply_parser_version':0,'website_prospecting':False,'website_message_setup':False,'website_review_required':True}
PRESETS=[('A1 Advertising & Designs',{'query':'Independent locksmiths, home service contractors and small trade businesses in the United States','keyword':'locksmith,landscap,plumb,paint,cleaning,handyman','location':'United States','offer':'We build professional small-business websites for $250 plus $50/year hosting, and offer a free website analysis. Would a short conversation about your website be useful?','website':'https://a1advertisingdesigns.com/'}),('Scott’s Lock & Key',{'query':'Property management companies in New Port Richey, Port Richey, Hudson, Holiday and Trinity, Florida, United States','keyword':'property management,rental management','location':'New Port Richey,Port Richey,Hudson,Holiday,Trinity','offer':'We provide local rekeying, lockouts and commercial door hardware repairs in West Pasco. Would you be open to adding us to your vendor list?','website':'https://newportricheylocksmith.com/'})]
def now(): return dt.datetime.now(UTC)
def stamp(): return now().isoformat()
def day(): return now().astimezone(ZoneInfo(os.environ.get('TZ','America/New_York'))).date().isoformat()
@contextmanager
def db():
 c=sqlite3.connect(DB,timeout=20);c.row_factory=sqlite3.Row
 try:
  yield c;c.commit()
 except: c.rollback();raise
 finally:c.close()
def init():
 global HUNTER_KEY
 with db() as c:
  c.executescript('''CREATE TABLE IF NOT EXISTS workspaces(id INTEGER PRIMARY KEY,name TEXT UNIQUE NOT NULL,config TEXT NOT NULL);CREATE TABLE IF NOT EXISTS leads(id INTEGER PRIMARY KEY,w INTEGER NOT NULL,company TEXT NOT NULL,domain TEXT NOT NULL,email TEXT DEFAULT '',verification TEXT DEFAULT 'unchecked',verified_at TEXT DEFAULT '',status TEXT DEFAULT 'candidate',evidence TEXT DEFAULT '',source TEXT DEFAULT '',description TEXT DEFAULT '',location TEXT DEFAULT '',public_contact INTEGER DEFAULT 0,sent_at TEXT DEFAULT '',followed_at TEXT DEFAULT '',message_id TEXT DEFAULT '',follow_id TEXT DEFAULT '',UNIQUE(w,domain));CREATE TABLE IF NOT EXISTS suppression(w INTEGER,email TEXT COLLATE NOCASE,reason TEXT,PRIMARY KEY(w,email));CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,w INTEGER,at TEXT,kind TEXT,note TEXT);CREATE TABLE IF NOT EXISTS deliveries(id INTEGER PRIMARY KEY,w INTEGER,lead INTEGER,stage TEXT,at TEXT,state TEXT,mid TEXT,UNIQUE(lead,stage));CREATE TABLE IF NOT EXISTS calls(day TEXT PRIMARY KEY,n INTEGER);CREATE TABLE IF NOT EXISTS seen_mail(w INTEGER,uid TEXT,PRIMARY KEY(w,uid));''')
  c.execute('CREATE TABLE IF NOT EXISTS owner_secrets(name TEXT PRIMARY KEY, secret BLOB NOT NULL)')
  if CLOUD and not os.environ.get('HUNTER_API_KEY'):
   record=c.execute("SELECT secret FROM owner_secrets WHERE name='hunter'").fetchone()
   if record:
    try:HUNTER_KEY=oauth.cipher().decrypt(record['secret']).decode()
    except Exception:HUNTER_KEY=''
  c.execute('CREATE TABLE IF NOT EXISTS oauth_mail(w INTEGER PRIMARY KEY,provider TEXT NOT NULL,account TEXT NOT NULL,secret BLOB NOT NULL)')
  for table,column in [('leads','created_at'),('suppression','created_at'),('leads','queue_note'),('leads','last_verify_attempt'),('leads','profile_attempt'),('leads','website_url'),('leads','site_issue'),('leads','inspected_at'),('leads','outcome'),('leads','intro_subject'),('leads','intro_body'),('leads','followup_subject'),('leads','followup_body'),('leads','intro_reviewed'),('leads','followup_reviewed'),('deliveries','subject'),('deliveries','body')]:
   if column not in [r['name'] for r in c.execute('PRAGMA table_info('+table+')')]:c.execute('ALTER TABLE '+table+" ADD COLUMN "+column+" TEXT NOT NULL DEFAULT ''")
  c.execute('CREATE TABLE IF NOT EXISTS unsubscribe_tokens(token TEXT PRIMARY KEY,w INTEGER NOT NULL,email TEXT NOT NULL,UNIQUE(w,email))')
  for name,cfg in PRESETS:c.execute('INSERT OR IGNORE INTO workspaces(name,config) VALUES(?,?)',(name,json.dumps({**DEFAULTS,**cfg})))
  # Crash-safe: uncertain SMTP transactions are never retried automatically.
  c.execute("UPDATE leads SET status='delivery uncertain' WHERE id IN(SELECT lead FROM deliveries WHERE state='reserved')")
  c.execute("UPDATE deliveries SET state='uncertain' WHERE state='reserved'")
  for r in c.execute('SELECT * FROM workspaces').fetchall():
   cfg=json.loads(r['config']);connected=c.execute('SELECT 1 FROM oauth_mail WHERE w=? AND account=?',(r['id'],cfg.get('sender',''))).fetchone();
   if cfg.get('reply_parser_version',0)<1:
    if connected:
     # Revisit recent mail previously marked seen by the plain-text-only parser.
     c.execute('DELETE FROM seen_mail WHERE w=?',(r['id'],));cfg['last_mail_sync']=max(0,int(time.time())-29*86400)
    cfg['reply_parser_version']=1
   if not connected:cfg['enabled']=False;cfg['confirm']=False
   if cfg.get('website_prospecting') and not cfg.get('website_message_setup'):
    cfg['enabled']=False;cfg['confirm']=False;cfg['website_message_setup']=True
   c.execute('UPDATE workspaces SET config=? WHERE id=?',(json.dumps(cfg),r['id']))
def ws(w):
 with db() as c:r=c.execute('SELECT * FROM workspaces WHERE id=?',(w,)).fetchone()
 if not r:raise ValueError('Unknown workspace')
 return r['name'],{**DEFAULTS,**json.loads(r['config'])}
def save(w,cfg):
 with db() as c:c.execute('UPDATE workspaces SET config=? WHERE id=?',(json.dumps(cfg),w))
def log(w,kind,note):
 with db() as c:c.execute('INSERT INTO events(w,at,kind,note) VALUES(?,?,?,?)',(w,stamp(),kind,str(note)[:400]))
def lead(w,i):
 with db() as c:r=c.execute('SELECT * FROM leads WHERE w=? AND id=?',(w,i)).fetchone()
 if not r:raise ValueError('Lead not found')
 return dict(r)
def rows(w):
 with db() as c:return [dict(r) for r in c.execute('SELECT * FROM leads WHERE w=? ORDER BY id DESC',(w,))]
def update(i,**fields):
 with db() as c:c.execute('UPDATE leads SET '+','.join(k+'=?' for k in fields)+' WHERE id=?',(*fields.values(),i))
def domain(s):
 d=(urllib.parse.urlsplit(s if '://' in s else 'https://'+s).hostname or '').lower().removeprefix('www.')
 if not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,63}',d):raise ValueError('Enter a public business domain')
 return d
def address(s):
 s=s.strip().lower()
 if not re.fullmatch(r'[^\s@<>]+@[^\s@<>]+\.[a-z]{2,}',s):raise ValueError('Invalid email address')
 return s
def add(w,company,d,**kw):
 d=domain(d)
 with db() as c:
  cur=c.execute('INSERT OR IGNORE INTO leads(w,company,domain,evidence,source,description,location,created_at) VALUES(?,?,?,?,?,?,?,?)',(w,(company or d)[:160],d,kw.get('evidence','')[:1200],kw.get('source','Manual')[:500],kw.get('description','')[:1800],kw.get('location','')[:300],stamp()));return cur.rowcount

def used():
 with db() as c:r=c.execute('SELECT n FROM calls WHERE day=?',(day(),)).fetchone();return r[0] if r else 0
def hunter(w,endpoint,params=None,body=None):
 if not HUNTER_KEY:raise ValueError('Enter Hunter API key in Connections')
 _,cfg=ws(w)
 with db() as c:
  c.execute('BEGIN IMMEDIATE');r=c.execute('SELECT n FROM calls WHERE day=?',(day(),)).fetchone()
  if (r[0] if r else 0)>=cfg['hunter_limit']:raise ValueError('Daily shared Hunter request cap reached')
  c.execute('INSERT INTO calls VALUES(?,1) ON CONFLICT(day) DO UPDATE SET n=n+1',(day(),))
 q=urllib.parse.urlencode({**(params or {}),'api_key':HUNTER_KEY});req=urllib.request.Request('https://api.hunter.io/v2/'+endpoint+'?'+q,data=json.dumps(body).encode() if body is not None else None,headers={'Content-Type':'application/json','Accept':'application/json'})
 try:
  with urllib.request.urlopen(req,timeout=30) as r:
   if r.status==202:return {'data':{'status':'pending'}}
   return json.load(r)
 except urllib.error.HTTPError as e:raise ValueError(f'Hunter HTTP {e.code}. Check plan/access/allowance.') from None
 except Exception:raise ValueError('Hunter connection failed') from None

def location_string(x):
 if isinstance(x,dict):return ', '.join(str(v) for v in x.values() if isinstance(v,str))
 if isinstance(x,list):return ', '.join(location_string(v) for v in x)
 return str(x or '')
def discover(w):
 _,cfg=ws(w)
 if not cfg['query'].strip():raise ValueError('Define target businesses first')
 remaining=cfg['discovery_limit']-discovery_counts(w)[0]
 if remaining<=0:log(w,'discovery','Daily new-prospect cap reached');return 0
 # Free-plan search widens the first page to skip previously discovered companies locally.
 known=sum(1 for r in rows(w) if r['source'].startswith('Hunter Discover:'))
 body={'query':cfg['query'],'limit':min(100,remaining+(0 if cfg['paid_paging'] or cfg['offset'] else known))}
 if cfg['paid_paging'] and cfg['discover_filters']:body={**cfg['discover_filters'],'limit':min(100,remaining)}
 if cfg['offset']:body['offset']=cfg['offset']
 response=hunter(w,'discover',body=body);data=response.get('data',[])
 if not isinstance(data,list):raise ValueError('Unexpected Hunter Discover response')
 n=0;examined=0
 for x in data:
  if n>=remaining:break
  examined+=1
  if not isinstance(x,dict) or not x.get('domain'):continue
  desc=str(x.get('description') or x.get('industry') or '')
  loc=location_string(x.get('headquarters') or x.get('headquarters_location') or x.get('location') or {'city':x.get('city'),'state':x.get('state'),'country':x.get('country')})
  try:n+=add(w,str(x.get('organization') or x.get('company') or x.get('name') or x['domain']),x['domain'],description=desc,location=loc,source='Hunter Discover: '+x['domain'])
  except ValueError:continue
 if cfg['paid_paging'] and data:
  meta=response.get('meta') or {};filters=meta.get('filters')
  if isinstance(filters,dict) and filters:cfg['discover_filters']=filters
  cfg['offset']=min(10000,cfg['offset']+examined);save(w,cfg)
 log(w,'discovery',f'{n} new unique companies; {len(data)} returned.'+(' Repeated results: enable paid-plan pagination only if your Hunter plan supports it, or refine the search.' if not n else ''));return n

def a1_workspace(name):
 return name.casefold().strip()=='a1 advertising & designs'
def public_web_url(value):
 value=str(value).strip()
 u=urllib.parse.urlsplit(value)
 if u.scheme not in ('http','https') or not u.hostname or u.username or u.password or len(value)>500:raise ValueError('A public HTTP(S) source URL is required')
 domain(u.hostname)
 return value
def website_qualified(r):
 try:
  age=(now().date()-dt.date.fromisoformat(r.get('inspected_at',''))).days
  return bool(r.get('site_issue','').strip() and r.get('website_url','').strip() and r.get('source','').startswith(('https://','http://')) and 0<=age<=30)
 except (ValueError,TypeError):return False
def follow_due(r,cfg):
 if not r['sent_at']:return False
 sent=dt.datetime.fromisoformat(r['sent_at'])
 if not cfg.get('website_prospecting'):return now()-sent>=dt.timedelta(days=cfg['follow_days'])
 tz=ZoneInfo(os.environ.get('TZ','America/New_York'))
 due=sent.astimezone(tz).date();remaining=5
 while remaining:
  due+=dt.timedelta(days=1)
  if due.weekday()<5:remaining-=1
 return now().astimezone(tz).date()>=due
DRAFT_FIELDS=('intro_subject','intro_body','followup_subject','followup_body')
def validated_draft(p,site,stage,required=False):
 subject=str(p.get(stage+'_subject','')).strip()
 body=str(p.get(stage+'_body','')).strip()
 if not subject and not body and not required:return ('','')
 if not subject or len(subject)>160 or any(ord(c)<32 for c in subject):raise ValueError('Enter a plain subject (up to 160 characters)')
 if len(body)<50 or len(body)>3000 or site not in body:raise ValueError('Write a personalized message (50–3000 characters) including the exact website page URL.')
 if re.search(r'hope (?:you|this)|website caught my eye|\{(?:company|site_issue|website_url)\}',body,re.I):raise ValueError('Avoid generic greetings and unresolved template placeholders.')
 return subject,body
def website_draft_ready(r,follow=False):
 try:
  validated_draft(r,r.get('website_url',''),'followup' if follow else 'intro',True)
  return True
 except ValueError:return False
def import_website_prospects(w,items):
 if not isinstance(items,list) or not 1<=len(items)<=25:raise ValueError('Import one to 25 prospect records')
 prepared=[]
 for x in items:
  if not isinstance(x,dict):raise ValueError('Every prospect must be an object')
  d=domain(str(x.get('domain','')));company=str(x.get('company','')).strip()[:160];site=public_web_url(x.get('website_url',''));source=public_web_url(x.get('source',''));issue=str(x.get('site_issue','')).strip()[:1200];inspected=str(x.get('inspected_at',''))
  if not company or len(issue)<15 or not website_qualified({'site_issue':issue,'website_url':site,'source':source,'inspected_at':inspected}):raise ValueError('Each record needs a company, actual website issue, public evidence URL and inspection date within 30 days')
  em=address(str(x['email'])) if x.get('email') else ''
  if em and x.get('public_contact') is not True:raise ValueError('Confirm that any imported email is publicly listed')
  if em:public_web_url(x.get('contact_source',''))
  draft=validated_draft(x,site,'intro')+validated_draft(x,site,'followup')
  prepared.append((company,d,site,source,issue,inspected,em,str(x.get('contact_source',''))[:500],str(x.get('location',''))[:300],draft))
 added=skipped=updated_drafts=0
 with db() as c:
  for company,d,site,source,issue,inspected,em,contact,loc,draft in prepared:
   existing=c.execute('SELECT * FROM leads WHERE w=? AND domain=?',(w,d)).fetchone()
   if existing:
    # Never replace reviewed, edited or previously sent content, or revive blocked leads.
    if existing['website_url']==site and existing['site_issue']==issue and existing['status'] in ('candidate','approved','sent'):
     updates={}
     for stage,sub,body in (('intro',*draft[:2]),('followup',*draft[2:])):
      if sub and not existing[stage+'_subject'] and not existing[stage+'_body'] and not existing[stage+'_reviewed'] and not existing['sent_at' if stage=='intro' else 'followed_at']:
       updates[stage+'_subject']=sub;updates[stage+'_body']=body
     if updates:
      c.execute('UPDATE leads SET '+','.join(k+'=?' for k in updates)+' WHERE id=?',(*updates.values(),existing['id']))
      updated_drafts+=1
    skipped+=1;continue
   blocked=em and c.execute('SELECT 1 FROM suppression WHERE w=? AND email=?',(w,em)).fetchone()
   if blocked:skipped+=1;continue
   c.execute("""INSERT INTO leads(w,company,domain,email,evidence,source,location,public_contact,created_at,website_url,site_issue,inspected_at,queue_note,intro_subject,intro_body,followup_subject,followup_body)
    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",(w,company,d,em,issue,source+(' | contact: '+contact if contact else ''),loc,int(bool(em)),stamp(),site,issue,inspected,'Website evidence imported; verify email before approval',*draft))
   added+=1
 log(w,'website prospect import',str(added)+' added; '+str(skipped)+' duplicates or blocked skipped')
 return {'added':added,'skipped':skipped,'updated_drafts':updated_drafts}

def suppressed(w,e):
 with db() as c:return bool(c.execute('SELECT 1 FROM suppression WHERE w=? AND email=?',(w,e)).fetchone())
def suppress(w,e,reason):
 e=address(e)
 with db() as c:
  c.execute('INSERT OR IGNORE INTO suppression(w,email,reason,created_at) VALUES(?,?,?,?)',(w,e,reason,stamp()));c.execute("UPDATE leads SET status=? WHERE w=? AND lower(email)=?",('bounced' if reason=='bounce' else 'opted out',w,e))
 log(w,'suppression',e+' — '+reason)
def lookup(w,r):
 if r['status']!='candidate' or r['email']:return
 data=hunter(w,'domain-search',{'domain':r['domain'],'type':'generic','provenance':'found','limit':5}).get('data') or {}
 desc=' | '.join(str(x) for x in (r['description'],data.get('industry'),data.get('description')) if x);loc=' | '.join(x for x in (r['location'],location_string({k:data.get(k) for k in ('city','state','country')})) if x);update(r['id'],description=desc[:1800],location=loc[:300])
 for item in data.get('emails',[]):
  if item.get('type')!='generic' or not item.get('sources') or item.get('provenance')=='inferred':continue
  try:e=address(item['value'])
  except (KeyError,ValueError):continue
  if e.split('@')[1]!=r['domain']:continue
  src=next((s.get('uri','') for s in item['sources'] if s.get('uri') and s.get('still_on_page') is not False),'')
  if not src:continue
  update(r['id'],email=e,public_contact=1,source=(r['source']+' | '+src)[:500],status='opted out' if suppressed(w,e) else 'candidate',queue_note='Waiting for email verification');return
 log(w,'lookup','No publicly sourced generic contact: '+r['domain']);update(r['id'],status='no contact',queue_note='No publicly sourced generic email found')
def verify(w,r):
 if not r['email'] or r['status']!='candidate':raise ValueError('Only active candidates with email can be verified')
 data=hunter(w,'email-verifier',{'email':r['email']}).get('data') or {};s=data.get('status','unknown')
 if any(data.get(k) for k in ('accept_all','disposable','block')):s='risky'
 update(r['id'],verification=s,verified_at=stamp() if s=='valid' else '',last_verify_attempt=stamp(),queue_note='Verification pending; automatically retries' if s=='pending' else ('Verified; checking business fit' if s=='valid' else 'Not confirmed deliverable: '+str(s)))
def eligible(r):
 try:return r['verification']=='valid' and r['public_contact'] and bool(r['evidence'].strip()) and bool(r['email']) and (now()-dt.datetime.fromisoformat(r['verified_at'])).days<30
 except (ValueError,TypeError):return False

def enrich(w,r):
 data=hunter(w,'companies/find',{'domain':r['domain']}).get('data') or {}
 desc=' | '.join(str(x) for x in (data.get('description'),location_string(data.get('category')),location_string(data.get('tags'))) if x)
 loc=location_string(data.get('location') or data.get('geo'))
 update(r['id'],description=(desc or r['description'])[:1800],location=(loc or r['location'])[:300],profile_attempt=stamp())
 return lead(w,r['id'])

def autoqualify(w,r,cfg):
 # No invented site audit. Match provider-reported category and geography, or use manually documented evidence.
 if r['evidence'].strip():return True
 words=[x.strip().casefold() for x in cfg['keyword'].split(',') if x.strip()];places=[x.strip().casefold() for x in cfg['location'].split(',') if x.strip()]
 desc=r['description'].casefold();loc=r['location'].casefold()
 if 'united states' in places and re.search(r'\b(us|usa)\b',loc):loc+=' united states'
 if words and places and any(x in desc for x in words) and any(x in loc for x in places):
  update(r['id'],evidence='Hunter business profile matches the configured industry and location. No website defects have been established.');return True
 return False

def mail_connected(w,cfg):
 connection=oauth.info(db,w)
 return bool(connection and connection['account']==cfg['sender'].lower() and oauth.configured(connection['provider'])) or (not CLOUD and bool(CREDS.get(w)))

def mail_ready(w,cfg):
 if not mail_connected(w,cfg):raise ValueError('Connect the sending mailbox first')
 address(cfg['sender'])
 if not cfg['postal'].strip() or (not cfg.get('website_prospecting') and not cfg['offer'].strip()):raise ValueError('Business postal address and offer are required')
 if not cfg['confirm']:raise ValueError('Enable sending permission and confirm policy first')

def ssl_context():return ssl.create_default_context()
def connect_imap(w,cfg):
 m=imaplib.IMAP4_SSL(cfg['imap_host'],int(cfg['imap_port']),ssl_context=ssl_context(),timeout=25);m.login(cfg['sender'],CREDS[w]);return m
def smtp_connect(w,cfg):
 if int(cfg['smtp_port'])==465:s=smtplib.SMTP_SSL(cfg['smtp_host'],465,context=ssl_context(),timeout=25)
 elif int(cfg['smtp_port'])==587:
  s=smtplib.SMTP(cfg['smtp_host'],587,timeout=25);s.ehlo();s.starttls(context=ssl_context());s.ehlo()
 else:raise ValueError('SMTP port must be 465 or 587')
 s.login(cfg['sender'],CREDS[w]);return s

def unsubscribe_url(w,e):
 url=oauth.public_url()
 if not url.startswith('https://'):return ''
 e=address(e)
 with db() as c:
  c.execute('INSERT OR IGNORE INTO unsubscribe_tokens(token,w,email) VALUES(?,?,?)',(secrets.token_urlsafe(32),w,e))
  token=c.execute('SELECT token FROM unsubscribe_tokens WHERE w=? AND email=?',(w,e)).fetchone()[0]
 return url+'/unsubscribe/'+token

def unsubscribe_record(token):
 if not re.fullmatch(r'[A-Za-z0-9_-]{43}',token):return None
 with db() as c:return c.execute('SELECT w,email FROM unsubscribe_tokens WHERE token=?',(token,)).fetchone()

def message_text(name,cfg,r,follow=False,unsubscribe=''):
 greeting=f"Hello {r['company']} team,"
 intro=(f"I'm following up on my recent introduction from {name}." if follow else f"I'm reaching out from {name} to introduce our services to your business.")
 if cfg.get('website_prospecting'):
  _,body=validated_draft(r,r['website_url'],'followup' if follow else 'intro',True)
  return body+"\n\nScott Riggs\nA1 Advertising & Designs\nhttps://a1advertisingdesigns.com/\n\nCommercial introduction | "+cfg['postal'].strip()+"\nTo stop receiving these emails, reply with a removal request or use the unsubscribe link below."+("\nUnsubscribe: "+unsubscribe if unsubscribe else "")
 link=cfg['website'].strip();link=link+('&' if '?' in link else '?')+urllib.parse.urlencode({'utm_source':'leadz','utm_medium':'email','utm_campaign':str(r['w'])}) if link else ''
 return f"{greeting}\n\n{intro}\n\n{cfg['offer'].strip()}\n{link}\n\n{name}\nCommercial introduction | {cfg['postal'].strip()}\nTo stop receiving these emails, reply with a removal request or use the unsubscribe link below."+("\nUnsubscribe: "+unsubscribe if unsubscribe else "")

class ReplyHTML(HTMLParser):
 def __init__(self):super().__init__(convert_charrefs=True);self.parts=[];self.quoted=False;self.hidden=0
 def handle_starttag(self,tag,attrs):
  attrs=dict(attrs);classes=(attrs.get('class') or '').lower().split();ident=(attrs.get('id') or '').lower()
  if tag=='blockquote' or any(x in classes for x in ('gmail_quote','yahoo_quoted','protonmail_quote','moz-cite-prefix')) or ident in ('divrplyfwdmsg','replyforwardmsg','appendonsend'):self.quoted=True
  if tag in ('script','style','head'):self.hidden+=1
  if tag in ('br','div','p','li','tr') and not self.quoted:self.parts.append('\n')
 def handle_endtag(self,tag):
  if tag in ('script','style','head'):self.hidden=max(0,self.hidden-1)
  if tag in ('div','p','li','tr') and not self.quoted:self.parts.append('\n')
 def handle_data(self,data):
  if not self.quoted and not self.hidden:self.parts.append(data)

def fresh_reply(body):
 return re.split(r'(?im)^\s*(?:On .+ wrote:|>+|-----Original Message-----|From:|_{5,})',body,maxsplit=1)[0]

OPT_OUT=re.compile(r"\b(?:unsubscribe|remove (?:me|us|my email|our email|this address)|take (?:me|us) off|stop (?:emailing|sending|contacting)|opt[ -]?out|do not (?:contact|email|send)|don['’]t (?:contact|email|send)|no more emails|not interested|not contact (?:me|us) again)\b",re.I)

def process_incoming(w,msg):
 sender=parseaddr(str(msg.get('From','')))[1].lower();refs=str(msg.get('In-Reply-To',''))+' '+str(msg.get('References',''))
 parts=[];new=[];html_parts=[]
 for p in msg.walk():
  if p.get_content_disposition()=='attachment':continue
  if p.get_content_type() in ('text/plain','message/delivery-status'):
   try:body=str(p.get_content())
   except Exception:body=str(p)
   parts.append(body)
   if p.get_content_type()=='text/plain':new.append(fresh_reply(body))
  elif p.get_content_type()=='text/html':
   try:
    parser=ReplyHTML();parser.feed(str(p.get_content()));html_parts.append(fresh_reply(''.join(parser.parts)))
   except Exception:pass
 body='\n'.join(parts+html_parts);sub=str(msg.get('Subject',''));bounce=msg.get_content_type()=='multipart/report' or 'mailer-daemon' in sender or 'postmaster' in sender
 top='\n'.join(new+html_parts)
 for r in rows(w):
  if not r['email']:continue
  match=sender==r['email'] or any(x and x in refs for x in (r['message_id'],r['follow_id']))
  if bounce and (r['email'] in body.lower() or r['email'] in sub.lower()):suppress(w,r['email'],'bounce');continue
  if match and OPT_OUT.search(top+' '+sub):suppress(w,r['email'],'opt-out');continue
  if match and r['status'] in ('sent','followed up','delivery uncertain'):
   update(r['id'],status='replied');log(w,'reply',r['company']+' — review in mailbox')

def sync(w,cfg):
 if oauth.info(db,w):
  if not mail_connected(w,cfg):raise ValueError('Reconnect your mailbox first')
  started=int(time.time());since=max(0,int(cfg.get('last_mail_sync') or (dt.datetime.fromisoformat(cfg['mail_since']).timestamp() if cfg['mail_since'] else started-86400))-86400)
  def seen(key):
   with db() as c:return bool(c.execute('SELECT 1 FROM seen_mail WHERE w=? AND uid=?',(w,key)).fetchone())
  for key,raw in oauth.incoming(db,w,cfg['sender'],since,seen):
   msg=email.message_from_bytes(raw,policy=policy.default)
   if parseaddr(str(msg.get('From','')))[1].lower()!=cfg['sender'].lower():process_incoming(w,msg)
   with db() as c:c.execute('INSERT OR IGNORE INTO seen_mail VALUES(?,?)',(w,key))
  cfg['last_mail_sync']=started;save(w,cfg);log(w,'mail sync','Mailbox checked through authorized email API');return
 if CLOUD or not CREDS.get(w):raise ValueError('No mailbox connection')
 # Search recent messages from before campaign start on every sync; UID dedup. Never mark messages read.
 since=dt.date.fromisoformat(cfg['mail_since'] or day());since=min(since,dt.date.today())
 m=connect_imap(w,cfg)
 try:
  typ,_=m.select('INBOX',readonly=True)
  if typ!='OK':raise ValueError('Cannot read inbox')
  typ,data=m.uid('search',None,'SINCE',since.strftime('%d-%b-%Y'))
  if typ!='OK':raise ValueError('Inbox search failed')
  ids=data[0].split() if data and data[0] else []
  for uid in ids:
   key=uid.decode()
   with db() as c:seen=c.execute('SELECT 1 FROM seen_mail WHERE w=? AND uid=?',(w,key)).fetchone()
   if seen:continue
   typ,raw=m.uid('fetch',uid,'(BODY.PEEK[])')
   if typ!='OK':raise ValueError('Inbox fetch failed; sending paused')
   payload=next((p[1] for p in raw if isinstance(p,tuple) and isinstance(p[1],bytes)),None)
   if payload is None:raise ValueError('Missing message; sending paused')
   process_incoming(w,email.message_from_bytes(payload,policy=policy.default))
   with db() as c:c.execute('INSERT OR IGNORE INTO seen_mail VALUES(?,?)',(w,key))
 finally:
  try:m.logout()
  except Exception:pass
 log(w,'mail sync','Inbox checked for replies, opt-outs and bounces')

def period_starts():
 try:tz=ZoneInfo(os.environ.get('TZ','America/New_York'))
 except Exception:tz=dt.datetime.now().astimezone().tzinfo
 today=now().astimezone(tz).date();week=today-dt.timedelta(days=today.weekday())
 return tuple(dt.datetime.combine(d,dt.time.min,tzinfo=tz).astimezone(UTC).isoformat() for d in (today,week))
def counts(w):
 with db() as c:return tuple(c.execute('SELECT count(*) FROM deliveries WHERE w=? AND at>=?',(w,start)).fetchone()[0] for start in period_starts())
def discovery_counts(w):
 with db() as c:return tuple(c.execute('SELECT count(*) FROM leads WHERE w=? AND created_at>=? AND source LIKE ?', (w,start,'Hunter Discover:%')).fetchone()[0] for start in period_starts())
def next_run(cfg):
 if not cfg['enabled']:return None
 local=dt.datetime.now().astimezone()
 for n in range(8):
  d=local.date()+dt.timedelta(days=n)
  if str(d.weekday()) not in cfg['days'].split(','):continue
  scheduled=dt.datetime.combine(d,dt.time(cfg['hour'],cfg['minute'])).astimezone()
  if n==0 and local>=scheduled:return max(local,dt.datetime.fromtimestamp(cfg['last_tick']+300,tz=local.tzinfo)).isoformat()
  return max(local,scheduled).isoformat()
 return None

def send_one(w,r,follow=False):
 name,cfg=ws(w);mail_ready(w,cfg);r=lead(w,r['id'])
 if not cfg['enabled']:raise ValueError('Sending is paused')
 if suppressed(w,r['email']) or not eligible(r) or r['status']!=('sent' if follow else 'approved'):raise ValueError('Lead not eligible for sending')
 if cfg.get('website_prospecting') and not website_qualified(r):raise ValueError('Current documented website issue is required for A1 prospecting')
 if cfg.get('website_prospecting') and cfg.get('website_review_required',True) and not r['followup_reviewed' if follow else 'intro_reviewed']:raise ValueError('Review and approve the personalized message before sending')
 if cfg.get('website_prospecting') and now().astimezone(ZoneInfo(os.environ.get('TZ','America/New_York'))).weekday()>=5:raise ValueError('A1 outreach runs on weekdays only')
 if follow and not follow_due(r,cfg):raise ValueError('Follow-up not due')
 n,k=counts(w)
 if n>=cfg['daily_limit'] or k>=cfg['weekly_limit']:raise ValueError('Sending cap reached')
 with db() as c:
  if c.execute('SELECT 1 FROM deliveries d JOIN leads l ON d.lead=l.id WHERE d.w=? AND lower(l.email)=? AND d.lead<>?',(w,r['email'].lower(),r['id'])).fetchone():raise ValueError('Email already used for another prospect; no duplicate sent')
 stage='followup' if follow else 'initial';mid=make_msgid(domain=cfg['sender'].split('@')[1]);msg=EmailMessage();msg['From']=formataddr((name,cfg['sender']));msg['To']=r['email'];msg['Subject']='Following up — '+name if follow else 'Business introduction — '+name;msg['Date']=formatdate(localtime=True);msg['Message-ID']=mid;unsub=unsubscribe_url(w,r['email']);
 if (CLOUD or cfg.get('website_prospecting')) and not unsub:raise ValueError('Set the HTTPS public URL before sending: a working unsubscribe link is required')
 msg['List-Unsubscribe']='<mailto:'+cfg['sender']+'?subject=unsubscribe>'+(', <'+unsub+'>' if unsub else '')
 if unsub and cfg.get('website_prospecting'):msg['List-Unsubscribe-Post']='List-Unsubscribe=One-Click'
 if cfg.get('website_prospecting'):
  subject,_=validated_draft(r,r['website_url'],'followup' if follow else 'intro',True);msg.replace_header('Subject',subject)
 if follow:msg['In-Reply-To']=r['message_id'];msg['References']=r['message_id']
 msg.set_content(message_text(name,cfg,r,follow,unsub))
 # Reserve durably before contacting SMTP. On uncertainty do not retry automatically.
 with db() as c:
  try:c.execute('INSERT INTO deliveries(w,lead,stage,at,state,mid,subject,body) VALUES(?,?,?,?,?,?,?,?)',(w,r['id'],stage,stamp(),'reserved',mid,str(msg['Subject']) if cfg.get('website_prospecting') else '',msg.get_content() if cfg.get('website_prospecting') else ''))
  except sqlite3.IntegrityError:raise ValueError('This delivery already has a record; no duplicate sent')
 try:
  if oauth.info(db,w):oauth.send(db,w,cfg['sender'],msg)
  else:
   with smtp_connect(w,cfg) as smtp:
    refused=smtp.send_message(msg)
    if refused:raise ValueError('SMTP refused recipient')
 except Exception:
  with db() as c:c.execute('UPDATE deliveries SET state=? WHERE lead=? AND stage=?',('uncertain',r['id'],stage))
  update(r['id'],status='delivery uncertain');log(w,'delivery uncertain',r['company']+' — inspect mailbox before taking any action');raise ValueError('Mail delivery uncertain; not retried automatically') from None
 with db() as c:
  c.execute('UPDATE deliveries SET state=? WHERE lead=? AND stage=?',('accepted',r['id'],stage))
  if follow:c.execute("UPDATE leads SET status='followed up',followed_at=?,follow_id=? WHERE id=?",(stamp(),mid,r['id']))
  else:c.execute("UPDATE leads SET status='sent',sent_at=?,message_id=? WHERE id=?",(stamp(),mid,r['id']))
 log(w,'Provider accepted',r['company']+' — '+stage)

def cycle(w,discover_now=True):
 _,cfg=ws(w)
 if not cfg['enabled']:raise ValueError('Campaign is paused')
 mail_ready(w,cfg)
 # Never send without a successful inbox sync; verification can still run if inbox temporarily fails.
 inbox_ok=True
 try:sync(w,cfg)
 except Exception:
  inbox_ok=False
  log(w,'mail blocked','Inbox sync failed. Reconnect mailbox if necessary; sending held.')
 _,cfg=ws(w)
 if not cfg.get('website_prospecting') and cfg['auto_discover'] and discover_now and (cfg['last_discover']!=day() or cfg['last_discovery_count']<cfg['discovery_limit']) and HUNTER_KEY and used()<cfg['hunter_limit']:
  cfg['last_discover']=day();cfg['last_discovery_count']=cfg['discovery_limit'];save(w,cfg)
  try:discover(w)
  except ValueError as e:log(w,'discovery warning',e)
 _,cfg=ws(w)
 if cfg['auto_discover'] and not HUNTER_KEY:log(w,'Hunter blocked','Connect Hunter to resume automatic discovery and verification.')
 if cfg['auto_discover'] and HUNTER_KEY:
  for r in rows(w)[::-1]:
   if r['status']!='candidate':continue
   if cfg.get('website_prospecting') and not website_qualified(r):continue
   try:
    if not r['email'] and used()<cfg['hunter_limit']:lookup(w,r);r=lead(w,r['id'])
    if r['status']!='candidate':continue
    if not r['email']:update(r['id'],queue_note='Waiting for Hunter request allowance');continue
    if r['verification'] in ('unchecked','pending'):
     if r['verification']=='pending' and r['last_verify_attempt'] and now()-dt.datetime.fromisoformat(r['last_verify_attempt'])<dt.timedelta(minutes=5):continue
     if used()>=cfg['hunter_limit']:update(r['id'],queue_note='Waiting for Hunter request allowance');continue
     verify(w,r);r=lead(w,r['id'])
    if r['verification']!='valid':continue
    if cfg['auto_approve']:
     if not autoqualify(w,r,cfg) and not r['profile_attempt']:
      if used()>=cfg['hunter_limit']:update(r['id'],queue_note='Verified; waiting for company profile request allowance');continue
      try:r=enrich(w,r)
      except ValueError as e:
       if 'HTTP 404' in str(e):update(r['id'],profile_attempt=stamp(),queue_note='Company profile unavailable; needs review');continue
       raise
     if autoqualify(w,r,cfg) and eligible(lead(w,r['id'])):
      update(r['id'],status='approved',queue_note='Qualified and verified; queued for automatic outreach')
     else:update(r['id'],queue_note='Verified; business fit not confirmed — review only')
    else:update(r['id'],queue_note='Verified; automatic approval is off')
   except ValueError as e:log(w,'qualification warning',e);update(r['id'],queue_note=str(e)[:250]);break
 if not inbox_ok:raise ValueError('Inbox check failed; no email sent')
 for r in rows(w)[::-1]:
  if counts(w)[0]>=cfg['daily_limit'] or counts(w)[1]>=cfg['weekly_limit']:break
  follow=r['status']=='sent' and follow_due(r,cfg)
  if r['status']=='approved' or follow:
   if not eligible(r) or (cfg.get('website_prospecting') and not website_qualified(r)):continue
   if cfg.get('website_prospecting') and cfg.get('website_review_required',True) and not r['followup_reviewed' if follow else 'intro_reviewed']:
    update(r['id'],queue_note='Personalized message awaiting your review');continue
   if cfg.get('website_prospecting') and not website_draft_ready(r,bool(follow)):
    update(r['id'],queue_note='Personalized '+('follow-up' if follow else 'introduction')+' missing; no email sent');continue
   try:
    if follow:sync(w,cfg)
    send_one(w,r,bool(follow));update(r['id'],queue_note='')
   except ValueError as e:log(w,'send warning',e);break
 _,cfg=ws(w);cfg['last_run']=stamp();save(w,cfg);log(w,'cycle','Campaign run complete')

def scheduler_tick(w,local=None,epoch=None):
 _,cfg=ws(w);local=local or dt.datetime.now();epoch=time.time() if epoch is None else epoch
 if not cfg['enabled'] or epoch-cfg['last_tick']<300:return False
 cfg['last_tick']=epoch;save(w,cfg)
 scheduled=local.replace(hour=cfg['hour'],minute=cfg['minute'],second=0,microsecond=0)
 try:
  if str(local.weekday()) in cfg['days'].split(',') and local>=scheduled:cycle(w)
  else:sync(w,cfg) # replies even outside the outreach window
 except Exception as e:log(w,'cycle blocked',str(e) if isinstance(e,ValueError) else 'Provider or network error; no further sends this run')
 return True

def scheduler():
 while not STOP.wait(15):
  with LOCK:
   with db() as c:ids=[r[0] for r in c.execute('SELECT id FROM workspaces')]
   for w in ids:
    try:scheduler_tick(w)
    except Exception:log(w,'scheduler error','Unexpected error; next background check will retry safely.')

def stored_hunter():
 with db() as c:return bool(c.execute("SELECT 1 FROM owner_secrets WHERE name='hunter'").fetchone())

def state(w):
 name,cfg=ws(w)
 with db() as c:
  events=[dict(r) for r in c.execute('SELECT * FROM events WHERE w=? ORDER BY id DESC LIMIT 40',(w,))];spaces=[dict(r) for r in c.execute('SELECT id,name FROM workspaces ORDER BY id')];delivery=[dict(r) for r in c.execute('SELECT * FROM deliveries WHERE w=? ORDER BY id DESC LIMIT 100',(w,))]
  blocked=[dict(r) for r in c.execute('SELECT email,reason,created_at FROM suppression WHERE w=? ORDER BY created_at DESC,email',(w,))]
  accepted=c.execute("SELECT count(*) FROM deliveries WHERE w=? AND state='accepted'",(w,)).fetchone()[0]
  sent_periods=[c.execute("SELECT count(*) FROM deliveries WHERE w=? AND state='accepted' AND at>=?",(w,start)).fetchone()[0] for start in period_starts()]
  uncertain=c.execute("SELECT count(*) FROM deliveries WHERE w=? AND state='uncertain'",(w,)).fetchone()[0]
 return {'website_followups_due':sum(1 for r in rows(w) if cfg.get('website_prospecting') and r['status']=='sent' and website_qualified(r) and eligible(r) and follow_due(r,cfg) and not suppressed(w,r['email'])),'blocked':blocked,'accepted':accepted,'sent_periods':sent_periods,'uncertain':uncertain,'discovered':discovery_counts(w),'next_run':next_run(cfg),'hunter_persistent':bool(os.environ.get('HUNTER_API_KEY')) or (CLOUD and bool(HUNTER_KEY) and stored_hunter()),'name':name,'config':cfg,'rows':rows(w),'events':events,'workspaces':spaces,'hunter':bool(HUNTER_KEY),'mail':mail_connected(w,cfg),'mail_account':oauth.info(db,w),'providers':{p:oauth.configured(p) for p in oauth.PROVIDERS},'used':used(),'counts':counts(w),'deliveries':delivery}

def action(w,a,p):
 global HUNTER_KEY
 name,cfg=ws(w)
 if a=='state':return state(w)
 if a=='website_mode':
  if not a1_workspace(name):raise ValueError('Website prospecting is available only in the A1 workspace')
  if p.get('confirm') is not True:raise ValueError('Confirm the campaign mode change')
  cfg.update(website_prospecting=True,website_message_setup=True,enabled=False,confirm=False,daily_limit=5,weekly_limit=25,days='0,1,2,3,4',auto_discover=True,auto_approve=True)
  save(w,cfg);log(w,'campaign','A1 website prospecting mode enabled; sending remains paused');return {'ok':True}
 if a=='website_import':
  if not a1_workspace(name) or not cfg.get('website_prospecting'):raise ValueError('Select A1 website prospecting mode first')
  return import_website_prospects(w,p.get('prospects'))
 if a=='website_review_setting':
  if not a1_workspace(name) or not cfg.get('website_prospecting'):raise ValueError('Select A1 website prospecting mode first')
  if cfg['enabled']:raise ValueError('Pause sending before changing review mode')
  cfg['website_review_required']=p.get('required') is not False;save(w,cfg);return {'ok':True}
 if a=='website_draft':
  if not a1_workspace(name) or not cfg.get('website_prospecting'):raise ValueError('Select A1 website prospecting mode first')
  r=lead(w,int(p['id']))
  if not website_qualified(r) or r['status'] not in ('candidate','approved','sent'):raise ValueError('Only current, eligible website prospects can be edited')
  stage='followup' if p.get('stage')=='followup' else 'intro'
  if stage=='intro' and r['sent_at']:raise ValueError('Introduction already sent; edit only the follow-up')
  subject,body=validated_draft(p,r['website_url'],stage,True)
  update(r['id'],**{stage+'_subject':subject,stage+'_body':body,stage+'_reviewed':stamp() if p.get('approve') is True else ''})
  return {'ok':True}
 if a=='outcome':
  if not a1_workspace(name):raise ValueError('Outcomes are available only in A1')
  r=lead(w,int(p['id']));value=p.get('outcome','')
  if value not in ('','interested','quoted','won','lost'):raise ValueError('Unknown outcome')
  if value and r['status']!='replied':raise ValueError('Record outcomes only after a reply')
  update(r['id'],outcome=value);return {'ok':True}
 if a=='new':
  n=p['name'].strip()[:100]
  if not n:raise ValueError('Business name required')
  with db() as c:c.execute('INSERT INTO workspaces(name,config) VALUES(?,?)',(n,json.dumps(DEFAULTS)))
 elif a=='settings':
  active=cfg['enabled'];old_config=cfg.copy()
  old=tuple(cfg[k] for k in ('sender','smtp_host','smtp_port','imap_host','imap_port'));new=p['config']
  for k in ('query','keyword','location','offer','website','sender','postal','smtp_host','imap_host','days'):
   if k in new:cfg[k]=str(new[k]).strip()[:2000]
  for k,lo,hi in [('discovery_limit',1,100),('daily_limit',1,20),('weekly_limit',1,100),('hunter_limit',1,100),('hour',0,23),('minute',0,59),('follow_days',3,30),('smtp_port',465,587),('imap_port',993,993),('offset',0,10000)]:
   if k in new:
    v=int(new[k]);
    if not lo<=v<=hi:raise ValueError(f'{k} must be between {lo} and {hi}')
    cfg[k]=v
  if cfg.get('website_prospecting'):
   if cfg['daily_limit']>5 or cfg['weekly_limit']>25 or cfg['days']!='0,1,2,3,4':raise ValueError('A1 website outreach allows up to 5 daily, 25 weekly, Monday–Friday')
  if cfg['smtp_port'] not in (465,587):raise ValueError('Use SMTP 465 or 587')
  for k in ('auto_discover','auto_approve','paid_paging'):
   if k in new:cfg[k]=new[k] is True
  if active:
   allowed={'discovery_limit','daily_limit','weekly_limit','hunter_limit'}
   if any(cfg[k]!=old_config[k] for k in cfg if k not in allowed):raise ValueError('Pause campaign before changing targeting, connections or automation preferences.')
   save(w,cfg);return {'ok':True}
  if cfg['query']!=old_config['query'] or cfg['paid_paging']!=old_config['paid_paging']:cfg['discover_filters']={};cfg['offset']=0
  if old!=tuple(cfg[k] for k in ('sender','smtp_host','smtp_port','imap_host','imap_port')):
   CREDS.pop(w,None)
   connection=oauth.info(db,w)
   if connection and connection['account']!=cfg['sender'].lower():raise ValueError('Disconnect the mailbox before changing sender.')
  cfg['confirm']=False;save(w,cfg)
 elif a=='hunter':
  if not p.get('key','').strip():raise ValueError('Enter a key')
  key=p['key'].strip()
  if CLOUD:
   blob=oauth.cipher().encrypt(key.encode())
   with db() as c:c.execute("INSERT INTO owner_secrets VALUES('hunter',?) ON CONFLICT(name) DO UPDATE SET secret=excluded.secret",(blob,))
  HUNTER_KEY=key
 elif a=='oauth_start':
  if cfg['enabled']:raise ValueError('Pause the campaign first')
  return {'url':oauth.start(p['provider'],w)}
 elif a=='oauth_disconnect':
  if cfg['enabled']:raise ValueError('Pause the campaign first')
  oauth.remove(db,w);cfg['confirm']=False;cfg['last_mail_sync']=0;save(w,cfg);log(w,'connection','Mailbox disconnected locally; revoke app access in provider account if desired')
 elif a=='mail':
  if CLOUD:raise ValueError('Use Google or Microsoft authorization instead of a password.')
  if cfg['enabled']:raise ValueError('Pause campaign first')
  address(cfg['sender']);pw=p.get('password','').strip()
  if not pw:raise ValueError('Enter mailbox app password')
  CREDS[w]=pw
  try:
   with smtp_connect(w,cfg):pass
   m=connect_imap(w,cfg);m.logout()
  except Exception:CREDS.pop(w,None);raise ValueError('Mailbox login failed. Check sender, app password and provider settings.') from None
  if not cfg['mail_since']:cfg['mail_since']=day();save(w,cfg)
  log(w,'connection','SMTP and IMAP login verified')
 elif a=='enable':
  if p.get('confirm') is not True:raise ValueError('Explicit sending permission required')
  cfg['confirm']=True;mail_ready(w,cfg)
  if cfg.get('website_prospecting'):
   if not a1_workspace(name) or cfg['sender'].lower()!='info@a1advertisingdesigns.com':raise ValueError('Connect the authorized A1 sending mailbox')
   if not oauth.public_url().startswith('https://'):raise ValueError('A public HTTPS unsubscribe endpoint is required')
  if p.get('full_auto') is True:
   if not HUNTER_KEY:raise ValueError('Connect Hunter before enabling full automation')
   if not all(cfg[k].strip() for k in ('query','keyword','location')):raise ValueError('Enter target businesses, industry and location before enabling full automation')
   cfg['auto_discover']=True;cfg['auto_approve']=True
  cfg['enabled']=True;cfg['last_tick']=0;save(w,cfg);log(w,'campaign','Automatic sending enabled')
 elif a=='pause':cfg['enabled']=False;cfg['confirm']=False;save(w,cfg);log(w,'campaign','Paused')
 elif a=='discover':
  if cfg.get('website_prospecting'):raise ValueError('Import website research instead of generic discovery in A1 mode')
  discover(w)
 elif a=='run':cycle(w)
 elif a=='sync':sync(w,cfg)
 elif a=='add':
  d=p['domain'];add(w,p.get('company',''),d,evidence=p.get('evidence',''),source=p.get('source','Manual'))
  if p.get('email'):
   if not p.get('public') or not p.get('source','').startswith(('https://','http://')):raise ValueError('Public source URL and confirmation required for manual email')
   e=address(p['email'])
   with db() as c:r=c.execute('SELECT * FROM leads WHERE w=? AND domain=?',(w,domain(d))).fetchone()
   if r['status']=='candidate' and not r['email']:update(r['id'],email=e,public_contact=1,status='opted out' if suppressed(w,e) else 'candidate')
 elif a=='suppress_email':suppress(w,p['email'],'manual opt-out')
 elif a=='export':
  f=io.StringIO();rr=rows(w);fields=['company','domain','email','verification','status','evidence','source','sent_at','followed_at','website_url','site_issue','inspected_at','outcome'];writer=csv.DictWriter(f,fields,extrasaction='ignore');writer.writeheader()
  for r in rr:writer.writerow({k:("'"+str(r[k]) if str(r[k]).startswith(('=','+','-','@')) else r[k]) for k in fields})
  return {'csv':f.getvalue()}
 else:
  r=lead(w,int(p['id']))
  if a=='lookup':lookup(w,r)
  elif a=='verify':verify(w,r)
  elif a=='enrich':enrich(w,r)
  elif a=='evidence':
   if r['status'] not in ('candidate','approved'):raise ValueError('Lead is no longer editable')
   update(r['id'],evidence=p['evidence'].strip()[:1200],status='candidate')
  elif a=='approve':
   if r['status']!='candidate' or not eligible(r) or suppressed(w,r['email']) or (cfg.get('website_prospecting') and not website_qualified(r)):raise ValueError('Verified public contact and factual qualification note required')
   update(r['id'],status='approved')
  elif a=='suppress':
   if r['email']:suppress(w,r['email'],'manual opt-out')
   else:update(r['id'],status='opted out')
  elif a=='preview':
   follow=p.get('stage')=='followup'
   draft=message_text(name,cfg,r,follow,unsubscribe=unsubscribe_url(w,r['email']) if r['email'] else '')
   if cfg.get('website_prospecting'):draft='Subject: '+r['followup_subject' if follow else 'intro_subject']+'\n\n'+draft
   return {'draft':draft}
  else:raise ValueError('Unknown action')
 return {'ok':True}

class Handler(BaseHTTPRequestHandler):
 def log_message(self,*a):pass
 def reply(self,data,status=200,kind='application/json'):
  raw=json.dumps(data).encode() if kind=='application/json' else data
  self.send_response(status);self.send_header('Content-Type',kind);self.send_header('Content-Length',str(len(raw)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer');self.send_header('X-Frame-Options','DENY');self.end_headers();self.wfile.write(raw)
 def host_ok(self):
  return CLOUD or self.headers.get('Host') in ('127.0.0.1:8765','localhost:8765')
 def authorized(self):
  if not CLOUD:return self.host_ok()
  auth=self.headers.get('Authorization','')
  try:
   if not auth.startswith('Basic ') or len(auth)>4096:return False
   supplied=base64.b64decode(auth[6:],validate=True)
   return hmac.compare_digest(supplied,(OWNER+':'+PASSWORD).encode('utf-8'))
  except (ValueError,binascii.Error):return False
 def challenge(self):
  self.send_response(401);self.send_header('WWW-Authenticate','Basic realm="LEADZ owner", charset="UTF-8"');self.send_header('Cache-Control','no-store');self.send_header('Content-Length','0');self.end_headers()
 def origin_ok(self):
  origin=self.headers.get('Origin')
  if CLOUD and origin:
   expected=PUBLIC_URL or ('https://'+self.headers.get('Host',''))
   return origin==expected
  return True
 def public_unsubscribe(self,submit=False):
  token=urllib.parse.urlsplit(self.path).path.removeprefix('/unsubscribe/')
  with LOCK:
   record=unsubscribe_record(token)
   if not record:return self.reply(b'Invalid unsubscribe link.',404,'text/plain; charset=utf-8')
   if submit:
    suppress(record['w'],record['email'],'link opt-out')
    page='<h1>You are unsubscribed.</h1><p>This business will no longer send you LEADZ campaign emails.</p>'
   else:
    name,_=ws(record['w'])
    page='<h1>Unsubscribe</h1><p>Stop campaign emails from '+html.escape(name)+'?</p><form method="post"><button type="submit">Confirm unsubscribe</button></form>'
  return self.reply(('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>LEADZ unsubscribe</title><style>body{font:18px system-ui;max-width:520px;margin:70px auto;padding:24px}button{padding:14px;font:inherit;cursor:pointer}</style>'+page+'</html>').encode(),kind='text/html; charset=utf-8')
 def tutorial_video(self):
  # Only authenticated dashboard users reach this route. Byte ranges support
  # native browser seeking without changing the campaign engine or database.
  file=ROOT/'setup-tutorial.mp4'
  if not file.is_file():return self.reply(b'Tutorial is not installed.',404,'text/plain; charset=utf-8')
  total=file.stat().st_size; start=0; end=total-1; status=200
  requested=self.headers.get('Range','')
  if requested:
   match=re.fullmatch(r'bytes=(\d{0,20})-(\d{0,20})',requested.strip())
   try:
    if not match or not any(match.groups()):raise ValueError()
    a,b=match.groups()
    if a:start=int(a);end=min(int(b),total-1) if b else total-1
    else:
     if int(b)==0:raise ValueError()
     start=max(0,total-int(b))
    if start>=total or start>end:raise ValueError()
   except ValueError:
    self.send_response(416);self.send_header('Content-Range',f'bytes */{total}');self.send_header('Content-Length','0');self.send_header('Cache-Control','no-store');self.end_headers();return
   status=206
  length=end-start+1
  self.send_response(status);self.send_header('Content-Type','video/mp4');self.send_header('Accept-Ranges','bytes');self.send_header('Content-Length',str(length));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer');self.send_header('X-Frame-Options','DENY')
  if status==206:self.send_header('Content-Range',f'bytes {start}-{end}/{total}')
  self.end_headers()
  if self.command=='HEAD':return
  try:
   with file.open('rb') as f:
    f.seek(start);remaining=length
    while remaining:
     chunk=f.read(min(65536,remaining))
     if not chunk:break
     self.wfile.write(chunk);remaining-=len(chunk)
  except (BrokenPipeError,ConnectionResetError):pass
 def do_HEAD(self):
  if urllib.parse.urlsplit(self.path).path!='/setup-tutorial.mp4':return self.send_error(404)
  if not self.authorized():return self.challenge() if CLOUD else self.send_error(403)
  return self.tutorial_video()
 def do_GET(self):
  if urllib.parse.urlsplit(self.path).path.startswith('/unsubscribe/'):return self.public_unsubscribe()
  if self.path=='/healthz':return self.reply({'ok':True})
  public_assets={'/manifest.webmanifest':('manifest.webmanifest','application/manifest+json'),'/app-icon-192.png':('app-icon-192.png','image/png'),'/app-icon-512.png':('app-icon-512.png','image/png'),'/sw.js':('sw.js','application/javascript')}
  if self.path in public_assets:
   f,kind=public_assets[self.path];return self.reply((ROOT/f).read_bytes(),kind=kind)
  if not self.authorized():return self.challenge() if CLOUD else self.reply({'error':'Local access only'},403)
  path=urllib.parse.urlsplit(self.path)
  if path.path=='/setup-tutorial.mp4':return self.tutorial_video()
  if path.path.startswith('/oauth/callback/'):
   provider=path.path.rsplit('/',1)[-1];q=urllib.parse.parse_qs(path.query)
   try:
    with LOCK:
     w,verifier=oauth.consume(provider,q.get('state',[''])[0]);_,cfg=ws(w)
     if cfg['enabled']:raise ValueError('Pause campaign before connecting.')
     if not q.get('code'):raise ValueError('Authorization declined or cancelled.')
     t=oauth.exchange(provider,q['code'][0],verifier);account=address(oauth.profile(provider,t['access_token']))
     if cfg['sender'] and cfg['sender'].lower()!=account:raise ValueError('Selected mailbox does not match the saved sending email. Disconnect or correct settings and try again.')
     old=oauth.info(db,w)
     if old and old['account']!=account:raise ValueError('Disconnect previous mailbox first.')
     if not old:
      with db() as c:c.execute('DELETE FROM seen_mail WHERE w=?',(w,))
      cfg['last_mail_sync']=0
     oauth.put(db,w,provider,account,t);cfg['sender']=account;cfg['mail_since']=cfg['mail_since'] or day();cfg['confirm']=False;cfg['enabled']=False;save(w,cfg);log(w,'connection','Authorized '+provider+' mailbox: '+account)
    self.send_response(303);self.send_header('Location','/?workspace='+str(w));self.send_header('Cache-Control','no-store');self.send_header('Referrer-Policy','no-referrer');self.send_header('Content-Length','0');self.end_headers();return
   except (ValueError,KeyError,TypeError) as e:
    return self.reply(('<h1>Mailbox connection failed</h1><p>'+html.escape(str(e) if isinstance(e,ValueError) else 'Provider response incomplete; reconnect.')+'</p><a href="/">Return to LEADZ</a>').encode(),400,'text/html; charset=utf-8')
  if path.path=='/':return self.reply((ROOT/'index.html').read_text(encoding='utf-8').replace('__TOKEN__',TOKEN).encode(),kind='text/html; charset=utf-8')
  if self.path=='/icon.png':return self.reply((ROOT/'icon.png').read_bytes(),kind='image/png')
  self.reply({'error':'Not found'},404)
 def do_POST(self):
  if urllib.parse.urlsplit(self.path).path.startswith('/unsubscribe/'):return self.public_unsubscribe(True)
  if not self.authorized():return self.challenge() if CLOUD else self.reply({'error':'Local access only'},403)
  if not self.origin_ok() or self.headers.get('X-Local-Token')!=TOKEN:return self.reply({'error':'Invalid session; refresh the dashboard'},403)
  try:
   size=int(self.headers.get('Content-Length','0'))
   if not 0<size<=200000:raise ValueError('Invalid request size')
   p=json.loads(self.rfile.read(size));w=int(p.get('workspace',1));a=self.path.removeprefix('/api/')
   if a=='state':out=state(w)
   else:
    with LOCK:out=action(w,a,p)
   self.reply(out)
  except (ValueError,KeyError,TypeError,sqlite3.IntegrityError) as e:self.reply({'error':str(e)},400)
  except Exception:self.reply({'error':'Operation failed; inspect activity log. No unconfirmed delivery is retried.'},500)
if __name__=='__main__':
 cloud_config();init();threading.Thread(target=scheduler,daemon=True).start()
 host='0.0.0.0' if CLOUD else '127.0.0.1';port=int(os.environ.get('PORT','10000')) if CLOUD else 8765
 print(f'LEADZ listening on {host}:{port}; OAuth campaigns resume only if previously enabled; other campaigns paused.',flush=True)
 try:ThreadingHTTPServer((host,port),Handler).serve_forever()
 except KeyboardInterrupt:STOP.set()

