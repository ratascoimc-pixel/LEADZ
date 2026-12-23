"""Offline regression tests. No real mail or Hunter requests."""
import datetime as dt
import tempfile
import threading
import unittest
import urllib.request
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import patch
import app

class WebsiteProspectingTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory()
  self.old=app.DB
  app.DB=Path(self.tmp.name)/'test.sqlite'
  app.init()
  self.a1=next(x['id'] for x in app.state(1)['workspaces'] if x['name']=='A1 Advertising & Designs')
  self.other=next(x['id'] for x in app.state(1)['workspaces'] if x['id']!=self.a1)
  app.action(self.a1,'website_mode',{'confirm':True})
  self.item={'company':'Example Business','domain':'example.com','website_url':'https://example.com/','site_issue':'Homepage is a temporary website placeholder.','source':'https://example.com/','inspected_at':app.now().date().isoformat(),'email':'contact@example.com','public_contact':True,'contact_source':'https://example.com/contact'}
 def tearDown(self):
  app.DB=self.old
  self.tmp.cleanup()
 def imported(self):
  return app.action(self.a1,'website_import',{'prospects':[self.item]})
 def test_import_dedup_and_verified_gate(self):
  self.assertEqual(self.imported()['added'],1)
  self.assertEqual(self.imported()['skipped'],1)
  row=app.rows(self.a1)[0]
  self.assertEqual(row['verification'],'unchecked')
  self.assertTrue(app.website_qualified(row))
  self.assertFalse(app.eligible(row))
  with self.assertRaises(ValueError):app.action(self.a1,'approve',{'id':row['id']})
  app.update(row['id'],verification='valid',verified_at=app.stamp())
  app.action(self.a1,'approve',{'id':row['id']})
  self.assertEqual(app.lead(self.a1,row['id'])['status'],'approved')
 def test_reject_unfounded_or_stale_evidence(self):
  for changes in ({'site_issue':''},{'inspected_at':'2000-01-01'},{'source':'javascript:alert(1)'},{'public_contact':False}):
   with self.assertRaises(ValueError):app.action(self.a1,'website_import',{'prospects':[{**self.item,**changes}]})
  self.assertFalse(app.rows(self.a1))
 def test_unsubscribe_http_and_persistence(self):
  self.imported()
  row=app.rows(self.a1)[0]
  app.update(row['id'],status='sent',verification='valid',verified_at=app.stamp(),sent_at=app.stamp())
  with patch.object(app.oauth,'public_url',return_value='https://example.com'):
   path=app.unsubscribe_url(self.a1,row['email']).split('example.com')[1]
  http=app.ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
  thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
  url='http://127.0.0.1:'+str(http.server_port)+path
  try:
   with urllib.request.urlopen(url) as res:self.assertIn(b'Confirm unsubscribe',res.read())
   self.assertFalse(app.suppressed(self.a1,row['email'])) # GET is harmless (link scanners)
   with urllib.request.urlopen(urllib.request.Request(url,data=b'List-Unsubscribe=One-Click')) as res:self.assertIn(b'You are unsubscribed',res.read())
   self.assertTrue(app.suppressed(self.a1,row['email']))
   self.assertEqual(app.lead(self.a1,row['id'])['status'],'opted out')
   _,cfg=app.ws(self.a1);cfg['enabled']=True;app.save(self.a1,cfg)
   with patch.object(app,'mail_ready'):
    with self.assertRaisesRegex(ValueError,'Lead not eligible'):app.send_one(self.a1,row,True)
   app.init()
   self.assertTrue(app.suppressed(self.a1,row['email']))
   self.assertEqual(app.action(self.a1,'website_import',{'prospects':[{**self.item,'domain':'example.net'}]})['skipped'],1)
   self.assertFalse(app.suppressed(self.other,row['email']))
  finally:http.shutdown();http.server_close()
 def test_reply_optout(self):
  self.imported();row=app.rows(self.a1)[0]
  msg=EmailMessage();msg['From']=row['email'];msg['Subject']='Re: intro';msg.set_content('Please remove me from your list.')
  app.process_incoming(self.a1,msg)
  self.assertTrue(app.suppressed(self.a1,row['email']))
 def test_follow_business_days(self):
  r={'sent_at':'2026-12-18T14:00:00+00:00'};cfg={'website_prospecting':True}
  with patch.object(app,'now',return_value=dt.datetime(2026,12,24,15,tzinfo=dt.timezone.utc)):self.assertFalse(app.follow_due(r,cfg))
  with patch.object(app,'now',return_value=dt.datetime(2026,12,25,15,tzinfo=dt.timezone.utc)):self.assertTrue(app.follow_due(r,cfg))
 def test_other_workspace_unchanged(self):
  with self.assertRaises(ValueError):app.action(self.other,'website_mode',{'confirm':True})
  self.assertFalse(app.ws(self.other)[1]['website_prospecting'])
 def test_personalized_message(self):
  self.imported();r=app.rows(self.a1)[0];name,cfg=app.ws(self.a1)
  body='Hello Example Business, I saw this specific issue: '+r['site_issue']+' at '+r['website_url']+' — may I suggest a repair?'
  with self.assertRaises(ValueError):app.message_text(name,cfg,r)
  app.action(self.a1,'website_draft',{'id':r['id'],'intro_subject':'Homepage issue','intro_body':body,'approve':True})
  r=app.lead(self.a1,r['id']);self.assertTrue(r['intro_reviewed'])
  msg=app.message_text(name,cfg,r,unsubscribe='https://example.test/unsubscribe/token')
  self.assertIn(r['site_issue'],msg);self.assertIn('https://example.test/unsubscribe/token',msg)
  self.assertIn('Commercial introduction',msg)
 def test_imported_drafts_review_gate_and_auto(self):
  body='Hello, the homepage at '+self.item['website_url']+' still displays a temporary placeholder. May I share a fix?'
  self.item.update(intro_subject='Your homepage placeholder',intro_body=body)
  self.imported();r=app.rows(self.a1)[0];self.assertTrue(app.website_draft_ready(r));self.assertFalse(r['intro_reviewed'])
  _,cfg=app.ws(self.a1);self.assertTrue(cfg['website_review_required'])
  cfg.update(enabled=True,sender='info@a1advertisingdesigns.com',postal='Test postal address',confirm=True);app.save(self.a1,cfg)
  app.update(r['id'],verification='valid',verified_at=app.stamp(),status='approved')
  with patch.object(app,'mail_ready'):
   with self.assertRaisesRegex(ValueError,'Review and approve'):app.send_one(self.a1,r)
  app.action(self.a1,'pause',{})
  app.action(self.a1,'website_review_setting',{'required':False})
  self.assertFalse(app.ws(self.a1)[1]['website_review_required'])
  self.assertFalse(app.website_draft_ready(r,True))
 def test_mode_paused_and_caps(self):
  cfg=app.ws(self.a1)[1]
  self.assertFalse(cfg['enabled'])
  self.assertEqual(cfg['daily_limit'],5)
  with self.assertRaises(ValueError):app.action(self.a1,'settings',{'config':{'daily_limit':6}})
if __name__=='__main__': unittest.main()
