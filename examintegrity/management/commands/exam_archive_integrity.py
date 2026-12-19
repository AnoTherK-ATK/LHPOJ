from django.core.management.base import BaseCommand, CommandError

from examintegrity.audit_anchor import anchor_enabled
from examintegrity.audit_delivery import deliver_audit_batch
from examintegrity.integrity_scan import run_integrity_scan


class Command(BaseCommand):
    help = 'Verify archive evidence against the independent audit checkpoint.'

    def add_arguments(self, parser):
        parser.add_argument('--deliver', action='store_true', help='Attempt delivery of one pending batch.')

    def handle(self, *args, **options):
        if not anchor_enabled():
            raise CommandError('Configure the exam archive audit anchor first.')
        if options['deliver']:
            self.stdout.write(f'Events delivered: {deliver_audit_batch()}')
        elif not run_integrity_scan():
            raise CommandError('Archive verification did not complete. Check the archive audit logs.')
        else:
            self.stdout.write(self.style.SUCCESS('Archive evidence verified against the audit checkpoint.'))
