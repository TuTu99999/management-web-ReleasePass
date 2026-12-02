"""Card-only V3 byte contract and test/workstation helpers; no frontend or HTTP API.

V3 intentionally has new receipts/tickets. Never feed them to the V2 backend.
"""
import hashlib
import struct
from . import protocol as v2

QUOTA_GRANT_DOMAIN = b'RP/QUOTA-GRANT/v1\0'
QUOTA_RECEIPT_DOMAIN = b'RP/QUOTA-RECEIPT/v1\0'
DECISION_TICKET_DOMAIN = b'RP/DECISION-TICKET/v3\0'
DECISION_SIGNATURE_DOMAIN = b'RP/DECISION-QUOTA/v3\0'
DECISION_DOMAIN = b'ReleasePass/Decision/v2'
PHOTO_MAX = 32000
PHOTO_CHUNK = 1000
GUARDED_COMMANDS = v2.GUARDED_COMMANDS | frozenset(range(0x50, 0x54)) | frozenset(range(0x60, 0x66))


def command(ins, data=b'', *, extended=False):
    if (ins == 0x52 and len(data) > 200) or (ins == 0x62 and len(data) > 245):
        import base64
        encoded = v2.command(ins, base64.b64encode(data), extended=True)
        return encoded[:2]+b'\x01'+encoded[3:]
    return v2.command(ins, data, extended=extended)


def profile(fields):
    allowed = {name for name, _ in v2.PROFILE_FIELDS} | {'job_title'}
    if set(fields) - allowed:
        raise ValueError('Unknown/immutable profile field')
    old = v2.encode_profile({k: v for k, v in fields.items() if k != 'job_title'})
    title = fields.get('job_title', '').encode('utf-8')
    if len(title) > 128 or any(c < 32 or c == 127 for c in title):
        raise ValueError('Invalid job title')
    raw = old[:4] + b'\x02' + old[5:] + v2.tlv([(6, title)])
    if len(raw) > 640:
        raise ValueError('Profile exceeds 640 bytes')
    return raw


def decode_profile(raw):
    values = v2.parse_tlv(raw, 6)
    if values[0] != b'\x02':
        raise ValueError('Unsupported profile schema')
    fields = {name: value.decode('utf-8') for (name, _), value in zip(v2.PROFILE_FIELDS, values[1:5])}
    fields['job_title'] = values[5].decode('utf-8')
    if profile(fields) != raw:
        raise ValueError('Noncanonical profile')
    return fields


def card_grant(info, nonce, ins, payload, now, *, flags=15):
    if ins not in GUARDED_COMMANDS or len(nonce) != 32:
        raise ValueError('Invalid operation')
    return (v2.CARD_GRANT_DOMAIN + v2.uid(info['card_id']) + v2.uid(info['user_id'])
            + int(info['key_version']).to_bytes(2, 'big') + nonce + bytes([ins, flags])
            + hashlib.sha256(payload).digest() + struct.pack('>QQQ', now, now+3600, now+3600))


def descriptor(old_descriptor, group_id, policy_hash, comparison_hash, required=1):
    decoded = v2.decode_descriptor(old_descriptor)
    if required not in (1, 2) or len(policy_hash) != 32 or len(comparison_hash) != 32:
        raise ValueError('Invalid approval context')
    count = len(v2.DECISION_FIELDS + v2.ACTION_FIELDS[decoded['action']])
    raw = old_descriptor.replace(v2.DECISION_DOMAIN, DECISION_DOMAIN, 1)
    raw = raw[:31] + b'\x02' + raw[32:]
    raw += v2.tlv(list(enumerate((v2.uid(group_id), policy_hash, comparison_hash, bytes([required])), count+1)))
    decode_descriptor(raw)
    return raw


