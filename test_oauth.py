import os,tempfile,time,unittest,urllib.parse
from pathlib import Path
from unittest.mock import patch
from email.message import EmailMessage
from cryptography.fernet import Fernet
import app,oauth_mail as o
class OAuthTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();app.DB=Path(self.temp.name)/'test.db';app.CREDS.clear();app.init();o.PENDING.clear()
  self.env=patch.dict(os.environ,{'LEADZ_CREDENTIAL_KEY':Fernet.generate_key().decode(),'LEADZ_PUBLIC_URL':'https://leadz.example.com','GOOGLE_CLIENT_ID':'test','GOOGLE_CLIENT_SECRET':'secret','MICROSOFT_CLIENT_ID':'test','MICROSOFT_CLIENT_SECRET':'secret'});self.env.start()
 def tearDown(self):self.env.stop();self.temp.cleanup()
 def connect(self,p='google',expires=3600):
  o.put(app.db,1,p,'owner@example.com',{'refresh_token':'test-refresh','access_token':'test-access','expires_in':expires});_,c=app.ws(1);c['sender']='owner@example.com';app.save(1,c)
 def test_state_pkce_one_use(self):
  q=urllib.parse.parse_qs(urllib.parse.urlsplit(o.start('google',1)).query);self.assertEqual(q['code_challenge_method'],['S256']);self.assertEqual(q['access_type'],['offline']);self.assertEqual(o.consume('google',q['state'][0])[0],1)
  with self.assertRaises(ValueError):o.consume('google',q['state'][0])
 def test_wrong_provider_state(self):
  q=urllib.parse.parse_qs(urllib.parse.urlsplit(o.start('google',1)).query)
  with self.assertRaises(ValueError):o.consume('microsoft',q['state'][0])
 def test_encrypt_restart_and_disconnect(self):
  self.connect();_,c=app.ws(1);c['enabled']=c['confirm']=True;app.save(1,c);app.init();self.assertTrue(app.ws(1)[1]['enabled']);self.assertTrue(app.mail_connected(1,app.ws(1)[1]));self.assertNotIn(b'test-refresh',app.DB.read_bytes());app.action(1,'pause',{});app.action(1,'oauth_disconnect',{});self.assertIsNone(o.info(app.db,1))
 def test_refresh(self):
  self.connect(expires=-1)
  with patch.object(o,'js',return_value={'access_token':'new-access','expires_in':3600}) as j:self.assertEqual(o.token(app.db,1,'owner@example.com'),('google','new-access'));self.assertEqual(j.call_args.kwargs['form']['refresh_token'],'test-refresh')
  self.assertEqual(o.token(app.db,1,'owner@example.com')[1],'new-access')
 def test_sender_mismatch(self):
  self.connect()
  with self.assertRaises(ValueError):o.token(app.db,1,'other@example.com')
 def test_missing_scope(self):
  with self.assertRaises(ValueError):o.check_scopes('google',{'scope':'https://www.googleapis.com/auth/gmail.send'})
 def test_google_api_send(self):
  self.connect();m=EmailMessage();m.set_content('test')
  with patch.object(o,'js',return_value={'id':'mock'}) as j:o.send(app.db,1,'owner@example.com',m);self.assertTrue(j.call_args.args[0].endswith('/messages/send'));self.assertIn(b'test',o.unb64(j.call_args.kwargs['payload']['raw']))
 def test_microsoft_api_send(self):
  self.connect('microsoft');m=EmailMessage();m.set_content('test')
  with patch.object(o,'request',return_value=b'') as j:o.send(app.db,1,'owner@example.com',m);self.assertTrue(j.call_args.args[0].endswith('/sendMail'));self.assertEqual(j.call_args.kwargs['content_type'],'text/plain')
 def test_google_scan_and_dedupe(self):
  self.connect();m=EmailMessage();m.set_content('reply')
  with patch.object(o,'js',side_effect=[{'messages':[{'id':'a'},{'id':'b'}]}, {'raw':o.b64(m.as_bytes())}]):self.assertEqual(list(o.incoming(app.db,1,'owner@example.com',1,lambda x:x=='google:a')), [('google:b',m.as_bytes())])
 def test_cloud_rejects_password(self):
  with patch.object(app,'CLOUD',True):
   with self.assertRaises(ValueError):app.action(1,'mail',{'password':'not-a-real-password'})
if __name__=='__main__':unittest.main()
