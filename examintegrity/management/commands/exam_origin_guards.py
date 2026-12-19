from django.core.management.base import BaseCommand, CommandError
from django.db import DEFAULT_DB_ALIAS, connections

from examintegrity.origin_guards import SCORE_SEQUENCE, TRIGGERS


def _trigger_state(cursor):
    cursor.execute("""
        SELECT TRIGGER_NAME, EVENT_OBJECT_TABLE, ACTION_TIMING, EVENT_MANIPULATION, ACTION_STATEMENT
        FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA = DATABASE()
    """)
    return {name: (table, timing, event, ' '.join(body.split()))
            for name, table, timing, event, body in cursor.fetchall()}


class Command(BaseCommand):
    help = 'Check or explicitly install archive origin guards using a MariaDB schema owner.'

    def add_arguments(self, parser):
        parser.add_argument('--database', default=DEFAULT_DB_ALIAS, choices=tuple(connections))
        parser.add_argument('--install', action='store_true')

    def handle(self, *args, **options):
        connection = connections[options['database']]
        if connection.vendor != 'mysql' or not connection.mysql_is_mariadb or connection.mysql_version < (10, 6):
            raise CommandError('The archive origin guard requires MariaDB 10.6 or later.')

        install = options['install']
        expected = {name: (table, timing, event, ' '.join(body.split()))
                    for name, table, timing, event, body in TRIGGERS}
        with connection.cursor() as cursor:
            current = _trigger_state(cursor)
            conflicting = sorted(name for name in expected.keys() & current.keys() if expected[name] != current[name])
            if conflicting:
                names = ', '.join(conflicting)
                raise CommandError(f'Existing archive triggers differ from the expected definitions: {names}')

            cursor.execute("""
                SELECT 1 FROM information_schema.TABLES
                WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND TABLE_TYPE = 'SEQUENCE'
            """, (SCORE_SEQUENCE,))
            has_sequence = cursor.fetchone() is not None
            if install:
                if not has_sequence:
                    cursor.execute('SELECT COALESCE(MAX(revision), 0) + 1 FROM examintegrity_examscorerevision')
                    next_revision, = cursor.fetchone()
                    cursor.execute(
                        f'CREATE SEQUENCE IF NOT EXISTS {SCORE_SEQUENCE} '
                        'START WITH %s MAXVALUE 2147483647 CACHE 1000 NOCYCLE', (next_revision,),
                    )
                    has_sequence = True
                for name, table, timing, event, body in TRIGGERS:
                    if name not in current:
                        cursor.execute(
                            f'CREATE TRIGGER IF NOT EXISTS {name} {timing} {event} ON {table} FOR EACH ROW {body}',
                        )
                current = _trigger_state(cursor)

        missing = sorted(name for name, definition in expected.items() if current.get(name) != definition)
        if missing or not has_sequence:
            raise CommandError('Missing or invalid archive protections: ' + ', '.join(
                ([] if has_sequence else [SCORE_SEQUENCE]) + missing,
            ))
        self.stdout.write(self.style.SUCCESS(f'Archive origin guards verified ({len(expected)} triggers).'))
