import datetime as dt, json, os, tempfile, threading, unittest, urllib.request
from pathlib import Path
from email.message import EmailMessage
from unittest.mock import patch
from http.server import ThreadingHTTPServer
import app

class ReleaseTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();app.DB=Path(self.tmp.name)/'test.db';app.init();app.add(1,'Sample','sample.example');self.r=app.rows(1)[0];app.update(self.r['id'],email='info@sample.example',status='sent',message_id='<sent@sender.example>')
 def tearDown(self):self.tmp.cleanup()
 def msg(self,body,subtype='html'):
  m=EmailMessage();m['From']='info@sample.example';m['Subject']='Re: Introduction';m.set_content(body,subtype=subtype);return m
 def test_html_optout(self):
  app.process_incoming(1,self.msg('<p>Please remove <b>me</b> from your list.</p>'));self.assertTrue(app.suppressed(1,'info@sample.example'));self.assertEqual(app.lead(1,self.r['id'])['status'],'opted out')
 def test_quoted_footer_does_not_optout(self):
  app.process_incoming(1,self.msg('<p>Thank you, send details.</p><div class="gmail_quote">Reply unsubscribe</div>'));self.assertFalse(app.suppressed(1,'info@sample.example'));self.assertEqual(app.lead(1,self.r['id'])['status'],'replied')
 def test_optout_persists_after_restart(self):
  app.process_incoming(1,self.msg('Please take us off your list.','plain'));app.init();self.assertTrue(app.suppressed(1,'info@sample.example'));self.assertFalse(app.suppressed(2,'info@sample.example'))
 def test_migration_revisits_recent_mail_once(self):
  _,c=app.ws(1);c.update(sender='sender@example.com',reply_parser_version=0,last_mail_sync=123);app.save(1,c)
  with app.db() as db:
   db.execute('INSERT INTO oauth_mail VALUES(?,?,?,?)',(1,'google','sender@example.com',b'not used'));db.execute('INSERT INTO seen_mail VALUES(?,?)',(1,'google:old'))
  app.init();_,c=app.ws(1);self.assertEqual(c['reply_parser_version'],1);self.assertGreater(c['last_mail_sync'],123)
  with app.db() as db:
   self.assertIsNone(db.execute('SELECT * FROM seen_mail WHERE w=1').fetchone());db.execute('INSERT INTO seen_mail VALUES(?,?)',(1,'google:rescanned'))
  app.init()
  with app.db() as db:self.assertIsNotNone(db.execute('SELECT * FROM seen_mail WHERE w=1').fetchone())
 def test_install_assets_without_owner_password(self):
  with patch.object(app,'CLOUD',True):
   server=ThreadingHTTPServer(('127.0.0.1',0),app.Handler);t=threading.Thread(target=server.serve_forever,daemon=True);t.start();url=f'http://127.0.0.1:{server.server_port}'
   try:
    m=json.load(urllib.request.urlopen(url+'/manifest.webmanifest'));self.assertEqual(m['display'],'standalone');self.assertEqual(len(m['icons']),2)
    for icon in m['icons']:self.assertTrue(urllib.request.urlopen(url+icon['src']).read().startswith(b'\x89PNG'))
    self.assertIn(b'No offline cache',urllib.request.urlopen(url+'/sw.js').read())
   finally:server.shutdown();server.server_close();t.join()
