from django.apps import AppConfig


class ExamIntegrityConfig(AppConfig):
    name = 'examintegrity'
    verbose_name = 'Exam Archive'

    def ready(self):
        from django.contrib.auth.signals import user_logged_in

        from examintegrity.confirmation_auth import record_primary_auth

        user_logged_in.connect(record_primary_auth, dispatch_uid='examintegrity.primary_auth')
