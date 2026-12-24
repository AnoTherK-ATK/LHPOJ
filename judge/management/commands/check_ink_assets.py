import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Verify the Ink entry point and production asset files before collectstatic.'

    def handle(self, *args, **options):
        manifest = Path(settings.DJANGO_VITE['ink']['manifest_path'])
        try:
            entries = json.loads(manifest.read_text(encoding='utf-8'))
            entries['src/main.ts']
            for item in entries.values():
                files = [item['file'], *item.get('css', []), *item.get('assets', [])]
                for asset in files:
                    if not (manifest.parent / asset).is_file():
                        raise FileNotFoundError(asset)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise CommandError(f'Invalid Ink build ({manifest}): {exc}') from exc
        self.stdout.write(self.style.SUCCESS('Ink production assets verified.'))
