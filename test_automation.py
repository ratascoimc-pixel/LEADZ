import datetime as dt, tempfile, unittest, os
from pathlib import Path
from unittest.mock import patch, MagicMock
import app

class AutoTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();app.DB=Path(self.tmp.name)/'test.db';app.CREDS.clear();app.init();app.CREDS[1]='test';self.key=patch.object(app,'HUNTER_KEY','fake');self.key.start()
  _,cfg=app.ws(1);cfg.update(sender='sender@example.com',postal='Test address',discovery_limit=1,daily_limit=5,weekly_limit=25,hunter_limit=20,auto_discover=False,auto_approve=False);app.save(1,cfg)
 def tearDown(self):self.key.stop();self.tmp.cleanup()
 def test_full_auto_pending_then_send(self):
  app.action(1,'enable',{'confirm':True,'full_auto':True});n=0
  def hunter(w,ep,params=None,body=None):
   nonlocal n
   if ep=='discover':return {'data':[{'domain':'sample.example','organization':'Sample','description':'Locksmith service','location':'United States'}]}
   if ep=='domain-search':return {'data':{'emails':[{'type':'generic','value':'info@sample.example','sources':[{'uri':'https://sample.example/contact'}]}]}}
   if ep=='email-verifier':n+=1;return {'data':{'status':'pending' if n==1 else 'valid'}}
   raise AssertionError(ep)
  smtp=MagicMock();smtp.__enter__.return_value.send_message.return_value={}
  with patch.object(app,'hunter',side_effect=hunter),patch.object(app,'sync'),patch.object(app,'smtp_connect',return_value=smtp):
   app.cycle(1);r=app.rows(1)[0];self.assertEqual(r['verification'],'pending');self.assertEqual(app.state(1)['accepted'],0)
   app.update(r['id'],last_verify_attempt=(app.now()-dt.timedelta(minutes=6)).isoformat());app.cycle(1);self.assertEqual(app.lead(1,r['id'])['status'],'sent');self.assertEqual(app.state(1)['accepted'],1)
   app.cycle(1);self.assertEqual(smtp.__enter__.return_value.send_message.call_count,1)
 def test_edit_caps_active(self):
  app.action(1,'enable',{'confirm':True,'full_auto':True});app.action(1,'settings',{'config':{'discovery_limit':'25','hunter_limit':'80'}});_,c=app.ws(1);self.assertEqual(c['discovery_limit'],25);self.assertEqual(c['hunter_limit'],80);self.assertTrue(c['enabled'] and c['confirm'] and c['auto_approve'])
  with self.assertRaises(ValueError):app.action(1,'settings',{'config':{'sender':'other@example.com'}})
 def test_background_repeat_and_weekend_inbox(self):
  app.action(1,'enable',{'confirm':True,'full_auto':True});local=dt.datetime(2026,12,3,10)
  with patch.object(app,'cycle') as c,patch.object(app,'sync') as s:
   self.assertTrue(app.scheduler_tick(1,local,1000));self.assertFalse(app.scheduler_tick(1,local,1100));self.assertTrue(app.scheduler_tick(1,local,1301));self.assertEqual(c.call_count,2)
   self.assertTrue(app.scheduler_tick(1,dt.datetime(2026,12,5,10),1602));s.assert_called_once()
 def test_cap_keeps_candidates_visible(self):
  app.action(1,'enable',{'confirm':True,'full_auto':True});app.add(1,'Sample','sample.example')
  with patch.object(app,'sync'),patch.object(app,'used',return_value=20),patch.object(app,'hunter') as h:
   app.cycle(1);h.assert_not_called();self.assertIn('allowance',app.rows(1)[0]['queue_note'])
 def test_encrypted_hunter_persistence(self):
  with patch.object(app,'CLOUD',True),patch.dict(os.environ,{'LEADZ_CREDENTIAL_KEY':'x'*40}):
   app.action(1,'hunter',{'key':'test-secret-key'});self.assertTrue(app.stored_hunter());app.HUNTER_KEY='';app.init();self.assertEqual(app.HUNTER_KEY,'test-secret-key')
   with app.db() as c:self.assertNotIn(b'test-secret-key',c.execute('SELECT secret FROM owner_secrets').fetchone()[0])
