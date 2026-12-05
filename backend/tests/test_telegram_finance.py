"""Financial capture uses disposable accounts and the same Web sync."""
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
from uuid import uuid4

from backend.service import Failure
from backend.telegram_worker import Poller
from backend.tests import test_telegram_pilot as pilot_tests

SENDER = pilot_tests.SENDER


class FinanceScenarios:
    def put_account(self, name, space=None, actor=None, currency='RUB'):
        record = str(uuid4())
        result, = self.backend.batch(actor or self.owner, space or self.personal, [{
            'id':str(uuid4()), 'action':'record.put', 'record_id':record, 'revision':0,
            'kind':'account', 'visibility':'private', 'audience':[],
            'data':{'name':name, 'currency':currency, 'opening_minor':0},
        }])['results']
        self.assertEqual(result['status'],'accepted')
        return record

    def test_finance_settings_require_link_and_validate_owned_personal_accounts(self):
        from backend.telegram_finance import TelegramFinance
        account = self.put_account('Fixture cash')
        family = self.workspace(self.owner, 'family')
        family_account = self.put_account('Fixture family', family)
        peer = self.put_account('Fixture peer', self.other_personal, self.other)
        finance = TelegramFinance(self.pilot)
        actor = self.authorized_actor(self.owner)
        body = {'enabled':True, 'mode':'quick', 'automatic':True, 'default_account':account,
                'payment_accounts':{account:'cash'}}
        with self.assertRaises(Failure):
            finance.settings(actor, body)
        self.link()
        self.assertFalse(finance.settings(actor)['enabled'])
        for foreign in (family_account, peer):
            with self.assertRaises(Failure):
                finance.settings(actor, {**body,'default_account':foreign})
            with self.assertRaises(Failure):
                finance.settings(actor, {**body,'payment_accounts':{foreign:'card'}})
        preferences = finance.settings(actor, body)
        self.assertTrue(preferences['automatic'])
        self.assertEqual({value['id'] for value in preferences['accounts']},{account})
        self.pilot.disconnect(actor)
        self.link(number=3)
        self.assertFalse(finance.settings(actor)['enabled'])

    def test_finance_sync_autowrite_requires_explicit_currency_and_valid_account(self):
        from backend.telegram_finance import TelegramFinance
        account = self.put_account('Fixture cash')
        self.link()
        actor = self.authorized_actor(self.owner)
        finance = TelegramFinance(self.pilot)
        finance.settings(actor, {'enabled':True,'mode':'quick','automatic':True,
                                 'default_account':account,'payment_accounts':{account:'cash'}})
        update = self.update(2,'Кофе 300,01 ₽')
        self.assertEqual(self.pilot.process(update).kind,'finance_saved')
        self.assertEqual(self.pilot.process({**update,'update_id':45}).kind,'finance_saved')
        records = self.request(self.owner,'sync',query='workspace='+self.personal)[1]['records']
        entries = [r for r in records if r['kind']=='transaction' and not r['deleted']]
        self.assertEqual(len(entries),1)
        self.assertEqual(entries[0]['data']['amount_minor'],30001)
        self.assertEqual(entries[0]['data']['account_id'],account)
        self.assertEqual(entries[0]['visibility'],'private')

    def test_quick_payment_hint_requires_matching_account_and_confirmation(self):
        card = self.put_account('Fixture card')
        wallet = self.put_account('Fixture wallet')
        cash_box = self.put_account('Fixture cash box')
        dollar = self.put_account('Fixture USD wallet', currency='USD')
        self.link()
        self.pilot.finance.settings(self.authorized_actor(self.owner), {
            'enabled':True, 'mode':'quick', 'automatic':True, 'default_account':card,
            'payment_accounts':{card:'card', wallet:'cash', cash_box:'cash', dollar:'cash'},
        })
        reply = self.pilot.process(self.update(2,'−350 рублей наличными'))
        self.assertEqual(reply.kind,'finance_draft')
        self.assertEqual(set(dict(reply.buttons)),{'Fixture wallet','Fixture cash box','Отменить'})
        self.assertEqual(self.entries(),[])
        confirmation = self.pilot.process(self.callback(3,dict(reply.buttons)['Fixture cash box']))
        self.assertIn('Расход · 350,00 RUB',confirmation.description)
        self.assertIn('Fixture cash box',confirmation.description)
        self.assertEqual(self.entries(),[])
        token = dict(confirmation.buttons)['Сохранить']
        save = self.callback(4,token)
        self.assertEqual(self.pilot.process(save).kind,'finance_saved')
        self.assertEqual(self.pilot.process(save).kind,'finance_saved')
        self.assertEqual(self.pilot.process(self.callback(5,token)).kind,'finance_expired')
        self.assertEqual([(r['data']['account_id'],r['data']['amount_minor']) for r in self.entries()],[(cash_box,35000)])

        ambiguous_direction = self.pilot.process(self.update(6,'кофе 350 рублей наличными'))
        cash_choice = self.pilot.process(self.callback(7,dict(ambiguous_direction.buttons)['Расход']))
        self.assertEqual(set(dict(cash_choice.buttons)),{'Fixture wallet','Fixture cash box','Отменить'})
        self.assertEqual(len(self.entries()),1)

        income = self.pilot.process(self.update(8,'зарплата +1.234,56 RUB наличными'))
        review_income = self.pilot.process(self.callback(9,dict(income.buttons)['Fixture wallet']))
        self.assertIn('Доход · 1 234,56 RUB',review_income.description)
        self.assertEqual(self.pilot.process(self.callback(10,dict(review_income.buttons)['Сохранить'])).kind,'finance_saved')
        saved = next(r['data'] for r in self.entries() if r['data']['kind']=='income')
        self.assertEqual((saved['account_id'],saved['amount_minor']),(wallet,123456))
        self.assertEqual(self.pilot.process(self.update(11,'−50 RUB by card')).kind,'finance_saved')
        self.assertIn((card,5000),[(r['data']['account_id'],r['data']['amount_minor']) for r in self.entries()])
        self.assertEqual(self.pilot.process(self.update(12,'−60 RUB моей зарплатной картой')).kind,'finance_saved')
        self.assertIn((card,6000),[(r['data']['account_id'],r['data']['amount_minor']) for r in self.entries()])
        self.assertEqual(self.pilot.process(self.update(13,'кофе 300 ₽')).kind,'finance_saved')
        self.assertIn((card,30000),[(r['data']['account_id'],r['data']['amount_minor']) for r in self.entries()])

    def test_quick_unresolved_payment_never_uses_default_account(self):
        card = self.put_account('Fixture card')
        wallet = self.put_account('Fixture wallet')
        self.link()
        self.pilot.finance.settings(self.authorized_actor(self.owner), {
            'enabled':True, 'mode':'quick', 'automatic':True, 'default_account':card,
            'payment_accounts':{card:'card',wallet:'cash'},
        })
        for number, text in enumerate(('−350 RUB не наличными','−350 RUB картой или наличными',
                                       '−350 RUB not by card','−350 RUB naqd emas','−350 RUB нақд эмас'),2):
            with self.subTest(text=text):
                reply = self.pilot.process(self.update(number,text))
                self.assertEqual(reply.kind,'finance_draft')
                self.assertEqual(set(dict(reply.buttons)),{'Наличные','Карта','Отменить'})
        self.assertEqual(self.entries(),[])

        unavailable = self.pilot.process(self.update(20,'−350 EUR наличными'))
        self.assertEqual(unavailable.kind,'finance_draft')
        self.assertIn('Подходящего счёта нет',unavailable.description)
        self.assertEqual(set(dict(unavailable.buttons)),{'Отменить'})
        for number, text in enumerate(('−350 наличными','−1,234 ₽ наличными','−350 ₽ и 400 ₽ наличными'),21):
            with self.subTest(text=text):
                self.assertEqual(self.pilot.process(self.update(number,text)).kind,'finance_format')
        self.assertEqual(self.entries(),[])

    def assert_payment_needs_choice_and_confirmation(self, wording, currency='RUB'):
        card = self.put_account('Fixture default card', currency=currency)
        wallet = self.put_account('Fixture cash wallet', currency=currency)
        self.link()
        self.pilot.finance.settings(self.authorized_actor(self.owner), {
            'enabled': True, 'mode': 'quick', 'automatic': True, 'default_account': card,
            'payment_accounts': {card: 'card', wallet: 'cash'},
        })

        def default_account():
            snapshot = self.request(self.owner, 'sync', query='workspace=' + self.personal)[1]['records']
            return next(record for record in snapshot if record['id'] == card)

        self.assertEqual(self.pilot.process(self.update(2, f'−50 {currency} by card')).kind, 'finance_saved')
        original, = self.entries()
        self.assertEqual(original['data']['account_id'], card)
        before = default_account()
        update = self.update(3, f'−350 {currency} {wording}')
        payment = self.pilot.process(update)
        automatic_entries = [entry for entry in self.entries() if entry['id'] != original['id']]
        observed = (payment.kind, len(automatic_entries),
                    sum(entry['data']['account_id'] == card for entry in automatic_entries))
        self.assertEqual(observed, ('finance_draft', 0, 0), 'Reply, operation count, default card writes')
        self.assertEqual(set(dict(payment.buttons)), {'Наличные', 'Карта', 'Отменить'})

        choose_cash = self.callback(4, dict(payment.buttons)['Наличные'])
        accounts = self.pilot.process(choose_cash)
        self.assertEqual(set(dict(accounts.buttons)), {'Fixture cash wallet', 'Отменить'})
        self.assertEqual(self.entries(), [original])
        choose_wallet = self.callback(5, dict(accounts.buttons)['Fixture cash wallet'])
        preview = self.pilot.process(choose_wallet)
        self.assertIn(f'Расход · 350,00 {currency}', preview.description)
        self.assertIn('Fixture cash wallet', preview.description)
        self.assertEqual(self.entries(), [original])

        save = self.callback(6, dict(preview.buttons)['Сохранить'])
        self.assertEqual(self.pilot.process(save).kind, 'finance_saved')
        self.assertEqual(self.pilot.process(update).kind, 'finance_expired')
        self.assertEqual(self.pilot.process(save).kind, 'finance_saved')
        entries = self.entries()
        self.assertIn(original, entries)
        entry, = (record for record in entries if record['id'] != original['id'])
        data = entry['data']
        self.assertEqual((data['kind'], data['currency'], data['amount_minor'], data['account_id']),
                         ('expense', currency, 35000, wallet))
        self.assertEqual(default_account(), before)

    def test_quick_auto_waits_when_bank_card_is_negated(self):
        self.assert_payment_needs_choice_and_confirmation('не банковской картой')

    def test_quick_auto_waits_when_my_bank_card_is_negated(self):
        self.assert_payment_needs_choice_and_confirmation('не моей банковской картой')

    def test_quick_auto_waits_when_my_payroll_card_is_negated(self):
        self.assert_payment_needs_choice_and_confirmation('не моей зарплатной картой')

    def test_quick_auto_waits_when_own_personal_card_is_negated(self):
        self.assert_payment_needs_choice_and_confirmation('не своей личной картой')

    def test_quick_auto_waits_when_payment_from_my_card_is_negated(self):
        self.assert_payment_needs_choice_and_confirmation('не с моей карты')

    def test_quick_auto_waits_when_credit_card_is_negated(self):
        self.assert_payment_needs_choice_and_confirmation('не кредитной картой')

    def test_quick_auto_waits_when_without_credit_card_is_explicit(self):
        self.assert_payment_needs_choice_and_confirmation('without a credit card')

    def test_quick_auto_waits_for_contrast_between_cards(self):
        self.assert_payment_needs_choice_and_confirmation('не своей, а чужой картой')

    def test_quick_auto_waits_when_prepaid_card_is_negated(self):
        self.assert_payment_needs_choice_and_confirmation('without my prepaid card', 'EUR')

    def test_quick_auto_waits_when_uzbek_latin_possessive_card_is_negated(self):
        self.assert_payment_needs_choice_and_confirmation('kartam bilan emas', 'UZS')

    def test_quick_auto_waits_when_uzbek_cyrillic_possessive_card_is_negated(self):
        self.assert_payment_needs_choice_and_confirmation('картам билан эмас', 'UZS')

    def test_quick_auto_waits_for_uncertain_russian_account(self):
        self.assert_payment_needs_choice_and_confirmation('кажется, с резервного счёта')

    def test_quick_auto_waits_for_uncertain_english_card(self):
        self.assert_payment_needs_choice_and_confirmation('perhaps with a debit card', 'EUR')

    def test_quick_auto_waits_for_uncertain_uzbek_latin_account(self):
        self.assert_payment_needs_choice_and_confirmation('balki zaxira hisobidan', 'UZS')

    def test_quick_auto_waits_for_uncertain_uzbek_cyrillic_account(self):
        self.assert_payment_needs_choice_and_confirmation('эҳтимол захира ҳисобидан', 'UZS')

    def test_help_and_task_recovery_follow_current_finance_setting(self):
        account=self.put_account('Fixture wallet')
        self.link()
        actor=self.authorized_actor(self.owner)
        help_update=self.update(2,'/help')
        self.assertEqual(self.pilot.process(help_update).kind,'help')
        self.pilot.finance.settings(actor,{'enabled':True,'mode':'quick','default_account':account})
        api=Mock()
        poller=Poller(api,self.pilot,lambda:None)
        fresh_help=self.update(3,'/help')
        for update in (help_update,fresh_help):
            reply=self.pilot.process(update)
            self.assertEqual(reply.kind,'finance_help')
            api.reset_mock()
            poller._send(reply)
            sent, menu = (call.args for call in api.call.call_args_list)
            self.assertEqual(sent[0], 'sendMessage')
            body = sent[1]
            self.assertIn('кофе 300 ₽',body['text'])
            self.assertIn('/task Позвонить врачу',body['text'])
            button,=body['reply_markup']['inline_keyboard'][0]
            self.assertEqual(button['web_app']['url'],self.settings.site_origin+'/app?telegram=1&lang=ru')
            self.assertEqual(menu, ('setChatMenuButton', {
                'chat_id': reply.chat_id, 'menu_button': {'type': 'web_app', **button}}))

        for number,text,kind in ((4,'/task','invalid_task'),(5,'Позвонить врачу','finance_format')):
            reply=self.pilot.process(self.update(number,text))
            self.assertEqual(reply.kind,kind)
            poller._send(reply)
            self.assertIn('/task Позвонить врачу',api.call.call_args.args[1]['text'])
            self.assertEqual(self.tasks(),[])
            self.assertEqual(self.entries(),[])

        task_update=self.update(6,'/task Позвонить врачу')
        self.assertEqual(self.pilot.process(task_update).kind,'created')
        self.assertEqual(self.pilot.process(task_update).kind,'created')
        self.assertEqual([task['data']['title'] for task in self.tasks()],['Позвонить врачу'])
        self.assertEqual(self.entries(),[])

        self.pilot.finance.settings(actor,{'enabled':False})
        reply=self.pilot.process(fresh_help)
        self.assertEqual(reply.kind,'help')
        self.assertTrue(reply.help_connected)

    def test_negation_and_previous_period_do_not_write_or_create_drafts(self):
        account = self.put_account('Fixture wallet')
        self.link()
        self.pilot.finance.settings(self.authorized_actor(self.owner), {
            'enabled':True,'mode':'quick','automatic':True,'default_account':account,
        })
        rejected = (
            'не потратил 500 ₽', 'я не получил +50 000 ₽', 'не купил кофе за 350 ₽',
            'потратил 500 ₽ на прошлой неделе', 'paid 500 ₽ last month',
            'кофе не 350 ₽', 'не тратил −500 ₽', 'not paid +500 ₽',
            "I didn’t buy coffee for 350 ₽", 'Did not earn +500 ₽',
            'Qahva uchun 350 ₽ to‘lamadim', 'Qahva 350 ₽ sotib olmadim',
            'Oʻtgan oy 500 ₽ sarfladim', '500 ₽ uchun pul olmadim',
        )
        for number, message in enumerate(rejected, 2):
            with self.subTest(message=message):
                self.assertEqual(self.pilot.process(self.update(number,message)).kind,'finance_format')
        self.assertEqual(self.entries(),[])
        self.assertEqual(self.tasks(),[])
        with self.backend.connect() as db:
            self.assertIsNone(db.execute('SELECT 1 FROM telegram_finance_drafts').fetchone())
        self.assertEqual(self.pilot.process(self.update(40,'−350')).kind,'finance_draft')
        self.assertEqual(self.pilot.process(self.update(41,'кофе 300 ₽')).kind,'finance_saved')
        self.assertEqual([r['data']['amount_minor'] for r in self.entries()],[30000])

    def test_preview_send_checks_current_binding_and_finance_consent(self):
        from types import SimpleNamespace

        account = self.put_account('Synthetic wallet')
        self.link()
        actor = self.authorized_actor(self.owner)
        settings = {'enabled':True,'mode':'quick','automatic':False,'default_account':account}
        calls = []
        poller = Poller(SimpleNamespace(call=lambda *args:calls.append(args)),self.pilot,lambda:None)
        self.pilot.finance.settings(actor,settings)
        response = self.pilot.process(self.update(2,'кофе 300 ₽'))
        self.assertIn('Synthetic wallet',response.description)
        poller._send(response)
        self.assertEqual(len(calls),1)
        self.assertIn('Synthetic wallet',calls[0][1]['text'])
        calls.clear()
        self.pilot.finance.settings(actor,{'enabled':False})
        poller._send(response)
        self.assertEqual(calls,[])
        self.pilot.finance.settings(actor,settings)
        response = self.pilot.process(self.update(3,'кофе 400 ₽'))
        self.assertIn('Synthetic wallet',response.description)
        self.assertEqual(self.request(self.owner,'telegram/disconnect','POST')[0],200)
        poller._send(response)
        self.assertEqual(calls,[])
        self.link(number=4)
        self.pilot.finance.settings(actor,settings)
        response = self.pilot.process(self.update(5,'кофе 500 ₽'))
        self.assertIn('Synthetic wallet',response.description)
        self.assertEqual(self.pilot.process(self.update(6,'/disconnect')).kind,'disconnected')
        poller._send(response)
        self.assertEqual(calls,[])

    def callback(self, number, data, sender=SENDER, chat_type='private'):
        return {'update_id':number, 'callback_query':{
            'id':str(number), 'data':data, 'from':{'id':sender,'is_bot':False,'language_code':'en'},
            'message':{'message_id':71,'chat':{'id':sender,'type':chat_type},
                       'from':{'id':pilot_tests.BOT_ID,'is_bot':True}},
        }}

    def entries(self):
        records = self.request(self.owner,'sync',query='workspace='+self.personal)[1]['records']
        return [record for record in records if record['kind']=='transaction' and not record['deleted']]

    def test_detailed_buttons_are_actor_bound_single_use_and_write_through_sync(self):
        account = self.put_account('Fixture card')
        self.link()
        actor = self.authorized_actor(self.owner)
        body = {'enabled':True,'mode':'detailed','automatic':False,
                'default_account':account,'payment_accounts':{account:'card'}}
        self.assertEqual(self.request(self.owner,'telegram/finance','POST',body,csrf=False)[0],403)
        self.assertEqual(self.request(self.owner,'telegram/finance','POST',body)[0],200)
        reply = self.pilot.process(self.update(2,'подарок 500 ₽'))
        self.assertEqual(reply.kind,'finance_draft')
        direction = dict(reply.buttons)['Расход']
        self.assertEqual(self.entries(),[])
        self.assertIsNone(self.pilot.process(self.callback(3,direction,chat_type='group')))
        self.assertEqual(self.pilot.process(self.callback(4,direction,pilot_tests.OTHER_SENDER)).kind,'unlinked')
        category = self.pilot.process(self.callback(5,direction))
        self.assertEqual(self.pilot.process(self.callback(6,direction)).kind,'finance_expired')
        payment = self.pilot.process(self.callback(7,dict(category.buttons)['Другое']))
        pick = self.pilot.process(self.callback(8,dict(payment.buttons)['Карта']))
        confirmation = self.pilot.process(self.callback(9,dict(pick.buttons)['Fixture card']))
        self.assertIn('500,00 RUB',confirmation.description)
        self.assertEqual(self.entries(),[])
        save = dict(confirmation.buttons)['Сохранить']
        with ThreadPoolExecutor(2) as pool:
            kinds = list(pool.map(lambda n:self.pilot.process(self.callback(n,save)).kind,(10,11)))
        self.assertCountEqual(kinds,['finance_saved','finance_expired'])
        self.assertEqual(len(self.entries()),1)
        self.assertEqual(self.entries()[0]['data'],{
            'category':'other','kind':'expense','amount_minor':50000,'account_id':account,
            'currency':'RUB','date':'2027-01-15','label':'подарок',
        })
        self.assertEqual(self.pilot.finance.settings(actor)['mode'],'detailed')

    def test_inline_flow_edits_one_card_and_stale_clicks_do_not_overwrite_newer_choices(self):
        account = self.put_account('Fixture card')
        self.link()
        self.pilot.finance.settings(self.authorized_actor(self.owner), {
            'enabled': True, 'mode': 'detailed', 'default_account': account, 'payment_accounts': {account: 'card'},
        })
        api = Mock()
        poller = Poller(api, self.pilot, lambda: None)
        first = self.pilot.process(self.update(2, 'подарок 500 ₽'))
        poller._send(first)
        method, body = api.call.call_args.args
        self.assertEqual(method, 'sendMessage')
        rows = body['reply_markup']['inline_keyboard']
        self.assertEqual([[b['text'] for b in row] for row in rows], [['Расход', 'Доход'], ['Отменить']])
        choose = self.callback(3, dict(first.buttons)['Расход'])
        category = self.pilot.process(choose)
        poller._send(category)
        method, body = api.call.call_args.args
        self.assertEqual((method, body['message_id']), ('editMessageText', 71))
        self.assertEqual(body['reply_markup']['inline_keyboard'][-1][0]['text'], 'Отменить')
        self.assertTrue(all(1 <= len(row) <= 2 for row in body['reply_markup']['inline_keyboard']))
        self.assertEqual(self.pilot.process(choose), category)
        self.pilot.process(self.update(4, 'кофе 350 ₽'))
        api.reset_mock()
        poller._send(self.pilot.process(choose))
        self.assertEqual([call.args[0] for call in api.call.call_args_list], ['answerCallbackQuery'])
        self.assertIn('text', api.call.call_args.args[1])
        self.assertEqual(self.entries(), [])

    def test_extra_consent_no_record_and_revocation_cancel_pending_draft(self):
        account = self.put_account('Fixture wallet')
        self.link()
        self.assertEqual(self.pilot.process(self.update(2,'/finance 350')).kind,'finance_disabled')
        actor = self.authorized_actor(self.owner)
        self.pilot.finance.settings(actor,{'enabled':True,'mode':'quick','automatic':True,'default_account':account})
        self.assertEqual(self.pilot.process(self.update(3,'Не записывай расход 500 ₽')).kind,'finance_format')
        self.assertEqual(self.tasks(),[])
        unsigned = self.pilot.process(self.update(4,'350'))
        self.assertEqual(unsigned.kind,'finance_draft')
        self.assertIn('Доход',dict(unsigned.buttons))
        self.assertIn('Расход',dict(unsigned.buttons))
        reply = self.pilot.process(self.update(5,'−350'))
        self.assertEqual(reply.kind,'finance_draft')
        self.assertIn('Расход · 350,00 RUB',reply.description)
        save = dict(reply.buttons)['Сохранить']
        self.pilot.finance.settings(actor,{'enabled':False})
        self.assertEqual(self.pilot.process(self.callback(6,save)).kind,'finance_expired')
        self.assertEqual(self.entries(),[])

    def test_signed_direction_currency_precision_and_existing_account_recheck(self):
        account = self.put_account('Fixture yen',currency='JPY')
        self.link()
        actor = self.authorized_actor(self.owner)
        self.pilot.finance.settings(actor,{'enabled':True,'mode':'quick','automatic':True,'default_account':account})
        scenario=self.pilot.process(self.update(2,'зарплата −350 JPY'))
        self.assertEqual(scenario.kind,'finance_draft')
        self.assertIn('Расход · 350 JPY',scenario.description)
        self.assertNotIn('350,00',scenario.description)
        wrong=self.pilot.process(self.update(3,'зарплата +50 000 ₽'))
        self.assertEqual(wrong.kind,'finance_draft')
        self.assertEqual(len(wrong.buttons),1)
        self.assertEqual(self.entries(),[])
        self.assertEqual(self.pilot.process(self.update(4,'salary +350 JPY')).kind,'finance_saved')
        self.assertEqual(self.entries()[0]['data']['amount_minor'],350)


