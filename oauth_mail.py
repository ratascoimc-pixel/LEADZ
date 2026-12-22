"""Owner-pilot OAuth authorization and encrypted mailbox connections."""
import base64, hashlib, json, os, secrets, time, urllib.parse as u, urllib.request as req, urllib.error
from cryptography.fernet import Fernet, InvalidToken

GOOGLE='https://gmail.googleapis.com/gmail/v1/users/me'
GRAPH='https://graph.microsoft.com/v1.0/me'
MS='https://login.microsoftonline.com/common/oauth2/v2.0/'
PROVIDERS={
 'google':('GOOGLE','https://accounts.google.com/o/oauth2/v2/auth','https://oauth2.googleapis.com/token','https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/gmail.send'),
 'microsoft':('MICROSOFT',MS+'authorize',MS+'token','offline_access https://graph.microsoft.com/User.Read https://graph.microsoft.com/Mail.Read https://graph.microsoft.com/Mail.Send')}
PENDING={}
def cipher():
 key=os.getenv('LEADZ_CREDENTIAL_KEY','')
 if len(key)<32:raise ValueError('Administrator must configure a random LEADZ_CREDENTIAL_KEY (32 or more characters) in Render.')
 return Fernet(base64.urlsafe_b64encode(hashlib.sha256(key.encode()).digest()))

def configured(p):
 prefix=PROVIDERS[p][0]
 try:cipher()
 except ValueError:return False
 return bool(os.getenv(prefix+'_CLIENT_ID') and os.getenv(prefix+'_CLIENT_SECRET') and public_url())
def public_url():
 return (os.getenv('LEADZ_PUBLIC_URL') or os.getenv('RENDER_EXTERNAL_URL') or '').rstrip('/')
def redirect(p):
 url=public_url()
 if not url.startswith('https://'):raise ValueError('Configure the HTTPS public LEADZ URL.')
 return url+'/oauth/callback/'+p
def creds(p):
 prefix=PROVIDERS[p][0]
 return {'client_id':os.environ[prefix+'_CLIENT_ID'],'client_secret':os.environ[prefix+'_CLIENT_SECRET']}
def b64(x):return base64.urlsafe_b64encode(x).decode().rstrip('=')
def unb64(x):return base64.urlsafe_b64decode(x+'='*(-len(x)%4))
class NoRedirect(req.HTTPRedirectHandler):
 def redirect_request(self,*args,**kwargs):return None

def request(url,token=None,form=None,payload=None,raw=None,content_type='application/json'):
 headers={'Accept':'application/json'};data=None
 if token:headers['Authorization']='Bearer '+token
 if form is not None:data=u.urlencode(form).encode();headers['Content-Type']='application/x-www-form-urlencoded'
 elif payload is not None:data=json.dumps(payload).encode();headers['Content-Type']='application/json'
 elif raw is not None:data=raw;headers['Content-Type']=content_type
 try:
  with req.build_opener(NoRedirect).open(req.Request(url,data=data,headers=headers),timeout=30) as r:return r.read()
 except urllib.error.HTTPError as e:raise ValueError(f'Mail provider request failed (HTTP {e.code}). Check authorization or reconnect.') from None
 except (OSError,TimeoutError):raise ValueError('Mail provider connection failed.') from None

def js(url,**kw):
 return json.loads(request(url,**kw))
def start(p,w):
 if p not in PROVIDERS or not configured(p):raise ValueError('Provider not configured by the LEADZ administrator yet.')
 now=time.time()
 for k,v in list(PENDING.items()):
  if v[3]<now:PENDING.pop(k,None)
 if len(PENDING)>=100:raise ValueError('Too many pending connections; try again later.')
 state=secrets.token_urlsafe(32);verifier=secrets.token_urlsafe(64);PENDING[state]=(p,w,verifier,now+600)
 _,auth,_,scopes=PROVIDERS[p]
 params={'client_id':creds(p)['client_id'],'redirect_uri':redirect(p),'response_type':'code','scope':scopes,'state':state,'code_challenge':b64(hashlib.sha256(verifier.encode()).digest()),'code_challenge_method':'S256','prompt':'consent'}
 if p=='google':params['access_type']='offline';params['prompt']='consent select_account'
 return auth+'?'+u.urlencode(params)
def consume(p,state):
 item=PENDING.pop(state,None)
 if not item or item[0]!=p or item[3]<time.time():raise ValueError('Authorization expired or invalid. Start the connection again.')
 return item[1],item[2]
