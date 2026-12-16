#!/usr/bin/env python
"""Django's command-line utility for administrative tasks."""
import os
import sys

DEV_COMMANDS = {'runserver', 'test'}


def apply_dev_defaults(argv, environ):
    if len(argv) > 1 and argv[1] in DEV_COMMANDS:
        environ.setdefault('DJANGO_DEBUG', 'True')


def main():
    """Run administrative tasks."""
    from dotenv import load_dotenv
    load_dotenv()
    apply_dev_defaults(sys.argv, os.environ)
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc
    execute_from_command_line(sys.argv)

if __name__ == '__main__':
    main()
