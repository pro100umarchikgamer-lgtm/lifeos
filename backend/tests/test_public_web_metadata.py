"""Public metadata is present in the original document response."""
import re
import unittest
from dataclasses import replace
from unittest.mock import patch
from urllib.parse import urlsplit
from xml.etree import ElementTree

from cryptography.fernet import Fernet

from backend.config import Settings
from backend.production import Application


class PublicWebMetadataTests(unittest.TestCase):
    site = 'https://public.uladim.test'
    control_host = 'control.uladim.test'

    def setUp(self):
        settings = Settings.load({
            'DATABASE_URL': 'postgresql://example/db',
            'EMAIL_QUEUE_KEY': Fernet.generate_key().decode(),
            'RATE_LIMIT_KEY': 'x' * 48,
            'SMTP_HOST': '127.0.0.1',
            'SMTP_TLS': 'none',
            'EMAIL_FROM': 'test@example.test',
            'SITE_ORIGIN': self.site,
            'CONTROL_ORIGIN': 'https://' + self.control_host,
        })
        settings = replace(settings, telegram_pilot_enabled=True, telegram_pilot_bot='ULADIMFixtureBot',
                           telegram_pilot_allowlist=('fixture',))
        self.app = Application(object(), settings)

    def request(self, target, host=None):
        url = urlsplit(target)
        env = {
            'REQUEST_METHOD': 'GET', 'PATH_INFO': url.path, 'QUERY_STRING': url.query,
            'HTTP_HOST': host or urlsplit(self.site).netloc,
            'HTTP_ACCEPT_LANGUAGE': 'en', 'HTTP_X_FORWARDED_HOST': 'ignored.example',
            'HTTP_X_FORWARDED_PROTO': 'https', 'REMOTE_ADDR': '172.30.30.2',
        }
        response = []
        with patch.object(self.app, 'limit'):
            chunks = self.app(env, lambda status, headers: response.append((int(status.split()[0]), dict(headers))))
            raw = b''.join(chunks)
        status, headers = response[0]
        return status, headers, raw.decode()

    def test_public_metadata_is_route_specific_bounded_and_uses_configured_origin(self):
        routes = {
            '/': ('ULADIM — задачи, планы и финансы', 'семейным пространством'),
            '/docs': ('Руководство по ULADIM', 'импорт и экспорт'),
            '/download': ('Скачать и установить ULADIM', 'iPhone и iPad'),
            '/faq': ('Вопросы и ответы · ULADIM', 'уведомлениях'),
            '/privacy': ('Конфиденциальность · ULADIM', 'как управлять своими данными'),
        }
        for path, (title, topic) in routes.items():
            with self.subTest(path=path):
                status, headers, raw = self.request(path + '?lang=en&ref=ignored')
                self.assertEqual(status, 200)
                self.assertEqual(headers['Content-Type'], 'text/html; charset=utf-8')
                self.assertEqual(headers['X-Robots-Tag'], 'index, follow')
                self.assertIn('<html lang="ru" data-surface="site">', raw)
                head = raw.split('</head>', 1)[0]
                self.assertEqual(re.findall(r'<title>([^<]*)</title>', head), [title])
                self.assertLessEqual(len(title), 60)
                descriptions = re.findall(r'<meta name="description" content="([^"]*)">', head)
                self.assertEqual(len(descriptions), 1)
                self.assertIn(topic, descriptions[0])
                self.assertLessEqual(len(descriptions[0]), 160)
                self.assertEqual(re.findall(r'<link rel="canonical" href="([^"]*)">', head), [self.site + path])

    def test_other_shells_keep_their_title_and_indexing_policy(self):
        for path, robots in (
            ('/account', 'noindex, nofollow'),
            ('/app', 'noindex, nofollow'),
            ('/app?telegram=1', 'noindex, nofollow'),
            ('/plans', 'index, follow'),
        ):
            with self.subTest(path=path):
                status, headers, raw = self.request(path)
                self.assertEqual(status, 200)
                self.assertEqual(headers['X-Robots-Tag'], robots)
                self.assertIn('<title>ULADIM</title>', raw)
                self.assertNotIn('rel="canonical"', raw)
                self.assertNotIn('name="description"', raw)
                if path == '/app?telegram=1':
                    self.assertIn('data-telegram-mini="true"', raw)

        self.assertEqual(self.request('/', host='ignored.example')[0], 404)
        self.assertEqual(self.request('/', host=self.control_host)[0], 404)
        with patch.object(self.app.web, 'admitted', return_value={'user_id': 'fixture'}):
            status, headers, raw = self.request('/', host=self.control_host)
        self.assertEqual(status, 200)
        self.assertEqual(headers['X-Robots-Tag'], 'noindex, nofollow')
        self.assertIn('<title>ULADIM</title>', raw)
        self.assertNotIn('rel="canonical"', raw)
        self.assertNotIn('name="description"', raw)

    def test_only_active_telegram_mini_app_document_allows_telegram_web_frames(self):
        for path in ('/app?telegram=1', '/app/?telegram=1&lang=ru'):
            with self.subTest(path=path):
                status, headers, raw = self.request(path)
                self.assertEqual(status, 200)
                self.assertIn('data-telegram-mini="true"', raw)
                self.assertEqual(headers['Cache-Control'], 'no-store')
                self.assertEqual(headers['Content-Security-Policy'].split('; ')[-1],
                                 'frame-ancestors https://web.telegram.org')

        for path in ('/app', '/app?telegram=0', '/app?telegram=1&telegram=1',
                     '/app/assets/index.html?telegram=1', '/app/assets/telegram-shell.js?telegram=1',
                     '/app/sw.js?telegram=1', '/?telegram=1', '/account?telegram=1',
                     '/account/api/config?telegram=1'):
            with self.subTest(path=path):
                status, headers, _ = self.request(path)
                self.assertEqual(status, 200)
                self.assertEqual(headers['Content-Security-Policy'].split('; ')[-1], "frame-ancestors 'none'")

        self.app.web.settings = replace(self.app.web.settings, telegram_pilot_enabled=False)
        status, headers, raw = self.request('/app?telegram=1')
        self.assertEqual(status, 200)
        self.assertNotIn('data-telegram-mini=', raw)
        self.assertEqual(headers['Content-Security-Policy'].split('; ')[-1], "frame-ancestors 'none'")

    def test_public_home_advertises_only_the_ready_pilot_bot(self):
        self.assertNotIn('data-telegram-bot=', self.request('/')[2])
        self.app.web.settings = replace(self.app.web.settings, telegram_pilot_bot_id=900000003)
        status, _, raw = self.request('/')
        self.assertEqual(status, 200)
        self.assertIn('data-telegram-bot="ULADIMFixtureBot"', raw)
        self.assertNotIn('data-telegram-bot=', self.request('/docs')[2])
        self.assertNotIn('data-telegram-bot=', self.request('/app?telegram=1')[2])
        self.assertNotIn('data-telegram-reopen=', self.request('/app')[2])
        self.app.web.settings = replace(self.app.web.settings, telegram_pilot_audience='open')
        for path in ('/app', '/app?telegram=1'):
            _, headers, raw = self.request(path)
            self.assertIn('data-telegram-reopen="https://t.me/ULADIMFixtureBot?start=uladim_open"', raw)
            self.assertEqual(headers['Cache-Control'], 'no-store')

    def test_sitemap_points_to_only_canonical_public_pages(self):
        status, headers, raw = self.request('/sitemap.xml')
        self.assertEqual(status, 200)
        self.assertEqual(headers['Content-Type'], 'application/xml; charset=utf-8')
        root = ElementTree.fromstring(raw)
        namespace = '{http://www.sitemaps.org/schemas/sitemap/0.9}'
        self.assertEqual(root.tag, namespace + 'urlset')
        self.assertEqual([loc.text for loc in root.findall(f'{namespace}url/{namespace}loc')],
                         [self.site + page for page in ('/', '/docs', '/download', '/faq', '/privacy')])

        status, headers, raw = self.request('/robots.txt')
        self.assertEqual(status, 200)
        self.assertEqual(headers['Content-Type'], 'text/plain; charset=utf-8')
        self.assertEqual(raw, f'User-agent: *\nDisallow:\nSitemap: {self.site}/sitemap.xml\n')
        self.assertEqual(self.request('/sitemap.xml', host=self.control_host)[0], 404)
        self.assertEqual(self.request('/robots.txt', host=self.control_host)[0], 404)
