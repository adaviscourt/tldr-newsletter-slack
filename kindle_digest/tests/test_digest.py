from copy import deepcopy
from io import BytesIO
from dataclasses import replace
from datetime import date, datetime
import json
from pathlib import Path
import smtplib
import tempfile
import unittest
from unittest.mock import patch, MagicMock
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_STORED
from zoneinfo import ZoneInfo

from PIL import Image

from kindle_digest.config import Config
from kindle_digest.source import normalize, canonical_url
from kindle_digest.select import validate_selection, select_with_codex
from kindle_digest.render import render
from kindle_digest.cover import render_cover
from kindle_digest.__main__ import run, locked_state, schedule_due


def editions(today=None):
    day = (today or date.today()).isoformat()
    def article(url, title='Production data lessons'):
        return [url, title, 'A newsletter summary with costs & tradeoffs.', 'Engineering', '']
    return {name: {'metadata': {'date': day, 'total_articles': 2}, 'data': {'categories': {
        'Engineering': {'title': 'Engineering', 'articles': [
            article(f'https://example.com/{name}/1'),
            article(f'https://example.com/{name}/2', 'Sponsored: a useful-looking product')
            if name == 'data' else article(f'https://example.com/{name}/2')
        ]}}}} for name in ('ai', 'data')}


def selection(bundle):
    return {'reviewed_count': bundle['reviewed_count'], 'selection_note': 'Three useful technical items.',
            'assessments': [{'id': item['id'], 'sponsored': item['sponsored'],
                             'work_score': 0 if item['sponsored'] else 4,
                             'industry_score': 0 if item['sponsored'] else 3,
                             'selected': not item['sponsored'] and not item.get('already_delivered'),
                             'why_it_matters': 'Compare the operational cost before adopting this approach.',
                             'action': 'Evaluate the technique against the current pipeline.'}
                            for item in bundle['articles']]}


class DigestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.config = Config(output_dir=str(self.directory / 'out'),
                             kindle_address='reader@kindle.com', smtp_username='sender@gmail.com')
        self.bundle = normalize(editions(), self.config, date.today())

    def test_source_accepts_api_arrays_and_cache_objects(self):
        source = editions()
        raw = source['ai']['data']['categories']['Engineering']['articles'][0]
        source['ai']['data']['categories']['Engineering']['articles'][0] = dict(
            zip(('link', 'title', 'text', 'parent_section_title', 'parent_section_emoji'), raw))
        self.assertEqual(normalize(source, self.config, date.today())['reviewed_count'], 4)

    def test_unraid_environment_overrides_toml_with_typed_values(self):
        cfg = self.directory / 'config.toml'
        cfg.write_text('delivery_enabled = true\nmax_picks = 5\n')
        env = {'KINDLE_DELIVERY_ENABLED': 'false', 'KINDLE_MAX_PICKS': '3',
               'KINDLE_NEWSLETTERS': 'ai, data', 'KINDLE_ADDRESS': 'reader@kindle.com',
               'KINDLE_SMTP_USERNAME': 'login@icloud.com',
               'KINDLE_SENDER_ADDRESS': 'sender@example.com', 'TZ': 'America/Los_Angeles'}
        with patch.dict('os.environ', env, clear=True):
            config = Config.load(cfg)
        self.assertFalse(config.delivery_enabled)
        self.assertEqual(config.max_picks, 3)
        self.assertEqual(config.newsletters, ('ai', 'data'))
        self.assertEqual(config.smtp_username, 'login@icloud.com')
        self.assertEqual(config.sender_address, 'sender@example.com')
        self.assertEqual(config.kindle_address, 'reader@kindle.com')

    def test_invalid_delivery_environment_flag_fails_closed(self):
        cfg = self.directory / 'config.toml'
        cfg.write_text('')
        with patch.dict('os.environ', {'KINDLE_DELIVERY_ENABLED': 'maybe'}, clear=True):
            with self.assertRaisesRegex(ValueError, 'true or false'):
                Config.load(cfg)

    def test_unraid_template_matches_container_configuration(self):
        template = Path(__file__).resolve().parents[2] / 'unraid/tldr-kindle-digest.xml'
        if not template.exists():
            self.skipTest('Unraid template is outside the container build context')
        root = ET.parse(template).getroot()
        variables = {item.attrib['Target']: item.text or '' for item in root.findall('Config')
                     if item.attrib['Type'] == 'Variable'}
        variables.update(KINDLE_BASE_URL='http://newsletter:5000', KINDLE_ADDRESS='reader@kindle.com',
                         KINDLE_SMTP_USERNAME='login@icloud.com', KINDLE_SENDER_ADDRESS='sender@example.com')
        with patch.dict('os.environ', variables, clear=True):
            config = Config.load(Path(__file__).resolve().parents[1] / 'container.toml')
        self.assertEqual(config.output_dir, '/data')
        self.assertEqual(config.smtp_password_file, '/run/secrets/smtp-password')
        self.assertFalse(config.delivery_enabled)
        self.assertEqual(config.smtp_username, 'login@icloud.com')
        auth = next(item for item in root.findall('Config') if item.attrib['Target'] == '/codex')
        self.assertEqual(auth.attrib['Mode'], 'rw')

    def test_bad_counts_stale_dates_and_missing_feed_fail_closed(self):
        bad = editions()
        bad['ai']['metadata']['total_articles'] = 999
        with self.assertRaises(ValueError):
            normalize(bad, self.config, date.today())
        with self.assertRaises(ValueError):
            normalize(editions(date(2020, 1, 1)), self.config, date.today())
        with self.assertRaises(ValueError):
            normalize({'ai': editions()['ai']}, self.config, date.today())

    def test_canonicalization_and_bad_links(self):
        self.assertEqual(canonical_url('https://EXAMPLE.com/story/?utm_source=x&v=1#part'),
                         'https://example.com/story?v=1')
        for url in ('javascript:alert(1)', 'file:///tmp/a', 'https://user:pass@example.com'):
            with self.assertRaises(ValueError):
                canonical_url(url)

    def test_every_article_must_be_assessed_once(self):
        result = selection(self.bundle)
        self.assertEqual(len(validate_selection(self.bundle, result, self.config)), 3)
        result['assessments'].pop()
        with self.assertRaises(ValueError):
            validate_selection(self.bundle, result, self.config)
        result = selection(self.bundle)
        result['assessments'][0]['id'] = 'invented'
        with self.assertRaises(ValueError):
            validate_selection(self.bundle, result, self.config)

    def test_ads_sent_links_and_duplicate_links_cannot_be_selected(self):
        result = selection(self.bundle)
        result['assessments'][-1]['selected'] = True
        with self.assertRaises(ValueError):
            validate_selection(self.bundle, result, self.config)
        self.bundle['articles'][0]['already_delivered'] = True
        with self.assertRaises(ValueError):
            validate_selection(self.bundle, selection(normalize(editions(), self.config, date.today())), self.config)
        self.bundle['articles'][0]['already_delivered'] = False
        self.bundle['articles'][1]['canonical_url'] = self.bundle['articles'][0]['canonical_url']
        with self.assertRaises(ValueError):
            validate_selection(self.bundle, selection(self.bundle), self.config)

    def test_epub_is_valid_xml_with_navigation_and_escaped_content(self):
        picks = validate_selection(self.bundle, selection(self.bundle), self.config)
        picks[0]['title'] = '<script>alert("x")</script> & data\x01'
        digest = {**self.bundle, 'picks': picks, 'selection_note': 'A test & preview'}
        path = render(digest, self.directory)
        with ZipFile(path) as book:
            self.assertEqual(book.namelist()[0], 'mimetype')
            self.assertEqual(book.getinfo('mimetype').compress_type, ZIP_STORED)
            self.assertEqual(book.read('mimetype'), b'application/epub+zip')
            for name in book.namelist():
                if name.endswith(('.xml', '.opf', '.xhtml')):
                    ET.fromstring(book.read(name))
            nav = ET.fromstring(book.read('OEBPS/nav.xhtml'))
            for link in nav.findall('.//{http://www.w3.org/1999/xhtml}a'):
                self.assertIn('OEBPS/' + link.attrib['href'], book.namelist())
            self.assertNotIn(b'<script>', book.read('OEBPS/article-1.xhtml'))

    def test_epub_marks_the_packaged_raster_image_as_its_cover(self):
        digest = {**self.bundle, 'picks': validate_selection(self.bundle, selection(self.bundle), self.config),
                  'selection_note': 'Technical reading.'}
        path = render(digest, self.directory)
        with ZipFile(path) as book:
            package = ET.fromstring(book.read('OEBPS/content.opf'))
            ns = {'opf': 'http://www.idpf.org/2007/opf'}
            cover_item = package.find('opf:manifest/opf:item[@properties="cover-image"]', ns)
            self.assertEqual(cover_item.attrib['media-type'], 'image/png')
            meta = package.find('opf:metadata/opf:meta[@name="cover"]', ns)
            self.assertEqual(meta.attrib['content'], cover_item.attrib['id'])
            with Image.open(BytesIO(book.read('OEBPS/' + cover_item.attrib['href']))) as cover:
                self.assertEqual(cover.size, (1600, 2560))
                self.assertEqual(cover.mode, 'RGB')
                self.assertEqual(cover.format, 'PNG')
        self.assertIn('data:image/png;base64,', (self.directory / 'preview.html').read_text())

    def test_cover_changes_for_a_new_edition_without_personal_data(self):
        digest = {**self.bundle, 'picks': self.bundle['articles'][:3]}
        first = render_cover(digest, self.directory / 'one.png').read_bytes()
        digest['dates'] = {'ai': '2026-12-01', 'data': '2026-12-01'}
        second = render_cover(digest, self.directory / 'two.png').read_bytes()
        self.assertNotEqual(first, second)
        self.assertNotIn(self.config.kindle_address.encode(), second)

    def test_preview_never_sends_and_reuses_prepared_selection(self):
        with patch('kindle_digest.__main__.fetch_editions', return_value=editions()), \
             patch('kindle_digest.__main__.select_with_codex', side_effect=lambda b, c: selection(b)) as choose, \
             patch('kindle_digest.__main__.send_digest') as send:
            run(self.config, preview=True)
            run(self.config, preview=True)
            self.assertEqual(choose.call_count, 1)
            send.assert_not_called()

    def test_zero_pick_decisions_are_cached_without_mail(self):
        def nothing(bundle, config):
            result = selection(bundle)
            result['selection_note'] = 'No new technical details worth acting on.'
            for item in result['assessments']:
                item['selected'] = False
            return result
        with patch('kindle_digest.__main__.fetch_editions', return_value=editions()), \
             patch('kindle_digest.__main__.select_with_codex', side_effect=nothing) as choose, \
             patch('kindle_digest.__main__.send_digest') as send:
            self.assertIn('No articles cleared', run(self.config, preview=True))
            self.assertIn('No articles cleared', run(self.config, preview=True))
            self.assertEqual(choose.call_count, 1)
            send.assert_not_called()

    def test_smtp_submission_is_idempotent_and_uses_epub_attachment(self):
        config = replace(self.config, delivery_enabled=True)
        smtp = MagicMock()
        smtp.send_message.return_value = {}
        with patch.dict('os.environ', {'KINDLE_SMTP_PASSWORD': 'test-only'}), \
             patch('kindle_digest.__main__.fetch_editions', return_value=editions()), \
             patch('kindle_digest.__main__.select_with_codex', side_effect=lambda b, c: selection(b)), \
             patch('smtplib.SMTP') as constructor:
            constructor.return_value.__enter__.return_value = smtp
            self.assertIn('Submitted', run(config))
            self.assertIn('Already submitted', run(config))
            smtp.send_message.assert_called_once()
            smtp.starttls.assert_called_once()
            message = smtp.send_message.call_args.args[0]
            self.assertEqual(next(message.iter_attachments()).get_content_type(), 'application/epub+zip')
            with locked_state(config) as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM sent_links').fetchone()[0], 3)

    def test_smtp_timeout_holds_issue_until_explicit_retry(self):
        config = replace(self.config, delivery_enabled=True)
        smtp = MagicMock()
        smtp.send_message.side_effect = smtplib.SMTPServerDisconnected('after DATA')
        with patch.dict('os.environ', {'KINDLE_SMTP_PASSWORD': 'test-only'}), \
             patch('kindle_digest.__main__.fetch_editions', return_value=editions()), \
             patch('kindle_digest.__main__.select_with_codex', side_effect=lambda b, c: selection(b)), \
             patch('smtplib.SMTP') as constructor:
            constructor.return_value.__enter__.return_value = smtp
            with self.assertRaises(smtplib.SMTPServerDisconnected):
                run(config)
            with self.assertRaisesRegex(RuntimeError, 'uncertain'):
                run(config)
            smtp.send_message.assert_called_once()
            smtp.send_message.side_effect = None
            smtp.send_message.return_value = {}
            self.assertIn('Submitted', run(config, retry_uncertain=True))

    def test_missing_email_credentials_stops_before_model(self):
        with patch.dict('os.environ', {}, clear=True), \
             patch('kindle_digest.__main__.select_with_codex') as choose:
            with self.assertRaisesRegex(ValueError, 'PASSWORD'):
                run(replace(self.config, delivery_enabled=True))
            choose.assert_not_called()

    def test_codex_worker_has_no_mail_secret_or_api_billing_environment(self):
        def worker(command, **kwargs):
            self.assertNotIn('KINDLE_SMTP_PASSWORD', kwargs['env'])
            self.assertNotIn('OPENAI_API_KEY', kwargs['env'])
            self.assertIn('forced_login_method="chatgpt"', command)
            self.assertIn('read-only', command)
            Path(command[command.index('--output-last-message') + 1]).write_text(json.dumps(selection(self.bundle)))
            return MagicMock(returncode=0)
        with patch.dict('os.environ', {'KINDLE_SMTP_PASSWORD': 'private', 'OPENAI_API_KEY': 'private'}), \
             patch('subprocess.run', side_effect=worker):
            validate_selection(self.bundle, select_with_codex(self.bundle, self.config), self.config)

    def test_weekday_schedule_follows_pacific_dst_and_skips_weekends(self):
        tz = ZoneInfo('America/Los_Angeles')
        for month, expected_offset in ((1, -8), (7, -7)):
            # 2026-01-05 and 2026-07-06 are Mondays.
            day = 5 if month == 1 else 6
            now = datetime(2026, month, day, 8, 30, tzinfo=tz)
            self.assertTrue(schedule_due(now, '08:30'))
            self.assertEqual(now.utcoffset().total_seconds() / 3600, expected_offset)
            self.assertFalse(schedule_due(now.replace(minute=29), '08:30'))
        self.assertFalse(schedule_due(datetime(2026, 11, 22, 12, tzinfo=tz), '08:30'))


if __name__ == '__main__':
    unittest.main()
