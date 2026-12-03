import unittest,tempfile,os,datetime as dt
from pathlib import Path
from unittest.mock import patch,MagicMock
from email.message import EmailMessage
import app
class Tests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();app.DB=Path(self.tmp.name)/'test.db';app.CREDS.clear();app.init();self.w=1
 def tearDown(self):self.tmp.cleanup()
 def config(self,**kw):
  _,c=app.ws(1);c.update(kw);app.save(1,c);return c
 def candidate(self,d='sample.example',e='info@sample.example'):
  app.add(1,'Sample Company',d,evidence='Publicly listed trade company');r=app.rows(1)[0];app.update(r['id'],email=e,public_contact=1,verification='valid',verified_at=app.stamp(),status='approved');return app.lead(1,r['id'])
 def enable(self,**kw):
  app.CREDS[1]='mock';self.config(sender='sender@example.com',postal='Test street address',enabled=True,confirm=True,**kw)
 def test_workspaces_dedupe(self):
  self.assertEqual(app.add(1,'A','sample.example'),1);self.assertEqual(app.add(1,'A','sample.example'),0);self.assertEqual(app.add(2,'A','sample.example'),1)
 def test_hunter_discovery_lookup_verify(self):
  def mock(w,endpoint,params=None,body=None):
   return {'data':{'discover':[{'domain':'sample.example','organization':'Sample','description':'Locksmith services','location':'United States'}],'domain-search':{'emails':[{'type':'generic','value':'info@sample.example','provenance':'found','sources':[{'uri':'https://sample.example/contact','still_on_page':True}]}]},'email-verifier':{'status':'valid'}}[endpoint]}
  with patch.object(app,'hunter',side_effect=mock):
   self.assertEqual(app.discover(1),1);r=app.rows(1)[0];app.lookup(1,r);app.verify(1,app.lead(1,r['id']));self.assertTrue(app.autoqualify(1,app.lead(1,r['id']),app.ws(1)[1]));self.assertTrue(app.eligible(app.lead(1,r['id'])))
 def test_send_and_followup_once(self):
  self.enable();r=self.candidate();s=MagicMock();s.__enter__.return_value.send_message.return_value={}
  with patch.object(app,'smtp_connect',return_value=s):
   app.send_one(1,r);self.assertEqual(app.lead(1,r['id'])['status'],'sent')
   with self.assertRaises(ValueError):app.send_one(1,r)
   app.update(r['id'],sent_at=(app.now()-dt.timedelta(days=8)).isoformat());app.send_one(1,r,True);self.assertEqual(app.lead(1,r['id'])['status'],'followed up');self.assertEqual(s.__enter__.return_value.send_message.call_count,2)
   with self.assertRaises(ValueError):app.send_one(1,r,True)
 def test_reply_stops_followup(self):
  self.enable();r=self.candidate();app.update(r['id'],status='sent',message_id='<test@example.com>');m=EmailMessage();m['From']=r['email'];m['Subject']='Re: introduction';m['In-Reply-To']='<test@example.com>';m.set_content('Thanks, please send details.\n\n> reply unsubscribe');app.process_incoming(1,m);self.assertEqual(app.lead(1,r['id'])['status'],'replied')
 def test_optout(self):
  r=self.candidate();m=EmailMessage();m['From']=r['email'];m.set_content('Please remove me');app.process_incoming(1,m);self.assertTrue(app.suppressed(1,r['email']));self.assertEqual(app.lead(1,r['id'])['status'],'opted out')
 def test_bounce(self):
  r=self.candidate();m=EmailMessage();m['From']='mailer-daemon@example.com';m.set_content('Delivery failed for '+r['email']);app.process_incoming(1,m);self.assertEqual(app.lead(1,r['id'])['status'],'bounced')
 def test_inbox_failure_prevents_sending(self):
  self.enable();self.candidate();with_mock=MagicMock()
  with patch.object(app,'sync',side_effect=ValueError('no inbox')),patch.object(app,'smtp_connect',with_mock):
   with self.assertRaises(ValueError):app.cycle(1)
   with_mock.assert_not_called()
 def test_uncertain_not_retried(self):
  self.enable();r=self.candidate()
  with patch.object(app,'smtp_connect',side_effect=OSError()):
   with self.assertRaises(ValueError):app.send_one(1,r)
   self.assertEqual(app.lead(1,r['id'])['status'],'delivery uncertain')
   with self.assertRaises(ValueError):app.send_one(1,r)
 def test_daily_cap(self):
  self.enable(daily_limit=1);r=self.candidate();s=MagicMock();s.__enter__.return_value.send_message.return_value={}
  with patch.object(app,'smtp_connect',return_value=s):
   app.send_one(1,r);r2=self.candidate('second.example','info@second.example')
   with self.assertRaises(ValueError):app.send_one(1,r2)
 def test_restart_disables(self):
  self.enable();app.init();self.assertFalse(app.ws(1)[1]['enabled'])
 def test_risky_no_approval(self):
  r=self.candidate();app.update(r['id'],status='candidate',verification='accept_all');self.assertFalse(app.eligible(app.lead(1,r['id'])))
if __name__=='__main__':unittest.main(verbosity=2)
