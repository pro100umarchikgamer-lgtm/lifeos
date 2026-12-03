"""Synthetic scheduler coverage for Telegram delivery independently of Web Push."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4
from zoneinfo import ZoneInfo

from backend.budget_inbox import BudgetInbox
from backend.inbox import Inbox
from backend.telegram_worker import Poller, TransportError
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

    def routes(self, *, opt_in=True, tasks='telegram', calendar='telegram', finances='telegram', **preferences):
        body = {'telegram_opt_in':opt_in,'routes':{'tasks':tasks,'calendar':calendar,'finances':finances},**preferences}
        return self.request(self.owner,'telegram/alert-routes','POST',body)

    def event(self, after, device_zone=None):
        at = datetime.fromtimestamp(self.now+after,device_zone or timezone.utc).replace(tzinfo=None).isoformat()
        return self.record('event',{'title':'Never send this title','schedule':{
            'localStart':at,'timezone':'device' if device_zone else 'UTC','allDay':False,'repeat':'none','interval':1,'until':None}})

    def test_explicit_telegram_test_respects_account_routes_and_sends_only_generic_copy(self):
        path = 'telegram/alert-test'
        self.assertEqual(self.request(None,path,'POST')[0],401)
        self.assertEqual(self.request(self.owner,path,'POST',csrf=False)[0],403)
        self.assertEqual(self.request(self.owner,path,'POST',origin='https://other.test')[0],403)
        self.assertEqual(self.request(self.owner,path,'POST',{'chat_id':pilot_tests.OTHER_SENDER})[0],400)
        self.assertEqual(self.request(self.owner,path,'POST',query='chat_id=')[0],400)
        self.assertEqual(self.request(self.owner,path,'POST')[1],{'error':'telegram_not_linked'})
        self.link()
        self.assertEqual(self.request(self.owner,path,'POST')[1],{'error':'telegram_test_requires_route'})
        self.assertEqual(self.routes(tasks='web',calendar='off',finances='off')[0],200)
        self.assertEqual(self.request(self.owner,path,'POST')[1],{'error':'telegram_test_requires_route'})
        self.assertIsNone(self.job())
        self.assertEqual(self.routes(tasks='web',calendar='off',finances='both')[0],200)
        self.assertEqual(self.request(self.owner,path,'POST'),(200,{'state':'queued'}))
        self.assertEqual(self.request(self.owner,path,'POST')[0],429)
        self.assertEqual(self.request(self.other,path,'POST')[1],{'error':'telegram_not_linked'})
        self.assertEqual(self.job()['category'],'finances')

        sent = []
        fake_api = SimpleNamespace(call=lambda method, body:sent.append((method,body)))
        worker = Poller(fake_api,self.pilot,lambda:None)
        self.assertTrue(self.pilot.alerts.deliver(worker._send_alert))
        self.assertFalse(self.pilot.alerts.deliver(worker._send_alert))
        self.assertEqual(sent,[('sendMessage',{
            'chat_id':pilot_tests.SENDER,'text':'ULADIM · Проверка уведомлений',
            'link_preview_options':{'is_disabled':True},
        })])
        self.assertEqual(Inbox(self.backend).list(self.owner)['notifications'],[])

    def test_telegram_test_is_cancelled_on_preference_change_and_keeps_cooldown(self):
        path = 'telegram/alert-test'
        self.link()
        self.assertEqual(self.routes(tasks='telegram',calendar='off',finances='off')[0],200)
        self.assertEqual(self.request(self.owner,path,'POST')[0],200)
        self.assertEqual(self.routes(tasks='web',calendar='telegram',finances='off')[0],200)
        self.assertEqual(self.job()['state'],'cancelled')
        self.assertEqual(self.routes(opt_in=False,tasks='web',calendar='telegram',finances='off')[0],200)
        self.assertEqual(self.routes()[0],200)
        self.assertEqual(self.request(self.owner,path,'POST')[0],429)
        self.now += 60
        self.assertEqual(self.request(self.owner,path,'POST')[0],200)
        self.assertEqual(self.request(self.owner,'telegram/disconnect','POST')[0],200)
        self.link(number=3)
        self.assertEqual(self.routes()[0],200)
        self.assertEqual(self.request(self.owner,path,'POST')[0],429)
        self.assertFalse(self.pilot.alerts.deliver(lambda *_: self.fail('Revoked chat must not receive the test')))

    def test_telegram_only_scheduler_and_cancellation_keep_inbox(self):
        self.assertEqual(self.routes()[0],403)
        self.link()
        initial = self.request(self.owner,'telegram/alert-routes')[1]
        self.assertFalse(initial['telegram_opt_in'])
        self.assertIsNone(initial['telegram_calendar_lead_minutes'])
        self.assertEqual(self.routes()[0],200)
        self.event(60)
        scheduler = WebPush(self.backend)
        self.now += 59
        scheduler.scan()
        self.assertIsNone(self.job())
        self.now += 2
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

    def test_inactive_telegram_routes_preserve_preferences_without_fallback(self):
        path = 'telegram/alert-routes'
        settings = {'tasks':'web','calendar':'telegram','finances':'both'}
        inactive = (409,{'error':'telegram_route_inactive'})
        self.assertEqual(self.routes(opt_in=False,**settings),inactive)
        self.assertEqual(self.request(self.owner,path)[1]['routes'],
                         {'tasks':'web','calendar':'web','finances':'off'})

        self.link()
        self.assertEqual(self.routes(opt_in=False,**settings),inactive)
        self.assertEqual(self.routes(**settings)[1]['routes'],settings)
        self.assertFalse(self.routes(opt_in=False,**settings)[1]['telegram_opt_in'])
        self.assertEqual(self.request(self.owner,'telegram/disconnect','POST')[0],200)
        paused = self.request(self.owner,path)[1]
        self.assertEqual(paused['routes'],settings)
        self.assertFalse(paused['telegram_linked'])
        self.assertFalse(paused['telegram_opt_in'])

        # A browser preference can still be edited while Telegram is paused.
        self.assertEqual(self.routes(opt_in=False,**{**settings,'tasks':'off'})[0],200)
        self.assertEqual(self.routes(opt_in=False,**{**settings,'calendar':'both'}),inactive)
        self.event(60)
        web_calls = []
        scheduler = WebPush(self.backend,transport=lambda *args: web_calls.append(args) or 201)
        self.subscribe_browser(scheduler)
        self.now += 61
        scheduler.scan()
        scheduler.tick()
        self.assertEqual(web_calls,[])
        self.assertIsNone(self.job())
        self.assertEqual(len(Inbox(self.backend).list(self.owner)['notifications']),1)

        self.link(number=3)
        self.assertFalse(self.request(self.owner,path)[1]['telegram_opt_in'])
        self.assertTrue(self.routes(**settings)[1]['telegram_opt_in'])

    def test_calendar_lead_setting_validates_preserves_omission_and_supports_reset(self):
        self.link()
        for value in (False, 1, -5, '30', 5.0):
            with self.subTest(value=value):
                self.assertEqual(self.routes(telegram_calendar_lead_minutes=value)[0],400)
        status, saved = self.routes(telegram_calendar_lead_minutes=30)
        self.assertEqual(status,200)
        self.assertEqual(saved['telegram_calendar_lead_minutes'],30)
        self.assertEqual(self.routes()[1]['telegram_calendar_lead_minutes'],30)
        self.assertEqual(self.routes(telegram_calendar_lead_minutes=0)[1]['telegram_calendar_lead_minutes'],0)
        self.assertIsNone(self.routes(telegram_calendar_lead_minutes=None)[1]['telegram_calendar_lead_minutes'])
        self.assertIsNone(self.request(self.owner,'telegram/alert-routes')[1]['telegram_calendar_lead_minutes'])

    def test_telegram_only_calendar_sends_at_configured_lead(self):
        self.link()
        self.assertEqual(self.routes(telegram_calendar_lead_minutes=30)[0],200)
        start = self.now + 31*60
        self.event(start-self.now)
        scheduler = WebPush(self.backend)
        self.now += 59
        scheduler.scan()
        self.assertIsNone(self.job())
        self.now += 1
        scheduler.scan()
        self.assertEqual(self.job()['occurrence'],start)
        self.assertEqual(self.job()['next_attempt'],start-30*60)
        telegram = []
        self.assertTrue(self.pilot.alerts.deliver(lambda *args:telegram.append(args)))
        self.now = start
        scheduler.scan()
        self.assertFalse(self.pilot.alerts.deliver(lambda *args:telegram.append(args)))
        self.assertEqual(telegram,[(pilot_tests.SENDER,'ru','calendar')])
        self.assertEqual(len(Inbox(self.backend).list(self.owner)['notifications']),1)

    def test_all_day_telegram_uses_nine_in_account_timezone_at_any_lead(self):
        self.link()
        initial = self.request(self.owner,'telegram/alert-routes')[1]
        self.assertIsNone(initial['inbox_timezone'])
        zone = ZoneInfo('Asia/Tashkent')
        self.assertEqual(self.routes(device_timezone='not/a/timezone')[0],400)
        self.assertIsNone(self.request(self.owner,'telegram/alert-routes')[1]['inbox_timezone'])
        status, saved = self.routes(telegram_calendar_lead_minutes=60,device_timezone=zone.key)
        self.assertEqual(status,200)
        self.assertEqual(saved['inbox_timezone'],zone.key)
        self.assertIsNone(saved['browser_calendar_timezone'])
        next_day = datetime.fromtimestamp(self.now,zone).date() + timedelta(days=1)
        start = int(datetime.fromisoformat(next_day.isoformat()).replace(hour=9,tzinfo=zone).timestamp())
        self.record('event',{'title':'An all-day event','schedule':{
            'localStart':next_day.isoformat(),'timezone':'UTC','allDay':True,'repeat':'none','interval':1,'until':None}})
        scheduler = WebPush(self.backend)
        self.now = start - 60*60
        scheduler.scan()
        self.assertIsNone(self.job())
        self.now = start
        scheduler.scan()
        self.assertEqual(self.job()['occurrence'],start)
        self.assertEqual(self.job()['next_attempt'],start)

    def test_alert_settings_preserve_existing_inbox_timezone(self):
        self.link()
        Inbox(self.backend).settings(self.owner,{'timezone':'Asia/Tashkent'})
        status, saved = self.routes(device_timezone='Europe/Moscow')
        self.assertEqual(status,200)
        self.assertEqual(saved['inbox_timezone'],'Asia/Tashkent')
        self.assertEqual(Inbox(self.backend).settings(self.owner)['timezone'],'Asia/Tashkent')

    def test_configured_lead_does_not_send_a_reminder_due_before_consent(self):
        self.link()
        self.assertEqual(self.routes(opt_in=False,tasks='web',calendar='web',finances='off',
                                     telegram_calendar_lead_minutes=5)[0],200)
        self.event(6*60)
        self.now += 61
        self.assertEqual(self.routes()[0],200)
        WebPush(self.backend).scan()
        self.assertIsNone(self.job())

    def budget(self):
        return self.record('budget',{'name':'Never send this budget','currency':'RUB','period':'month',
                   'limit_minor':10000,'start_on':'2027-01-01','end_on':None,'rollover':'none','participants':[]})

    def expense(self, amount):
        return self.record('transaction',{'kind':'expense','currency':'RUB','amount_minor':amount,
                   'date':'2027-01-15','label':'Never send this memo','account_id':None})

    def thresholds(self, thresholds, enabled=True):
        with self.backend.transaction() as db:
            BudgetInbox(self.backend).settings(db,self.owner['id'],{
                'budget_enabled':enabled,'budget_thresholds':thresholds,
            })

    def job(self):
        with self.backend.connect() as db:
            return db.execute('SELECT * FROM telegram_alert_queue ORDER BY next_attempt DESC LIMIT 1').fetchone()

    def subscribe_browser(self, scheduler, timezone='UTC'):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from backend.web_push import b64

        raw_cookie = self.credentials[self.owner['id']][0].split('=',1)[1]
        actor = self.web.account(raw_cookie,'telegram-fixture')
        receiver = ec.generate_private_key(ec.SECP256R1()).public_key()
        subscription = {
            'endpoint':'https://fcm.googleapis.com/fcm/send/synthetic-telegram-routing',
            'keys':{'p256dh':b64(receiver.public_bytes(serialization.Encoding.X962,
                                                           serialization.PublicFormat.UncompressedPoint)),
                    'auth':b64(b'x'*16)},
        }
        scheduler.subscribe(actor,{'subscription':subscription,'timezone':timezone,'lead_minutes':15})

    def test_budget_enable_baselines_history_and_only_new_threshold_notifies(self):
        self.link()
        self.budget()
        self.expense(7500)
        self.thresholds([50,80])
        self.assertEqual(self.routes()[0],200)
        self.assertIsNone(self.job())
        self.assertEqual(len(Inbox(self.backend).list(self.owner)['notifications']),1)
        self.expense(1000)
        self.now += 301
        WebPush(self.backend).scan()
        self.assertTrue(self.job()['source_id'].endswith(':80'))
        sent=[]
        self.assertTrue(self.pilot.alerts.deliver(lambda *args:sent.append(args)))
        self.assertEqual(len(sent),1)

    def test_budget_off_then_on_baselines_at_enable(self):
        self.link()
        self.assertEqual(self.routes()[0],200)
        self.budget()
        self.expense(7500)
        self.thresholds([50,80])
        self.now += 301
        WebPush(self.backend).scan()
        self.assertIsNone(self.job())

    def test_budget_removed_threshold_or_erased_expense_cancels_queued_delivery(self):
        from backend.record_erasure import erase_in

        self.link()
        self.assertEqual(self.routes()[0],200)
        self.thresholds([50])
        self.budget()
        expense = self.expense(7500)
        self.now += 1
        WebPush(self.backend).scan()
        self.assertEqual(self.job()['state'],'queued')
        self.thresholds([80])
        sent=[]
        self.assertTrue(self.pilot.alerts.deliver(lambda *args:sent.append(args)))
        self.assertEqual(self.job()['state'],'cancelled')
        self.assertEqual(sent,[])
        self.thresholds([50,70])
        self.now += 301
        WebPush(self.backend).scan()
        self.assertEqual(self.job()['state'],'queued')
        with self.backend.transaction() as db:
            erase_in(self.backend,db,expense,self.now)
        self.assertTrue(self.pilot.alerts.deliver(lambda *args:sent.append(args)))
        self.assertEqual(self.job()['state'],'cancelled')
        self.assertEqual(sent,[])

    def test_browser_budget_push_rechecks_current_threshold_before_send(self):
        self.link()
        self.assertEqual(self.routes(finances='web')[0],200)
        self.thresholds([50])
        self.budget()
        self.expense(7500)
        sent = []
        scheduler = WebPush(self.backend,transport=lambda *args:sent.append(True) or 201)
        self.subscribe_browser(scheduler)
        self.now += 1
        scheduler.scan()
        with self.backend.connect() as db:
            self.assertEqual(db.execute('SELECT state FROM web_push_deliveries').fetchone()['state'],'queued')
        self.thresholds([80])
        self.assertTrue(scheduler.tick())
        self.assertEqual(sent,[])
        with self.backend.connect() as db:
            job = db.execute('SELECT state,error_code FROM web_push_deliveries').fetchone()
        self.assertEqual((job['state'],job['error_code']),('cancelled','event_changed'))

    def test_durable_claim_survives_unknown_send_and_erasure_clears_job(self):
        from backend.record_erasure import erase_in

        self.link()
        self.assertEqual(self.routes()[0],200)
        self.thresholds([50])
        budget = self.budget()
        self.expense(7500)
        self.now += 1
        WebPush(self.backend).scan()
        calls = []
        def connection_lost(*args):
            calls.append(args)
            # A separate database connection sees the claim before provider I/O.
            self.assertEqual(self.job()['attempts'],1)
            self.assertNotEqual(self.job()['state'],'queued')
            raise TransportError('network_or_protocol')
        self.assertTrue(self.pilot.alerts.deliver(connection_lost))
        self.now += 600
        self.assertFalse(self.pilot.alerts.deliver(connection_lost))
        self.assertEqual(len(calls),1)
        with self.backend.transaction() as db:
            erase_in(self.backend,db,budget,self.now)
        self.assertIsNone(self.job())

    def test_confirmed_rate_limit_retries_once_scheduled_within_original_expiry(self):
        self.link()
        self.assertEqual(self.routes()[0],200)
        self.event(60)
        self.now += 61
        WebPush(self.backend).scan()
        expiry = self.job()['expires_at']
        attempts = []
        def send(*args):
            attempts.append(args)
            if len(attempts)==1:
                raise TransportError('rate_limited',wait=12)
        self.assertTrue(self.pilot.alerts.deliver(send))
        self.assertEqual(self.job()['state'],'queued')
        self.assertEqual(self.job()['expires_at'],expiry)
        self.assertFalse(self.pilot.alerts.deliver(send))
        self.now += 12
        self.assertTrue(self.pilot.alerts.deliver(send))
        self.assertEqual(self.job()['state'],'sent')
        self.assertEqual(self.job()['attempts'],2)
        self.assertFalse(self.pilot.alerts.deliver(send))

    def test_rate_limit_does_not_reschedule_past_expiry(self):
        self.link()
        self.assertEqual(self.routes()[0],200)
        self.event(60)
        self.now += 61
        WebPush(self.backend).scan()
        expiry = self.job()['expires_at']
        self.now = expiry - 5
        def rate_limit(*args):
            raise TransportError('rate_limited',wait=6)
        self.assertTrue(self.pilot.alerts.deliver(rate_limit))
        self.assertEqual(self.job()['expires_at'],expiry)
        self.assertNotEqual(self.job()['state'],'queued')
        self.assertFalse(self.pilot.alerts.deliver(rate_limit))

    def test_budget_source_is_scheduled_and_chat_send_is_neutral(self):
        self.link()
        self.assertEqual(self.routes(tasks='web',calendar='off',finances='telegram')[0],200)
        self.thresholds([50,80])
        self.budget()
        self.expense(7500)
        self.now += 2
        WebPush(self.backend).scan()
        sent = []
        worker = Poller(SimpleNamespace(call=lambda method,value:sent.append((method,value))),self.pilot,lambda:None)
        self.assertTrue(self.pilot.alerts.deliver(worker._send_alert))
        self.assertFalse(self.pilot.alerts.deliver(worker._send_alert))
        self.assertEqual(sent[0][0],'sendMessage')
        self.assertEqual(sent[0][1]['chat_id'],pilot_tests.SENDER)
        self.assertNotIn(self.settings.site_origin,sent[0][1]['text'])
        self.assertEqual(sent[0][1]['reply_markup'],{'inline_keyboard':[[{
            'text':'Открыть бюджеты',
            'web_app':{'url':self.settings.site_origin+'/app?telegram=1&lang=ru&view=money&section=budgets'},
        }]]})
        self.assertNotIn('Never send',repr(sent))
        self.assertNotIn('7500',repr(sent))
        self.assertEqual(len(Inbox(self.backend).list(self.owner)['notifications']),1)

    def test_task_and_calendar_alerts_use_localized_mini_app_buttons(self):
        sent = []
        worker = Poller(SimpleNamespace(call=lambda *payload:sent.append(payload)),self.pilot,lambda:None)
        cases = (
            ('tasks','uz-Latn','uz-Latn','Vazifalarni ochish'),
            ('calendar','unknown','en','Open calendar'),
        )
        for category,locale,language,label in cases:
            with self.subTest(category=category):
                worker._send_alert(pilot_tests.SENDER,locale,category)
                method,body = sent[-1]
                self.assertEqual(method,'sendMessage')
                self.assertEqual(body['chat_id'],pilot_tests.SENDER)
                self.assertNotIn(self.settings.site_origin,body['text'])
                self.assertEqual(body['reply_markup'],{'inline_keyboard':[[{
                    'text':label,
                    'web_app':{'url':self.settings.site_origin+f'/app?telegram=1&lang={language}&view={category}'},
                }]]})

    def test_both_channels_share_one_history_source(self):
        self.link()
        self.assertEqual(self.routes(calendar='both')[0],200)
        sent=[]
        scheduler=WebPush(self.backend,transport=lambda *args:sent.append(args) or 201)
        self.subscribe_browser(scheduler,timezone='Asia/Tashkent')
        settings = self.request(self.owner,'telegram/alert-routes')[1]
        self.assertEqual(settings['inbox_timezone'],'UTC')
        self.assertEqual(settings['browser_calendar_timezone'],'Asia/Tashkent')
        self.event(16*60,device_zone=ZoneInfo('Asia/Tashkent'))
        self.now+=61
        self.assertTrue(scheduler.tick())
        self.assertEqual(len(sent),1)
        telegram=[]
        self.assertTrue(self.pilot.alerts.deliver(lambda *args:telegram.append(args)))
        self.assertEqual(telegram,[(pilot_tests.SENDER,'ru','calendar')])
        self.assertEqual(len(Inbox(self.backend).list(self.owner)['notifications']),1)

    def test_both_without_browser_falls_back_to_start_in_inbox_timezone(self):
        self.link()
        zone = ZoneInfo('Europe/Moscow')
        status, saved = self.routes(calendar='both',device_timezone=zone.key)
        self.assertEqual(status,200)
        self.assertIsNone(saved['browser_calendar_timezone'])
        self.assertEqual(saved['inbox_timezone'],zone.key)
        start = self.now + 16*60
        self.event(start-self.now,device_zone=zone)
        scheduler = WebPush(self.backend)
        self.now = start - 15*60
        scheduler.scan()
        self.assertIsNone(self.job())
        self.now = start
        scheduler.scan()
        self.assertEqual(self.job()['occurrence'],start)
        self.assertEqual(self.job()['next_attempt'],start)

    def assert_independent_calendar_leads(self, telegram_lead):
        self.link()
        self.assertEqual(self.routes(calendar='both',telegram_calendar_lead_minutes=telegram_lead)[0],200)
        zone = ZoneInfo('Asia/Tashkent')
        browser, telegram = [], []
        scheduler = WebPush(self.backend,transport=lambda *args:browser.append(args) or 201)
        self.subscribe_browser(scheduler,timezone=zone.key)
        start = self.now + 31*60
        self.event(start-self.now,device_zone=zone)
        send_telegram = lambda *args:telegram.append(args)
        first, second = sorted((start-15*60,start-telegram_lead*60))
        self.now = first
        self.assertEqual(scheduler.tick(),telegram_lead<15)
        self.assertEqual(self.pilot.alerts.deliver(send_telegram),telegram_lead>15)
        self.assertEqual(len(Inbox(self.backend).list(self.owner)['notifications']),1)
        self.now = second
        self.assertEqual(scheduler.tick(),telegram_lead>15)
        self.assertEqual(self.pilot.alerts.deliver(send_telegram),telegram_lead<15)
        self.now = start
        scheduler.scan()
        self.assertFalse(scheduler.tick())
        self.assertFalse(self.pilot.alerts.deliver(send_telegram))
        self.assertEqual(len(browser),1)
        self.assertEqual(telegram,[(pilot_tests.SENDER,'ru','calendar')])
        self.assertEqual(len(Inbox(self.backend).list(self.owner)['notifications']),1)
        with self.backend.connect() as db:
            browser_occurrences = db.execute('SELECT occurrence_at FROM web_push_deliveries').fetchall()
            telegram_occurrences = db.execute('SELECT occurrence FROM telegram_alert_queue').fetchall()
            self.assertEqual([row[0] for row in browser_occurrences],[start])
            self.assertEqual([row[0] for row in telegram_occurrences],[start])

    def test_telegram_can_remind_before_browser_without_a_second_history_entry(self):
        self.assert_independent_calendar_leads(30)

    def test_browser_can_remind_before_telegram_without_a_second_history_entry(self):
        self.assert_independent_calendar_leads(5)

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