class TelegramFinanceTests(FinanceScenarios,pilot_tests.TelegramSQLiteTests):
    pass


class TelegramFinancePostgresTests(FinanceScenarios,pilot_tests.TelegramPostgresTests):
    def test_device_and_session_revocation_share_preview_delivery_lock(self):
        account = self.put_account('Synthetic wallet')
        self.link()
        self.pilot.finance.settings(self.authorized_actor(self.owner), {
            'enabled':True,'mode':'quick','automatic':False,'default_account':account,
        })
        preview = self.pilot.process(self.update(2,'кофе 300 ₽'))
        self.assertEqual(preview.kind,'finance_draft')
        self.assertIn('Synthetic wallet',preview.description)

        with self.backend.delivery_transaction(self.owner['id']) as db:
            device = self.pilot._link_for_sender(db,SENDER)['device_id']
            requests = (
                ('devices/revoke',{'device_id':device,'password':pilot_tests.PASSWORD}),
                ('logout-all',{'password':pilot_tests.PASSWORD}),
                ('logout',{}),
            )
            for action,body in requests:
                with self.subTest(action=action):
                    self.assertEqual(self.request(self.owner,action,'POST',body),
                                     (409,{'error':'privacy_delivery_busy'}))
            self.assertIsNotNone(self.pilot._link_for_sender(db,SENDER))

        action, body = requests[0]
        self.assertEqual(self.request(self.owner,action,'POST',body),(200,{'revoked':True}))
        sent = []
        self.pilot.send_finance_preview(preview,sent.append)
        self.assertEqual(sent,[])
