import json
import os
import subprocess
import sys
from pathlib import Path

from django.test import SimpleTestCase

BACKEND_DIR = Path(__file__).resolve().parent.parent
SECRET = 'x' * 60
SECURITY_VARS = (
    'DJANGO_DEBUG', 'DJANGO_SECRET_KEY', 'DJANGO_ALLOWED_HOSTS', 'DJANGO_SECURE_COOKIES',
    'DJANGO_SECURE_SSL_REDIRECT', 'DJANGO_HSTS_SECONDS', 'DJANGO_HSTS_INCLUDE_SUBDOMAINS',
    'DJANGO_BEHIND_PROXY',
)


def load_settings(**overrides):
    env = {k: v for k, v in os.environ.items() if k not in SECURITY_VARS}
    env['DJANGO_DEBUG'] = 'False'
    env.update(overrides)
    code = (
        'import json; from config import settings as s; '
        'print(json.dumps({"DEBUG": s.DEBUG, "SESSION_COOKIE_SECURE": s.SESSION_COOKIE_SECURE, '
        '"CSRF_COOKIE_SECURE": s.CSRF_COOKIE_SECURE, "SECURE_SSL_REDIRECT": s.SECURE_SSL_REDIRECT, '
        '"SECURE_HSTS_SECONDS": s.SECURE_HSTS_SECONDS, '
        '"SECURE_PROXY_SSL_HEADER": s.SECURE_PROXY_SSL_HEADER if hasattr(s, "SECURE_PROXY_SSL_HEADER") else None, '
        '"ALLOWED_HOSTS": s.ALLOWED_HOSTS}))'
    )
    return subprocess.run(
        [sys.executable, '-c', code],
        cwd=BACKEND_DIR, env=env, capture_output=True, text=True, timeout=120,
    )


class ProductionSettingsTests(SimpleTestCase):
    def test_production_defaults_are_secure_and_debug_off(self):
        result = load_settings(DJANGO_SECRET_KEY=SECRET, DJANGO_ALLOWED_HOSTS='saberly.example.com')
        self.assertEqual(result.returncode, 0, result.stderr)
        values = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertFalse(values['DEBUG'])
        self.assertTrue(values['SESSION_COOKIE_SECURE'])
        self.assertTrue(values['CSRF_COOKIE_SECURE'])
        self.assertFalse(values['SECURE_SSL_REDIRECT'])
        self.assertEqual(values['SECURE_HSTS_SECONDS'], 0)
        self.assertEqual(values['SECURE_PROXY_SSL_HEADER'], ['HTTP_X_FORWARDED_PROTO', 'https'])
        self.assertEqual(values['ALLOWED_HOSTS'], ['saberly.example.com'])

    def test_production_refuses_to_start_without_strong_secret(self):
        result = load_settings(DJANGO_ALLOWED_HOSTS='saberly.example.com', DJANGO_SECRET_KEY='corta')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('DJANGO_SECRET_KEY', result.stderr)

    def test_production_refuses_to_start_without_allowed_hosts(self):
        result = load_settings(DJANGO_SECRET_KEY=SECRET)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('DJANGO_ALLOWED_HOSTS', result.stderr)

    def test_debug_is_enabled_only_when_explicitly_requested(self):
        result = load_settings(DJANGO_DEBUG='True')
        self.assertEqual(result.returncode, 0, result.stderr)
        values = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertTrue(values['DEBUG'])
        self.assertFalse(values['SESSION_COOKIE_SECURE'])

    def test_hsts_and_ssl_redirect_are_opt_in_via_environment(self):
        result = load_settings(
            DJANGO_SECRET_KEY=SECRET,
            DJANGO_ALLOWED_HOSTS='saberly.example.com',
            DJANGO_SECURE_SSL_REDIRECT='True',
            DJANGO_HSTS_SECONDS='31536000',
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        values = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertTrue(values['SECURE_SSL_REDIRECT'])
        self.assertEqual(values['SECURE_HSTS_SECONDS'], 31536000)


class ManagePyDebugDefaultTests(SimpleTestCase):
    def test_dev_commands_default_debug_to_true_when_unset(self):
        import manage
        for command in ('runserver', 'test'):
            with self.subTest(command=command):
                environ = {}
                manage.apply_dev_defaults(['manage.py', command], environ)
                self.assertEqual(environ['DJANGO_DEBUG'], 'True')

    def test_other_commands_do_not_enable_debug(self):
        import manage
        environ = {}
        manage.apply_dev_defaults(['manage.py', 'migrate'], environ)
        self.assertNotIn('DJANGO_DEBUG', environ)

    def test_explicit_debug_value_is_not_overridden_by_dev_command(self):
        import manage
        environ = {'DJANGO_DEBUG': 'False'}
        manage.apply_dev_defaults(['manage.py', 'runserver'], environ)
        self.assertEqual(environ['DJANGO_DEBUG'], 'False')

