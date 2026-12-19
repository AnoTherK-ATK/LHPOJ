from datetime import timedelta, timezone as datetime_timezone
from pathlib import Path

from cryptography import x509
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from examintegrity.models import ContestExamSettings, ExamSigningProfile
from examintegrity.signing_contract import SigningError, fingerprint, is_digest

MAX_CERTIFICATE_BYTES = 64 * 1024


def _certificate_dates(directory, expected):
    if not is_digest(expected):
        raise SigningError('CERTIFICATE_PIN_INVALID')
    path = directory / f'{expected}.der'
    try:
        if not path.is_file():
            raise OSError
        with path.open('rb') as file:
            data = file.read(MAX_CERTIFICATE_BYTES + 1)
    except OSError:
        raise SigningError('CERTIFICATE_UNAVAILABLE') from None
    if len(data) > MAX_CERTIFICATE_BYTES or fingerprint(data) != expected:
        raise SigningError('CERTIFICATE_PIN_MISMATCH')
    try:
        certificate = x509.load_der_x509_certificate(data)
        # cryptography 41 exposes only the naive UTC properties.
        if hasattr(type(certificate), 'not_valid_after_utc'):
            return certificate.not_valid_before_utc, certificate.not_valid_after_utc
        return (certificate.not_valid_before.replace(tzinfo=datetime_timezone.utc),
                certificate.not_valid_after.replace(tzinfo=datetime_timezone.utc))
    except ValueError:
        raise SigningError('CERTIFICATE_INVALID') from None


class Command(BaseCommand):
    help = 'Check expiry of pinned public signing certificates and assigned archive profiles.'

    def add_arguments(self, parser):
        parser.add_argument('--certificate-dir', type=Path, required=True,
                            help='Absolute directory of public certificates named by SHA-256 with a .der suffix.')
        parser.add_argument('--warn-days', type=int, action='append',
                            help='Days before expiry at which to warn. Repeat for multiple thresholds.')

    def handle(self, *args, **options):
        directory = options['certificate_dir']
        days = sorted(set(options['warn_days'] or (7, 30, 60, 90)))
        if not directory.is_absolute() or not directory.is_dir():
            raise CommandError('Provide an existing absolute certificate directory.')
        if days[0] < 1 or days[-1] > 3650:
            raise CommandError('Warning thresholds must be between 1 and 3650 days.')

        active_profiles = ContestExamSettings.objects.filter(
            enabled=True, signing_profile__isnull=False,
        ).exclude(phase=ContestExamSettings.ExamPhase.ARCHIVED).values('signing_profile')
        profiles = ExamSigningProfile.objects.filter(pk__in=active_profiles).only(
            'cert_fingerprint', 'usable_from', 'usable_until',
        ).order_by('pk')
        now = timezone.now()
        checked = warnings = errors = 0
        for profile in profiles.iterator():
            checked += 1
            try:
                valid_from, valid_until = _certificate_dates(directory, profile.cert_fingerprint)
                starts = max(valid_from, profile.usable_from)
                expires = min(valid_until, profile.usable_until)
                if starts >= expires:
                    raise SigningError('PROFILE_CERTIFICATE_WINDOWS_DISJOINT')
                if now >= expires:
                    code = ('SIGNING_CERTIFICATE_EXPIRED' if valid_until <= profile.usable_until
                            else 'SIGNING_PROFILE_EXPIRED')
                    raise SigningError(code)
                if profile.usable_from <= now < valid_from:
                    raise SigningError('SIGNING_CERTIFICATE_NOT_YET_VALID')
            except SigningError as error:
                errors += 1
                self.stderr.write(f'ERROR {error.code} profile={profile.pk}')
                continue

            for threshold in days:
                if expires - now <= timedelta(days=threshold):
                    warnings += 1
                    self.stderr.write(
                        f'WARNING SIGNING_WINDOW_EXPIRING profile={profile.pk} '
                        f'expires={expires.isoformat()} threshold_days={threshold}',
                    )
                    break
        self.stdout.write(f'checked={checked} warnings={warnings} errors={errors}')
        if errors:
            raise CommandError('One or more assigned signing profiles failed certificate monitoring.')