def exchange(p,code,verifier):
 t=js(PROVIDERS[p][2],form={**creds(p),'grant_type':'authorization_code','code':code,'redirect_uri':redirect(p),'code_verifier':verifier})
 if not t.get('refresh_token') or not t.get('access_token'):raise ValueError('Offline permission missing; reconnect and grant requested permissions.')
 check_scopes(p,t)
 return t

def check_scopes(p,t):
 scope=t.get('scope')
 if scope is not None:
  got={s.rsplit('/',1)[-1].lower() for s in scope.split()}
  required={'gmail.readonly','gmail.send'} if p=='google' else {'user.read','mail.read','mail.send'}
  if not required<=got:raise ValueError('Required read/send permissions were not granted. Reconnect.')
def profile(p,token):
 if p=='google':return js(GOOGLE+'/profile',token=token)['emailAddress'].lower()
 x=js(GRAPH+'?$select=mail,userPrincipalName',token=token);return (x.get('mail') or x.get('userPrincipalName') or '').lower()
def put(db,w,p,account,t):
 blob=cipher().encrypt(json.dumps({'refresh_token':t['refresh_token'],'access_token':t['access_token'],'expires':time.time()+int(t.get('expires_in',3600))}).encode())
 with db() as c:c.execute('INSERT INTO oauth_mail VALUES(?,?,?,?) ON CONFLICT(w) DO UPDATE SET provider=excluded.provider,account=excluded.account,secret=excluded.secret',(w,p,account,blob))
def info(db,w):
 with db() as c:r=c.execute('SELECT provider,account FROM oauth_mail WHERE w=?',(w,)).fetchone()
 return dict(r) if r else None
def remove(db,w):
 with db() as c:c.execute('DELETE FROM oauth_mail WHERE w=?',(w,));c.execute('DELETE FROM seen_mail WHERE w=?',(w,))
def token(db,w,expected):
 with db() as c:r=c.execute('SELECT * FROM oauth_mail WHERE w=?',(w,)).fetchone()
 if not r or r['account'].lower()!=expected.lower():raise ValueError('Connect the correct mailbox first.')
 p=r['provider']
 try:t=json.loads(cipher().decrypt(r['secret']))
 except InvalidToken:raise ValueError('Mailbox encryption key changed; reconnect mailbox.') from None
 if t['expires']<time.time()+120:
  f={**creds(p),'grant_type':'refresh_token','refresh_token':t['refresh_token']}
  if p=='microsoft':f['scope']=PROVIDERS[p][3]
  new=js(PROVIDERS[p][2],form=f);check_scopes(p,new);new.setdefault('refresh_token',t['refresh_token']);put(db,w,p,r['account'],new);t=new
 return p,t['access_token']
def send(db,w,expected,msg):
 p,t=token(db,w,expected)
 if p=='google':js(GOOGLE+'/messages/send',token=t,payload={'raw':b64(msg.as_bytes())})
 else:request(GRAPH+'/sendMail',token=t,raw=base64.b64encode(msg.as_bytes()),content_type='text/plain')

def incoming(db,w,expected,since,seen):
 p,t=token(db,w,expected)
 # Scan mailbox since the last successful check (overlapping window); fail closed on incomplete pages.
 if p=='google':url=GOOGLE+'/messages?'+u.urlencode({'q':f'after:{since} -in:sent -in:drafts','includeSpamTrash':'true','maxResults':100})
 else:url=GRAPH+'/messages?'+u.urlencode({'$filter':'receivedDateTime ge '+time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime(since)),'$select':'id',' $top'.strip():'100'})
 pages=0
 while url:
  pages+=1
  if pages>50:raise ValueError('Mailbox scan exceeded safe page limit. Sending blocked.')
  data=js(url,token=t)
  for item in data.get('messages' if p=='google' else 'value',[]):
   mid=item['id'];key=p+':'+mid
   if seen(key):continue
   safe=u.quote(mid,safe='')
   if p=='google':raw=unb64(js(GOOGLE+'/messages/'+safe+'?format=raw',token=t)['raw'])
   else:raw=request(GRAPH+'/messages/'+safe+'/$value',token=t)
   yield key,raw
  if p=='google':
   nxt=data.get('nextPageToken');url=GOOGLE+'/messages?'+u.urlencode({'q':f'after:{since} -in:sent -in:drafts','includeSpamTrash':'true','maxResults':100,'pageToken':nxt}) if nxt else None
  else:
   url=data.get('@odata.nextLink')
   if url and not url.startswith('https://graph.microsoft.com/v1.0/'):raise ValueError('Unexpected mailbox pagination URL.')

