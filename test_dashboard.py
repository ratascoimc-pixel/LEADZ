import base64,datetime as dt,os,tempfile,threading,unittest,urllib.request,urllib.error
from pathlib import Path
from unittest.mock import patch,MagicMock
from http.server import ThreadingHTTPServer
import app
class DashboardTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();app.DB=Path(self.tmp.name)/'test.db';app.CREDS.clear();app.init()
 def tearDown(self):self.tmp.cleanup()
 def test_migrate_preserves_existing_records(self):
  app.add(1,'Old','old.example');app.suppress(1,'info@old.example','manual opt-out')
  with app.db() as c:
   c.execute('ALTER TABLE leads DROP COLUMN created_at');c.execute('ALTER TABLE suppression DROP COLUMN created_at')
  app.init();self.assertEqual(len(app.rows(1)),1);self.assertTrue(app.suppressed(1,'info@old.example'));self.assertEqual(app.state(1)['blocked'][0]['created_at'],'')
 def test_discovery_cap_and_dedup(self):
  _,c=app.ws(1);c['discovery_limit']=2;app.save(1,c)
  with patch.object(app,'hunter',return_value={'data':[{'domain':f'company{i}.example'} for i in range(6)]}) as hunter:
   self.assertEqual(app.discover(1),2);self.assertEqual(app.discover(1),0);self.assertEqual(hunter.call_count,1)
   self.assertEqual(app.state(1)['discovered'],(2,2));self.assertEqual(hunter.call_args.kwargs['body']['limit'],2)
  self.assertEqual(app.discovery_counts(2),(0,0))
 def test_all_time_accepted_not_truncated(self):
  with app.db() as c:
   c.executemany('INSERT INTO deliveries(w,lead,stage,at,state,mid) VALUES(?,?,?,?,?,?)',[(1,i,'initial',app.stamp(),'accepted','x') for i in range(1,111)])
   c.execute('INSERT INTO deliveries(w,lead,stage,at,state,mid) VALUES(?,?,?,?,?,?)',(1,200,'initial',app.stamp(),'uncertain','y'))
  s=app.state(1);self.assertEqual(s['accepted'],110);self.assertEqual(len(s['deliveries']),100);self.assertEqual(s['sent_periods'],[110,110]);self.assertEqual(s['counts'],(111,111))
 def test_unsubscribe_public_flow(self):
  with patch.dict(os.environ,{'LEADZ_PUBLIC_URL':'https://leadz.example.com'}),patch.object(app,'CLOUD',True):
   url=app.unsubscribe_url(1,'info@sample.example');self.assertEqual(url,app.unsubscribe_url(1,'info@sample.example'));token=url.rsplit('/',1)[1]
   server=ThreadingHTTPServer(('127.0.0.1',0),app.Handler);t=threading.Thread(target=server.serve_forever,daemon=True);t.start();root=f'http://127.0.0.1:{server.server_port}'
   try:
    self.assertIn(b'Confirm unsubscribe',urllib.request.urlopen(root+'/unsubscribe/'+token).read());self.assertFalse(app.suppressed(1,'info@sample.example'))
    self.assertIn(b'You are unsubscribed',urllib.request.urlopen(urllib.request.Request(root+'/unsubscribe/'+token,data=b'')).read());self.assertTrue(app.suppressed(1,'info@sample.example'));self.assertFalse(app.suppressed(2,'info@sample.example'))
    with self.assertRaises(urllib.error.HTTPError) as exc:urllib.request.urlopen(root+'/api/state')
    self.assertEqual(exc.exception.code,401)
    with self.assertRaises(urllib.error.HTTPError) as exc:urllib.request.urlopen(root+'/unsubscribe/invalid')
    self.assertEqual(exc.exception.code,404)
   finally:server.shutdown();server.server_close();t.join()
  app.init();self.assertTrue(app.suppressed(1,'info@sample.example'));self.assertEqual(app.state(1)['blocked'][0]['reason'],'link opt-out')
 def test_outgoing_link_and_blocked_send(self):
  app.CREDS[1]='mock';_,c=app.ws(1);c.update(sender='sender@example.com',postal='Test address',enabled=True,confirm=True);app.save(1,c)
  app.add(1,'Sample','sample.example',evidence='Verified business');r=app.rows(1)[0];app.update(r['id'],email='info@sample.example',verification='valid',verified_at=app.stamp(),public_contact=1,status='approved')
  smtp=MagicMock();smtp.__enter__.return_value.send_message.return_value={}
  with patch.dict(os.environ,{'LEADZ_PUBLIC_URL':'https://leadz.example.com'}),patch.object(app,'smtp_connect',return_value=smtp):
   app.send_one(1,r);msg=smtp.__enter__.return_value.send_message.call_args.args[0];self.assertIn('/unsubscribe/',msg['List-Unsubscribe']);self.assertIn('/unsubscribe/',msg.get_content());app.suppress(1,'info@sample.example','link opt-out');app.update(r['id'],status='sent',sent_at=(app.now()-dt.timedelta(days=8)).isoformat());
   with self.assertRaises(ValueError):app.send_one(1,r,True)
  self.assertEqual(smtp.__enter__.return_value.send_message.call_count,1)
 def test_next_run_paused(self):
  self.assertIsNone(app.state(1)['next_run']);_,c=app.ws(1);c['enabled']=True;c['days']='0,1,2,3,4,5,6';app.save(1,c);self.assertIsNotNone(app.state(1)['next_run'])
