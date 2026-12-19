from examintegrity.audit_wire import valid_sha, valid_uuid


def checked_entries(value):
    if not isinstance(value, list) or not 1 <= len(value) <= 100:
        raise ValueError('Invalid audit batch size')
    ids = set()
    for item in value:
        if (not isinstance(item, list) or len(item) != 2 or not valid_uuid(item[0]) or
                not valid_sha(item[1]) or item[0] in ids):
            raise ValueError('Invalid audit batch entry')
        ids.add(item[0])
    return sorted(value)