def decode_descriptor(raw):
    if len(raw) > 900 or len(raw) < 134 or raw[4:27] != DECISION_DOMAIN or raw[31] != 2:
        raise ValueError('Invalid V3 descriptor')
    action = raw[36]
    count = len(v2.DECISION_FIELDS + v2.ACTION_FIELDS.get(action, ()))
    values = v2.parse_tlv(raw, count+4)
    extra = values[-4:]
    if tuple(map(len, extra)) != (16, 32, 32, 1) or extra[3] not in (b'\x01', b'\x02') or any(not any(x) for x in extra[:3]):
        raise ValueError('Invalid approval context')
    base = v2.tlv(list(enumerate(values[:-4], 1)))
    base = base.replace(DECISION_DOMAIN, v2.DECISION_DOMAIN, 1)
    base = base[:31] + b'\x01' + base[32:]
    result = v2.decode_descriptor(base)
    import uuid
    return result | {'domain':DECISION_DOMAIN,'schema_version': 2, 'approval_group_id': str(uuid.UUID(bytes=extra[0])),
                     'policy_hash': extra[1].hex(), 'comparison_hash': extra[2].hex(),
                     'required_approvals': extra[3][0]}


def decision_ticket(raw, expected_counter, issued, expires):
    d = decode_descriptor(raw)
    return (DECISION_TICKET_DOMAIN + hashlib.sha256(raw).digest() + v2.uid(d['challenge_id'])
            + v2.uid(d['card_id']) + d['key_version'].to_bytes(2, 'big')
            + struct.pack('>QQQ', expected_counter, issued, expires))


def quota_ticket(info, grant_id, sequence, amount, balance, nonce, issued, expires, *, admin_id, operation_id):
    if len(nonce) != 32 or not 0 < amount <= 0xffffffffffffffff or sequence <= 0:
        raise ValueError('Invalid quota grant')
    return (QUOTA_GRANT_DOMAIN + v2.uid(grant_id) + v2.uid(info['card_id']) + v2.uid(info['user_id'])
            + int(info['key_version']).to_bytes(2, 'big')
            + struct.pack('>QQQ', sequence, amount, balance) + nonce + struct.pack('>QQ', issued, expires)
            + v2.uid(admin_id) + v2.uid(operation_id))


def receipt(raw):
    if len(raw) < 29 or raw[0] not in (2, 3):
        raise ValueError('Invalid V3 receipt')
    length = int.from_bytes(raw[1:3], 'big')
    end = 3+length
    if end+25 >= len(raw) or not 8 <= raw[end+24] <= 80 or len(raw) != end+25+raw[end+24]:
        raise ValueError('Invalid V3 receipt length')
    body = raw[3:end]
    counter, before, after = struct.unpack('>QQQ', raw[end:end+24])
    if counter == 0:
        raise ValueError('Invalid receipt counter')
    domain = QUOTA_RECEIPT_DOMAIN if raw[0] == 2 else DECISION_SIGNATURE_DOMAIN
    if raw[0] == 2:
        if len(body) != len(QUOTA_GRANT_DOMAIN)+154 or not body.startswith(QUOTA_GRANT_DOMAIN):
            raise ValueError('Invalid grant receipt')
        message = domain+body+raw[end:end+24]
        import uuid
        p=body[len(QUOTA_GRANT_DOMAIN):]
        details={'grant_id':str(uuid.UUID(bytes=p[:16])), 'card_id':str(uuid.UUID(bytes=p[16:32])),
                 'owner_id':str(uuid.UUID(bytes=p[32:48])), 'key_version':int.from_bytes(p[48:50],'big'),
                 'grant_sequence':int.from_bytes(p[50:58],'big'), 'amount':int.from_bytes(p[58:66],'big'),
                 'admin_id':str(uuid.UUID(bytes=p[122:138])), 'operation_id':str(uuid.UUID(bytes=p[138:154]))}
    else:
        details=decode_descriptor(body)
        message = domain+raw[end:end+24]+length.to_bytes(4, 'big')+body
    return {'kind': 'GRANT_RECEIVED' if raw[0] == 2 else 'DECISION', 'body': body,
            'counter': counter, 'before': before, 'after': after,
            'signature': raw[end+25:], 'signing_input': message, 'details': details}
