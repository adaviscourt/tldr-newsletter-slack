import argparse
from contextlib import closing, contextmanager
from datetime import datetime
from email.message import EmailMessage
from email.utils import formatdate
import fcntl
import json
import os
from pathlib import Path
import smtplib
import sqlite3
import ssl
import sys
import time
from zoneinfo import ZoneInfo

from .config import Config
from .render import render
from .select import select_with_codex, validate_selection
from .source import fetch_editions, normalize


@contextmanager
def locked_state(config):
    directory = Path(config.output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / '.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError('Another digest process is running') from exc
        with closing(sqlite3.connect(directory / 'state.sqlite3')) as db:
            db.execute('CREATE TABLE IF NOT EXISTS deliveries ('
                       'issue_id TEXT, recipient TEXT, status TEXT, updated_at TEXT, '
                       'PRIMARY KEY(issue_id, recipient))')
            db.execute('CREATE TABLE IF NOT EXISTS sent_links ('
                       'recipient TEXT, link TEXT, PRIMARY KEY(recipient, link))')
            db.execute('CREATE TABLE IF NOT EXISTS schedule_attempts (day TEXT PRIMARY KEY)')
            db.commit()
            yield db


def smtp_credentials(config):
    sender = config.sender_address or config.smtp_username
    if not config.kindle_address.lower().endswith('@kindle.com') or '\n' in config.kindle_address:
        raise ValueError('Configure a valid Send to Kindle address before enabling delivery')
    if not config.smtp_username or '@' not in sender:
        raise ValueError('Configure smtp_username and sender_address before enabling delivery')
    password = os.environ.get('KINDLE_SMTP_PASSWORD', '')
    if not password and config.smtp_password_file:
        password = Path(config.smtp_password_file).read_text(encoding='utf-8').strip()
    if not password:
        raise ValueError('Set KINDLE_SMTP_PASSWORD or smtp_password_file locally')
    if config.smtp_host == 'smtp.gmail.com':
        password = ''.join(password.split())
    return sender, password


def send_digest(config, digest, epub, db):
    sender, password = smtp_credentials(config)
    recipient, issue_id = config.kindle_address, digest['issue_id']
    message = EmailMessage()
    message['From'], message['To'] = sender, recipient
    message['Subject'] = 'TLDR Brief — ' + ' / '.join(sorted(set(digest['dates'].values())))
    message['Date'] = formatdate(localtime=False)
    message['Message-ID'] = f'<tldr-{issue_id}@{sender.rsplit("@", 1)[1]}>'
    message.set_content('Your personalized TLDR newsletter digest is attached as an EPUB.')
    message.add_attachment(epub.read_bytes(), maintype='application', subtype='epub+zip',
                           filename='TLDR-' + max(digest['dates'].values()) + '.epub')
    if len(message.as_bytes()) > 49_000_000:
        raise ValueError('Digest exceeds the Send to Kindle email size limit')
    context = ssl.create_default_context()
    smtp_class = smtplib.SMTP_SSL if config.smtp_port == 465 else smtplib.SMTP
    kwargs = {'timeout': 45}
    if config.smtp_port == 465:
        kwargs['context'] = context
    with smtp_class(config.smtp_host, config.smtp_port, **kwargs) as server:
        if config.smtp_port != 465:
            server.ehlo()
            server.starttls(context=context)
            server.ehlo()
        server.login(config.smtp_username, password)
        # Record BEFORE SMTP DATA. On a timeout after acceptance, do not automatically
        # send a duplicate. An operator checks Kindle/mail and chooses whether to retry.
        db.execute('INSERT OR REPLACE INTO deliveries VALUES (?, ?, ?, ?)',
                   (issue_id, recipient, 'uncertain', datetime.now().isoformat()))
        db.commit()
        refused = server.send_message(message)
        if refused:
            raise RuntimeError('SMTP refused a recipient; inspect mail before retrying')
        db.execute('UPDATE deliveries SET status=?, updated_at=? WHERE issue_id=? AND recipient=?',
                   ('submitted', datetime.now().isoformat(), issue_id, recipient))
        db.executemany('INSERT OR IGNORE INTO sent_links VALUES (?, ?)',
                       [(recipient, item['canonical_url']) for item in digest['picks']])
        db.commit()
    return 'Submitted EPUB to SMTP; Kindle receipt has not yet been verified'


def run(config, preview=False, fixture=None, retry_uncertain=False):
    with locked_state(config) as db:
        if config.delivery_enabled and not preview:
            smtp_credentials(config)  # Fail before spending subscription usage.
        editions = json.loads(Path(fixture).read_text()) if fixture else fetch_editions(config)
        today = datetime.now(ZoneInfo(config.timezone)).date()
        bundle = normalize(editions, config, today)
        record = db.execute('SELECT status FROM deliveries WHERE issue_id=? AND recipient=?',
                            (bundle['issue_id'], config.kindle_address)).fetchone()
        if not preview and record:
            if record[0] == 'submitted':
                return 'Already submitted this edition; skipped'
            if record[0] == 'uncertain' and not retry_uncertain:
                raise RuntimeError('Previous SMTP result is uncertain. Check Kindle/mail first; '
                                   'use --retry-uncertain only if it was not received')
        sent = {row[0] for row in db.execute('SELECT link FROM sent_links WHERE recipient=?',
                                            (config.kindle_address,))}
        for article in bundle['articles']:
            article['already_delivered'] = article['canonical_url'] in sent
        directory = Path(config.output_dir) / bundle['issue_id']
        directory.mkdir(parents=True, exist_ok=True)
        cached = directory / 'digest.json'
        result = None
        if cached.exists():
            previous = json.loads(cached.read_text())
            if previous['bundle'] == bundle and previous['max_picks'] == config.max_picks:
                result = previous['selection']
        if result is None:
            if not any(not a['sponsored'] and not a['already_delivered'] for a in bundle['articles']):
                return 'No new eligible articles; no digest or email generated'
            result = select_with_codex(bundle, config)
        picks = validate_selection(bundle, result, config)
        digest = {**bundle, 'picks': picks, 'selection_note': result['selection_note']}
        cached.write_text(json.dumps({'bundle': bundle, 'max_picks': config.max_picks,
                                     'selection': result, 'digest': digest}, indent=2, ensure_ascii=False), encoding='utf-8')
        if not picks:
            return 'No articles cleared the relevance threshold; no email generated. ' + result['selection_note']
        epub = render(digest, directory)
        if preview or not config.delivery_enabled:
            return f'Preview saved: {epub}\nHTML preview: {directory / "preview.html"}\nEmail delivery is off for this run.'
        if fixture:
            raise ValueError('Fixture mode never sends email; use live data for delivery')
        return send_digest(config, digest, epub, db) + f'\nEPUB: {epub}'


def schedule_due(now, schedule_time):
    hour, minute = map(int, schedule_time.split(':'))
    return now.weekday() < 5 and (now.hour, now.minute) >= (hour, minute)


def schedule(config):
    print(f'Weekday digest at {config.schedule_time} {config.timezone}; '
          f'email delivery {"enabled" if config.delivery_enabled else "disabled"}', flush=True)
    while True:
        now = datetime.now(ZoneInfo(config.timezone))
        try:
            if schedule_due(now, config.schedule_time):
                with locked_state(config) as db:
                    claimed = db.execute('INSERT OR IGNORE INTO schedule_attempts VALUES (?)',
                                         (now.date().isoformat(),)).rowcount
                    db.commit()
                if claimed:
                    print(run(config), flush=True)
        except Exception as exc:
            # One scheduled attempt per weekday, including across restarts/DST.
            # Explicit `run` retries failures; do not burn usage in an unattended loop.
            print(f'{now.isoformat()} Digest failed: {exc}', file=sys.stderr, flush=True)
        time.sleep(30)


def main():
    parser = argparse.ArgumentParser(description='Private TLDR newsletter digests for Kindle')
    parser.add_argument('--config', default='kindle-digest.local.toml')
    parser.add_argument('command', choices=('preview', 'run', 'schedule', 'status'))
    parser.add_argument('--fixture', help='Offline source JSON; never sends email')
    parser.add_argument('--retry-uncertain', action='store_true', help='Retry only after checking mail/Kindle')
    args = parser.parse_args()
    try:
        config = Config.load(args.config)
        if args.command == 'schedule':
            if args.fixture or args.retry_uncertain:
                parser.error('schedule does not accept fixture or retry flags')
            schedule(config)
        elif args.command == 'status':
            with locked_state(config) as db:
                print('Recent SMTP submissions (not Kindle receipt confirmations):')
                for row in db.execute('SELECT issue_id, status, updated_at FROM deliveries '
                                      'WHERE recipient=? ORDER BY updated_at DESC LIMIT 10', (config.kindle_address,)):
                    print(*row)
        else:
            print(run(config, preview=args.command == 'preview', fixture=args.fixture,
                      retry_uncertain=args.retry_uncertain))
    except (Exception, KeyboardInterrupt) as exc:
        print(f'Digest stopped: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
