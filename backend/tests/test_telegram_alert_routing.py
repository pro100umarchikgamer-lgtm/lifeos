"""Synthetic scheduler coverage for Telegram delivery independently of Web Push."""
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from backend.budget_inbox import BudgetInbox
from backend.inbox import Inbox
from backend.telegram_worker import TransportError
from backend.tests import test_telegram_pilot as pilot_tests
from backend.web_push import WebPush


class RoutingScenarios:
    def record(self, kind, data):
        rid = str(uuid4())
        receipt, = self.backend.batch(self.owner,self.personal,[{
            'id':str(uuid4()),'record_id':rid,'action':'record.put','kind':kind,'revision':0,
            'visibility':'private','audience':[],'data':data}])['results']
        self.assertEqual(receipt['status'],'accepted')
        return rid

    def routes(self, *, opt_in=True, tasks='telegram', calendar='telegram', finances='telegram'):
        body = {'telegram_opt_in':opt_in,'routes':{'tasks':tasks,'calendar':calendar,'finances':finances}}
        return self.request(self.owner,'telegram/alert-routes','POST',body)

    def event(self, after):
        at = datetime.fromtimestamp(self.now+after,timezone.utc).replace(tzinfo=None).isoformat()
        return self.record('event',{'title':'Never send this title','schedule':{
            'localStart':at,'timezone':'UTC','allDay':False,'repeat':'none','interval':1,'until':None}})

    def test_telegram_only_scheduler_and_cancellation_keep_inbox(self):
        self.assertEqual(self.routes()[0],403)
        self.link()
        self.assertFalse(self.request(self.owner,'telegram/alert-routes')[1]['telegram_opt_in'])
        self.assertEqual(self.routes()[0],200)
        self.event(60)
        self.now += 61
        scheduler = WebPush(self.backend)
        scheduler.scan()
        scheduler.scan()
        with self.backend.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM web_push_subscriptions').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM telegram_alert_queue').fetchone()[0],1)
        self.assertEqual(len(Inbox(self.backend).list(self.owner)['notifications']),1)
        calls = []
        def busy(*args):
            calls.append(args)
            raise TransportError('rate_limited',wait=12)
        alerts = self.pilot.alerts
        self.assertTrue(alerts.deliver(busy))
        self.assertFalse(alerts.deliver(busy))
        self.assertEqual(calls,[(pilot_tests.SENDER,'ru','calendar')])
        self.assertEqual(self.routes(calendar='off')[0],200)
        self.now += 15
        self.assertFalse(alerts.deliver(busy))
        self.assertEqual(len(Inbox(self.backend).list(self.owner)['notifications']),1)
        self.assertEqual(self.request(self.owner,'telegram/disconnect','POST')[0],200)
        self.link(number=4)
        self.assertFalse(self.request(self.owner,'telegram/alert-routes')[1]['telegram_opt_in'])

    def test_budget_source_is_scheduled_and_chat_send_is_neutral(self):
        self.link()
        self.assertEqual(self.routes(tasks='web',calendar='off',finances='telegram')[0],200)
        self.record('budget',{'name':'Never send this budget','currency':'RUB','period':'month',
                    'limit_minor':10000,'start_on':'2027-01-01','end_on':None,'rollover':'none','participants':[]})
        self.record('transaction',{'kind':'expense','currency':'RUB','amount_minor':7500,
                    'date':'2027-01-15','label':'Never send this memo','account_id':None})
        with self.backend.transaction() as db:
            BudgetInbox(self.backend).settings(db,self.owner['id'],{'budget_enabled':True,'budget_thresholds':[50,80]})
        self.now += 2
        WebPush(self.backend).scan()
        sent = []
        from backend.telegram_worker import Poller
        worker = Poller(SimpleNamespace(call=lambda method,value:sent.append((method,value))),self.pilot,lambda:None)
        self.assertTrue(self.pilot.alerts.deliver(worker._send_alert))
        self.assertFalse(self.pilot.alerts.deliver(worker._send_alert))
        self.assertEqual(sent[0][0],'sendMessage')
        self.assertEqual(sent[0][1]['chat_id'],pilot_tests.SENDER)
        self.assertIn(self.settings.site_origin+'/app',sent[0][1]['text'])
        self.assertNotIn('Never send',repr(sent))
        self.assertNotIn('7500',repr(sent))
        self.assertEqual(len(Inbox(self.backend).list(self.owner)['notifications']),1)

    def test_both_channels_share_one_history_source(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from backend.web_push import b64

        self.link()
        self.assertEqual(self.routes(calendar='both')[0],200)
        raw_cookie = self.credentials[self.owner['id']][0].split('=',1)[1]
        web_actor = self.web.account(raw_cookie,'telegram-fixture')
        receiver = ec.generate_private_key(ec.SECP256R1()).public_key()
        subscription = {
            'endpoint':'https://fcm.googleapis.com/fcm/send/synthetic-telegram-routing',
            'keys':{'p256dh':b64(receiver.public_bytes(serialization.Encoding.X962,
                                                           serialization.PublicFormat.UncompressedPoint)),
                    'auth':b64(b'x'*16)},
        }
        sent=[]
        scheduler=WebPush(self.backend,transport=lambda *args:sent.append(args) or 201)
        scheduler.prepare(web_actor)
        scheduler.subscribe(web_actor,{'subscription':subscription,'timezone':'UTC','lead_minutes':15})
        self.event(16*60)
        self.now+=16*60+1
        self.assertTrue(scheduler.tick())
        self.assertEqual(len(sent),1)
        telegram=[]
        self.assertTrue(self.pilot.alerts.deliver(lambda *args:telegram.append(args)))
        self.assertEqual(telegram,[(pilot_tests.SENDER,'ru','calendar')])
        self.assertEqual(len(Inbox(self.backend).list(self.owner)['notifications']),1)

    def test_task_route_rechecks_task_on_delivery(self):
        from backend.task_reminders import TaskReminders

        self.link()
        self.assertEqual(self.routes(calendar='off',finances='off')[0],200)
        task = self.record('task',{'title':'Never send this task','completed':0,'assignment':'any',
                                    'assignees':[],'review':0})
        at = datetime.fromtimestamp(self.now+30,timezone.utc).replace(tzinfo=None).isoformat()
        TaskReminders(self.backend).save(self.owner,{'workspace_id':self.personal,'task_id':task,
            'revision':0,'reminder':True,'schedule':{'localStart':at,'timezone':'UTC','allDay':False,
                                                   'repeat':'none','interval':1,'until':None}})
        self.now+=31
        scheduler = WebPush(self.backend)
        scheduler.scan()
        with self.backend.transaction() as db:
            queued = db.execute('SELECT category FROM telegram_alert_queue').fetchone()
            self.assertEqual(queued['category'],'tasks')
        TaskReminders(self.backend).save(self.owner,{'workspace_id':self.personal,'task_id':task,
            'revision':1,'reminder':False,'schedule':None})
        sent=[]
        self.assertTrue(self.pilot.alerts.deliver(lambda *args:sent.append(args)))
        self.assertEqual(sent,[])
        self.assertEqual(len(Inbox(self.backend).list(self.owner)['notifications']),1)


class TelegramRoutingTests(RoutingScenarios,pilot_tests.TelegramSQLiteTests):
    pass


class TelegramRoutingPostgresTests(RoutingScenarios,pilot_tests.TelegramPostgresTests):
    pass
